"""The command for trying it locally: seeding fake members, entries, partnerships and events."""
from medal_helpers import connection

from app.medal import queries as q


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
