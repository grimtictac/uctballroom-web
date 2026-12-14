"""The command for trying it locally: seeding fake members, entries, partnerships and events."""
import pytest
from programme_helpers import connection

from app.programme import queries as q


@pytest.fixture(autouse=True)
def no_local_people_list(app):
    app.config["SEED_PEOPLE_FILE"] = "/nonexistent/seed-people.txt"  # a list on the developer's machine must not change these tests


def invoke(app, *args):
    return app.test_cli_runner().invoke(args=list(args))


def test_seeding_makes_the_members_and_a_realistic_set_of_entries_through_the_commands(app):
    r = invoke(app, "seed-medal-test")
    assert r.exit_code == 0, r.output
    assert "Seeded 24 members, 23 entries and" in r.output
    with connection(app) as c:
        comp = q.programme(c)["id"]
        assert c.execute("SELECT COUNT(*) FROM users WHERE email LIKE '%@seed.invalid'").fetchone()[0] == 24
        parts = q.partnerships(c, comp)
        statuses = [p["status"] for p in parts]
        assert statuses.count("Mutual") == 7 and statuses.count("One-way") >= 4
        mutual_same_level = [p for p in parts if p["mutual"] and p["couples"]]
        assert mutual_same_level and all(p["couples"][0]["made_by"] == "system" for p in mutual_same_level)  # the app made their events
        assert c.execute("SELECT COUNT(*) FROM programme_events").fetchone()[0] == len(mutual_same_level)
        assert len(q.unresolved_namings(c, comp)) == 1  # the near-miss name is only a suggestion
        assert c.execute("SELECT COUNT(*) FROM programme_namings WHERE linked_by = 'matcher'").fetchone()[0] == 2  # the two identifiers
        roles = {r["id"]: r["role"] for r in c.execute("SELECT e.id, u.role FROM programme_entries e JOIN users u ON u.id = e.user_id")}
        leads = {}
        for p in parts:
            assert roles[p["a"]] != roles[p["b"]]  # a lead is never partnered with a lead
            lead = p["a"] if roles[p["a"]] == "lead" else p["b"]
            leads[lead] = leads.get(lead, 0) + 1
        assert max(leads.values()) == 3 and sum(1 for n in leads.values() if n > 1) >= 3  # it is the leads who dance several times
        assert c.execute("SELECT COUNT(*) FROM programme_event_dancers GROUP BY event_id, entry_id HAVING COUNT(*) > 1").fetchone() is None


def test_seeding_twice_is_refused_and_reset_starts_again_without_touching_real_members(app):
    from programme_helpers import make_user
    real = make_user(app, "Real Person")
    assert invoke(app, "seed-medal-test").exit_code == 0
    again = invoke(app, "seed-medal-test")
    assert again.exit_code != 0 and "already has entries" in again.output
    r = invoke(app, "seed-medal-test", "--reset")
    assert r.exit_code == 0 and "Removed" in r.output
    with connection(app) as c:
        assert c.execute("SELECT COUNT(*) FROM users WHERE email LIKE '%@seed.invalid'").fetchone()[0] == 24
        assert c.execute("SELECT COUNT(*) FROM users WHERE id = ?", (real,)).fetchone()[0] == 1
        assert c.execute("SELECT COUNT(*) FROM programme_entries").fetchone()[0] == 23


PEOPLE = "Sarah D\tSilver\tFollow\tDaniel\nDaniel\tSilver\tLead\tSarah\nSarah K\tIntermediate\tFollow\tKieran\nKieran\tIntermediate\tLead\tSarah\n" \
         "Marlo-Rène\tIntermediate\tLead\t\nPaul\tPre-Bronze\tLead\n\nShaun\tBronze\tLead\n"


