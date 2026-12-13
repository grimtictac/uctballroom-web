"""The command for trying it locally: seeding fake members, entries, partnerships and events."""
import pytest
from medal_helpers import connection

from app.medal import queries as q


@pytest.fixture(autouse=True)
def no_local_people_list(app):
    app.config["SEED_PEOPLE_FILE"] = "/nonexistent/seed-people.txt"  # a list on the developer's machine must not change these tests


def invoke(app, *args):
    return app.test_cli_runner().invoke(args=list(args))


def test_seeding_makes_the_members_and_a_realistic_set_of_entries_through_the_commands(app):
    r = invoke(app, "seed-medal-test")
    assert r.exit_code == 0, r.output
    assert "Seeded 24 members, 23 entries and 9 events" in r.output
    with connection(app) as c:
        comp = q.competition(c)["id"]
        assert c.execute("SELECT COUNT(*) FROM users WHERE email LIKE '%@seed.invalid'").fetchone()[0] == 24
        parts = q.partnerships(c, comp)
        statuses = [p["status"] for p in parts]
        assert statuses.count("Confirmed") == 7 and statuses.count("Pending") >= 6
        assert len(q.unresolved_namings(c, comp)) == 1  # the near-miss name is only a suggestion
        assert c.execute("SELECT COUNT(*) FROM namings WHERE linked_by = 'matcher'").fetchone()[0] == 2  # the two identifiers
        assert c.execute("SELECT COUNT(*) FROM event_entries").fetchone()[0] == 10
        roles = {r["id"]: r["role"] for r in c.execute("SELECT e.id, u.role FROM entries e JOIN users u ON u.id = e.user_id")}
        leads = {}
        for p in parts:
            assert roles[p["a"]] != roles[p["b"]]  # a lead is never partnered with a lead
            lead = p["a"] if roles[p["a"]] == "lead" else p["b"]
            leads[lead] = leads.get(lead, 0) + 1
        assert max(leads.values()) == 3 and sum(1 for n in leads.values() if n > 1) >= 3  # it is the leads who dance several times
        assert c.execute("SELECT COUNT(*) FROM event_dancers GROUP BY event_id, entry_id HAVING COUNT(*) > 1").fetchone() is None


def test_seeding_twice_is_refused_and_reset_starts_again_without_touching_real_members(app):
    from medal_helpers import make_user
    real = make_user(app, "Real Person")
    assert invoke(app, "seed-medal-test").exit_code == 0
    again = invoke(app, "seed-medal-test")
    assert again.exit_code != 0 and "already has entries" in again.output
    r = invoke(app, "seed-medal-test", "--reset")
    assert r.exit_code == 0 and "Removed" in r.output
    with connection(app) as c:
        assert c.execute("SELECT COUNT(*) FROM users WHERE email LIKE '%@seed.invalid'").fetchone()[0] == 24
        assert c.execute("SELECT COUNT(*) FROM users WHERE id = ?", (real,)).fetchone()[0] == 1
        assert c.execute("SELECT COUNT(*) FROM entries").fetchone()[0] == 23


PEOPLE = "Sarah D\tSilver\tFollow\tDaniel\nDaniel\tSilver\tLead\tSarah\nSarah K\tIntermediate\tFollow\tKieran\nKieran\tIntermediate\tLead\tSarah\n" \
         "Marlo-Rène\tIntermediate\tLead\t\nPaul\tPre-Bronze\tLead\n\nShaun\tBronze\tLead\n"


def test_a_people_list_is_entered_with_the_partner_as_typed_and_nothing_linked(app, tmp_path):
    from medal_helpers import make_user
    real = make_user(app, "Sarah D", email="sarah.d@elsewhere.example")
    f = tmp_path / "people.txt"
    f.write_text(PEOPLE, encoding="utf-8")
    r = invoke(app, "seed-medal-test", "--people", str(f))
    assert r.exit_code == 0, r.output
    assert "Seeded 7 members" in r.output and "4 with a partner as typed" in r.output
    with connection(app) as c:
        comp = q.competition(c)["id"]
        assert [u["email"] for u in c.execute("SELECT email FROM users WHERE email LIKE '%@example.com' ORDER BY id")] == [
            "sarah.d@example.com", "daniel@example.com", "sarah.k@example.com", "kieran@example.com", "marlo-rene@example.com", "paul@example.com",
            "shaun@example.com"]
        assert c.execute("SELECT COUNT(*) FROM entries WHERE competition_id = ?", (comp,)).fetchone()[0] == 7
        assert c.execute("SELECT e.level FROM entries e JOIN users u ON u.id = e.user_id WHERE u.full_name = 'Paul'").fetchone()[0] == "pre-bronze"
        assert c.execute("SELECT COUNT(*) FROM namings WHERE target_entry_id IS NOT NULL").fetchone()[0] == 0  # nothing is linked by name alone
        assert len(q.unresolved_namings(c, comp)) == 4
        assert c.execute("SELECT COUNT(*) FROM event_entries").fetchone()[0] == 0 and c.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 0
        sarah = c.execute("SELECT text FROM namings n JOIN entries e ON e.id = n.entry_id JOIN users u ON u.id = e.user_id WHERE u.full_name = 'Daniel'").fetchone()
        assert sarah["text"] == "Sarah"  # as typed, though two Sarahs are entered
    r = invoke(app, "seed-medal-test", "--people", str(f), "--reset")
    assert r.exit_code == 0 and "Seeded 7 members" in r.output
    with connection(app) as c:
        assert c.execute("SELECT COUNT(*) FROM users WHERE email = 'sarah.d@elsewhere.example'").fetchone()[0] == 1  # real members stay
        assert c.execute("SELECT COUNT(*) FROM users WHERE email LIKE '%@example.com'").fetchone()[0] == 7  # replaced, not doubled
    assert real


def test_a_bad_line_in_the_people_list_says_which(app, tmp_path):
    f = tmp_path / "people.txt"
    f.write_text("Ann\tBeginner\tFollow\nBob\tWizard\tLead\n", encoding="utf-8")
    r = invoke(app, "seed-medal-test", "--people", str(f))
    assert r.exit_code != 0 and "line 2" in r.output


def test_seeded_typed_names_reach_the_queue_with_the_right_suggestions_and_a_decision_links_one(app, tmp_path):
    from app.medal import commands as cmd
    from app.medal.views import build
    f = tmp_path / "people.txt"
    f.write_text("Sarah D\tSilver\tFollow\nSarah K\tIntermediate\tFollow\nDaniel\tSilver\tLead\tSarah\nLayla\tBeginner\tFollow\nOliver\tBeginner\tLead\tLayla\n",
                 encoding="utf-8")
    assert invoke(app, "seed-medal-test", "--people", str(f)).exit_code == 0
    with connection(app) as c:
        queue = {item["namer"]: item for item in build(c)["queue"]}
        assert sorted(cand["name"] for cand in queue["Daniel"]["candidates"]) == ["Sarah D", "Sarah K"]  # two Sarahs: a person decides
        assert [cand["name"] for cand in queue["Oliver"]["candidates"]] == ["Layla"]  # one Layla, still only a suggestion
        assert c.execute("SELECT COUNT(*) FROM namings WHERE target_entry_id IS NOT NULL").fetchone()[0] == 0
        layla = queue["Oliver"]["candidates"][0]["entry_id"]
        cmd.link_partner(c, None, queue["Oliver"]["naming"]["id"], layla, "organiser", "")
    with connection(app) as c:
        assert [item["namer"] for item in build(c)["queue"]] == ["Daniel"]  # Oliver's is settled, Daniel's still waits
        assert c.execute("SELECT COUNT(*) FROM actions WHERE type = 'medal.partner_linked'").fetchone()[0] == 1