def test_a_people_list_is_entered_and_a_name_that_fits_one_person_is_linked(app, tmp_path):
    from programme_helpers import make_user
    real = make_user(app, "Sarah D", email="sarah.d@elsewhere.example")
    f = tmp_path / "people.txt"
    f.write_text(PEOPLE, encoding="utf-8")
    r = invoke(app, "seed-medal-test", "--people", str(f))
    assert r.exit_code == 0, r.output
    assert "Seeded 7 members" in r.output and "4 with a partner, 2 linked" in r.output
    with connection(app) as c:
        comp = q.programme(c)["id"]
        assert [u["email"] for u in c.execute("SELECT email FROM users WHERE email LIKE '%@example.com' ORDER BY id")] == [
            "sarah.d@example.com", "daniel@example.com", "sarah.k@example.com", "kieran@example.com", "marlo-rene@example.com", "paul@example.com",
            "shaun@example.com"]
        assert c.execute("SELECT COUNT(*) FROM programme_entries WHERE programme_id = ?", (comp,)).fetchone()[0] == 7
        assert c.execute("SELECT e.level FROM programme_entries e JOIN users u ON u.id = e.user_id WHERE u.full_name = 'Paul'").fetchone()[0] == "pre-bronze"
        assert c.execute("SELECT COUNT(*) FROM programme_namings WHERE target_entry_id IS NOT NULL AND linked_by = 'seed'").fetchone()[0] == 2  # Daniel, Kieran
        assert len(q.unresolved_namings(c, comp)) == 2  # the two who typed "Sarah", when two Sarahs are entered
        assert c.execute("SELECT COUNT(*) FROM programme_event_entries").fetchone()[0] == 0 and c.execute("SELECT COUNT(*) FROM programme_events").fetchone()[0] == 0
        sarah = c.execute("SELECT text FROM programme_namings n JOIN programme_entries e ON e.id = n.entry_id JOIN users u ON u.id = e.user_id WHERE u.full_name = 'Daniel'").fetchone()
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


def test_seeded_names_that_fit_one_person_are_linked_and_the_ambiguous_one_waits_for_a_decision(app, tmp_path):
    from app.programme import commands as cmd
    from app.programme.views import build
    f = tmp_path / "people.txt"
    f.write_text("Sarah D\tSilver\tFollow\nSarah K\tIntermediate\tFollow\nDaniel\tSilver\tLead\tSarah\nLayla\tBeginner\tFollow\nOliver\tBeginner\tLead\tLayla\n",
                 encoding="utf-8")
    assert invoke(app, "seed-medal-test", "--people", str(f)).exit_code == 0
    with connection(app) as c:
        queue = build(c)["queue"]
        assert [item["namer"] for item in queue] == ["Daniel"]  # two Sarahs: a person decides
        assert sorted(cand["name"] for cand in queue[0]["candidates"]) == ["Sarah D", "Sarah K"]
        oliver = c.execute("SELECT n.linked_by, n.evidence, u2.full_name FROM programme_namings n JOIN programme_entries e ON e.id = n.entry_id JOIN users u ON u.id = e.user_id "
                           "JOIN programme_entries t ON t.id = n.target_entry_id JOIN users u2 ON u2.id = t.user_id WHERE u.full_name = 'Oliver'").fetchone()
        assert (oliver["linked_by"], oliver["full_name"]) == ("seed", "Layla")  # one Layla: linked at once
        sarah_k = next(cand["entry_id"] for cand in queue[0]["candidates"] if cand["name"] == "Sarah K")
        cmd.link_partner(c, None, queue[0]["naming"]["id"], sarah_k, "organiser", "")
    with connection(app) as c:
        assert build(c)["queue"] == []
        assert c.execute("SELECT COUNT(*) FROM actions WHERE type = 'programme.partner_linked'").fetchone()[0] == 2  # Oliver's, then the decision


def test_admin_makes_a_local_super_admin_once_and_is_refused_in_production(app, monkeypatch):
    from programme_helpers import make_user
    make_user(app, "Old Boss")
    with connection(app) as c:
        c.execute("UPDATE users SET admin = 'super' WHERE full_name = 'Old Boss'")
    r = invoke(app, "seed-medal-test", "--admin")
    assert r.exit_code == 0 and "admin@example.com is the super admin" in r.output
    r = invoke(app, "seed-medal-test", "--admin", "--reset")
    assert r.exit_code == 0
    with connection(app) as c:
        rows = c.execute("SELECT email, admin FROM users WHERE admin IS NOT NULL").fetchall()
        assert [tuple(x) for x in rows] == [("admin@example.com", "super")]  # one super admin, made once
    monkeypatch.setenv("APP_ENV", "production")
    r = invoke(app, "seed-medal-test", "--admin")
    assert r.exit_code != 0 and "refused when APP_ENV=production" in r.output


def test_the_people_seed_makes_each_kind_of_request_without_naming_anyone(app, tmp_path):
    people = []
    for lead, follow in (("Albert", "Zinnia"), ("Gordon", "Yolanda"), ("Marcus", "Xenia"), ("Tobias", "Willa")):  # couples who name each other: four events
        people += [f"{lead}\tBronze\tLead\t{follow}", f"{follow}\tBronze\tFollow\t{lead}"]
    people += ["Priya\tBronze\tFollow", "Quentin\tBronze\tLead", "Rosalind\tBeginner\tFollow", "Sebastian\tAdvanced\tLead", "Ulrika\tBronze\tFollow", "Valeria\tBronze\tFollow"]
    f = tmp_path / "people.txt"
    f.write_text("\n".join(people) + "\n", encoding="utf-8")
    r = invoke(app, "seed-medal-test", "--people", str(f))
    assert r.exit_code == 0 and "and 4 requests" in r.output, r.output
    with connection(app) as c:
        found = q.requests(c, q.programme(c)["id"])
        assert sorted((x["kind"], x["why"]) for x in found) == [
            ("mutual", "different levels"), ("mutual", "one is already in an event"), ("one-way", "asked someone who is available to partner"),
            ("one-way", "asked someone who is available to partner")]
        assert c.execute("SELECT COUNT(*) FROM programme_entries WHERE available = 1").fetchone()[0] == 1


def test_marked_partners_make_the_tested_couple_and_the_approvals_in_the_right_order(app, tmp_path):
    f = tmp_path / "people.txt"
    people = [
        "Ben\tBeginner\tLead\tOlivia, Juliana*, Hannah",   # three beginner followers, but only Juliana was tested
        "Olivia\tBeginner\tFollow\tBen", "Juliana\tBeginner\tFollow", "Hannah\tBeginner\tFollow\tRandall", "Randall\tBeginner\tLead\tHannah",
        "Gage\tAdvanced\tLead\tAmy, Buyisiwe!",           # an advanced couple, and a beginner follower tested alone
        "Amy\tAdvanced\tFollow\tGage", "Buyisiwe\tBeginner\tFollow",
    ]
    f.write_text("\n".join(people) + "\n", encoding="utf-8")
    r = invoke(app, "seed-medal-test", "--people", str(f))
    assert r.exit_code == 0, r.output
    with connection(app) as c:
        couples = {(x["a"], x["b"], x["evaluated"], x["made_by"]) for x in c.execute(
            "SELECT ua.full_name AS a, ub.full_name AS b, ee.evaluated, ee.made_by FROM programme_event_entries ee "
            "JOIN programme_partnerships p ON p.id = ee.partnership_id JOIN programme_entries ea ON ea.id = p.entry_a JOIN programme_entries eb ON eb.id = p.entry_b "
            "JOIN users ua ON ua.id = ea.user_id JOIN users ub ON ub.id = eb.user_id")}
        by = {frozenset((a, b)): (ev, mb) for a, b, ev, mb in couples}
        assert by[frozenset(("Ben", "Juliana"))] == ("both", "system")  # the tested couple, not Ben with Olivia
        assert frozenset(("Ben", "Olivia")) not in by
        assert by[frozenset(("Gage", "Amy"))] == ("both", "system")
        gage_buyisiwe = by[frozenset(("Gage", "Buyisiwe"))]
        assert gage_buyisiwe[1] == "organiser" and gage_buyisiwe[0] in ("a", "b")
        evaluated = c.execute("SELECT u.full_name FROM programme_event_entries ee JOIN programme_partnerships p ON p.id = ee.partnership_id "
                              "JOIN programme_entries e ON e.id = CASE ee.evaluated WHEN 'a' THEN p.entry_a ELSE p.entry_b END JOIN users u ON u.id = e.user_id "
                              "WHERE ee.made_by = 'organiser'").fetchall()
        assert [x[0] for x in evaluated] == ["Buyisiwe"]  # only she is tested; Gage supports


def test_a_marked_partner_must_be_one_person_in_the_list(app, tmp_path):
    f = tmp_path / "people.txt"
    f.write_text("Ben\tBeginner\tLead\tNobody*\n", encoding="utf-8")
    r = invoke(app, "seed-medal-test", "--people", str(f))
    assert r.exit_code != 0 and "exact name of one person" in r.output
