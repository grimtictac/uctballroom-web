"""Entries, naming partners and events (app/medal/commands.py, queries.py): the rules, the audit, and what the database refuses. Events are made
by the app when two entries name each other at the same level; the other event tests use pairs who named one way only, which it leaves alone."""
import json
import sqlite3

import pytest

from app.programme import commands as cmd
from app.programme import queries as q
from tests.programme_helpers import connection, make_user


@pytest.fixture
def ctx(app):
    """A programme with Ann (lead), Bea (follow), Cy (follow) and Dee (follow), all bronze and entered; yields (conn, comp id, entry ids)."""
    users = {n: make_user(app, n, role=r, phone=p, student=s) for n, r, p, s in (
        ("Ann Lee", "lead", "0821111111", "LEEANN001"), ("Bea Cox", "follow", "0822222222", "COXBEA001"),
        ("Cy Dunn", "follow", "0823333333", "DUNCYX001"), ("Dee Fox", "follow", "0824444444", "FOXDEE001"))}
    with connection(app) as conn, app.test_request_context():
        comp = q.programme(conn)["id"]
        ids = {n: cmd.create_entry(conn, None, comp, uid) for n, uid in users.items()}
        yield conn, comp, ids


def audit(conn, prefix="programme."):
    return [(r["type"], json.loads(r["detail"]) if r["detail"] else None)
            for r in conn.execute("SELECT type, detail FROM actions WHERE type LIKE ? ORDER BY id", (prefix + "%",))]


def partnership(conn, comp, a, b):
    return next(p for p in q.partnerships(conn, comp) if {p["a"], p["b"]} == {a, b})


def test_the_competition_is_made_once_from_the_config(app):
    with connection(app) as conn:
        first = q.programme(conn)
        assert q.programme(conn)["id"] == first["id"] and first["slug"] == "medal-test"
        assert q.programme(conn, "intervarsity-2027")["id"] != first["id"]


def test_entering_a_member_takes_their_level_and_is_audited_and_not_twice(ctx):
    conn, comp, ids = ctx
    assert conn.execute("SELECT level, available, withdrawn FROM programme_entries WHERE id = ?", (ids["Ann Lee"],)).fetchone()[:] == ("bronze", 0, 0)
    assert audit(conn)[0] == ("programme.entry_created", {"member": "Ann Lee", "level": "bronze"})
    user = conn.execute("SELECT user_id FROM programme_entries WHERE id = ?", (ids["Ann Lee"],)).fetchone()[0]
    with pytest.raises(cmd.ProgrammeError, match="already entered"):
        cmd.create_entry(conn, None, comp, user)
    with pytest.raises(cmd.ProgrammeError, match="no such member"):
        cmd.create_entry(conn, None, comp, 9999)


def events(conn):
    return [(r["name"], r["level"], r["auto"]) for r in conn.execute("SELECT name, level, auto FROM programme_events ORDER BY id")]


def test_naming_an_entry_is_one_way_and_naming_back_at_the_same_level_makes_the_event(ctx):
    conn, comp, ids = ctx
    ann, bea = ids["Ann Lee"], ids["Bea Cox"]
    cmd.name_partner(conn, None, ann, target=bea)
    assert partnership(conn, comp, ann, bea)["status"] == "One-way" and events(conn) == []
    cmd.name_partner(conn, None, bea, target=ann)
    p = partnership(conn, comp, ann, bea)
    assert p["status"] == "Mutual" and events(conn) == [("Bronze Medal Test 1", "bronze", 1)]
    assert [(c["event_name"], c["evaluated"], c["made_by"]) for c in p["couples"]] == [("Bronze Medal Test 1", "both", "system")]
    made = [(t, d) for t, d in audit(conn) if t in ("programme.event_created", "programme.couple_confirmed")]
    assert made[0] == ("programme.event_created", {"name": "Bronze Medal Test 1", "level": "bronze", "starts_at": None})
    assert conn.execute("SELECT user_id FROM actions WHERE type = 'programme.event_created'").fetchone()[0] is None  # the app made it, nobody confirmed
    with pytest.raises(cmd.ProgrammeError, match="already named"):
        cmd.name_partner(conn, None, ann, target=bea)
    with pytest.raises(cmd.ProgrammeError, match="own partner"):
        cmd.name_partner(conn, None, ann, target=ann)


def test_a_lead_can_name_several_partners_but_only_the_first_who_names_him_back_gets_an_event_by_itself(ctx):
    conn, comp, ids = ctx
    ann = ids["Ann Lee"]
    for n in ("Bea Cox", "Cy Dunn", "Dee Fox"):
        cmd.name_partner(conn, None, ann, target=ids[n])
    assert [p["status"] for p in q.partnerships(conn, comp)] == ["One-way"] * 3 and events(conn) == []
    cmd.name_partner(conn, None, ids["Cy Dunn"], target=ann)
    cmd.name_partner(conn, None, ids["Dee Fox"], target=ann)
    assert [e[0] for e in events(conn)] == ["Bronze Medal Test 1"]  # Cy's: Ann is in an event now, so Dee's pair waits for approval
    assert partnership(conn, comp, ann, ids["Cy Dunn"])["couples"] and partnership(conn, comp, ann, ids["Dee Fox"])["couples"] == []
    [request] = q.requests(conn, comp)
    assert (request["kind"], request["why"], request["evaluated"]) == ("mutual", "one is already in an event", "both")  # same level, so only that
    assert {request["a"], request["b"]} == {ann, ids["Dee Fox"]}
    cmd.enter_couple(conn, None, request["partnership"])  # a person approves it: a second event, Ann with a different partner
    assert [e[0] for e in events(conn)] == ["Bronze Medal Test 1", "Bronze Medal Test 2"] and q.requests(conn, comp) == []


def test_naming_someone_open_to_requests_is_a_request_that_evaluates_the_asker_and_can_be_declined(ctx):
    conn, comp, ids = ctx
    ann, bea, cy = ids["Ann Lee"], ids["Bea Cox"], ids["Cy Dunn"]
    cmd.name_partner(conn, None, ann, target=bea)
    assert q.requests(conn, comp) == []  # Bea has not named back and is not open to requests: just pending
    cmd.set_available(conn, None, bea, True)
    [request] = q.requests(conn, comp)
    assert request["kind"] == "one-way" and request["asker"] == ann and request["evaluated"] == "a"  # Ann is entry_a (the lower id)
    c = cmd.enter_couple(conn, None, request["partnership"], request["evaluated"])
    assert conn.execute("SELECT evaluated, made_by FROM programme_event_entries WHERE id = ?", (c,)).fetchone()[:] == ("a", "organiser")
    cmd.name_partner(conn, None, cy, target=bea)  # Cy asks for Bea too (Bea is the later id, so Cy is entry_a of that pair)
    [request] = q.requests(conn, comp)
    assert request["asker"] == cy
    cmd.decline_request(conn, None, request["partnership"])
    assert q.requests(conn, comp) == [] and partnership(conn, comp, cy, bea)["status"] == "Ended"
    with pytest.raises(cmd.ProgrammeError, match="no one-way request"):
        cmd.decline_request(conn, None, request["partnership"])
    assert ("programme.partner_unnamed", {"member": "Cy Dunn", "partner": "Bea Cox", "text": None}) in audit(conn)


def test_taking_a_name_back_takes_the_event_away_and_change_partner_swaps_it(ctx):
    conn, comp, ids = ctx
    ann, bea, cy = ids["Ann Lee"], ids["Bea Cox"], ids["Cy Dunn"]
    naming = cmd.name_partner(conn, None, ann, target=bea)
    back = cmd.name_partner(conn, None, bea, target=ann)
    assert len(events(conn)) == 1
    cmd.unname_partner(conn, None, back)  # Bea takes Ann back: no longer mutual
    assert events(conn) == [] and partnership(conn, comp, ann, bea)["status"] == "One-way"
    assert [t for t, _ in audit(conn)].count("programme.event_removed") == 1 and ("programme.event_removed", {"name": "Bronze Medal Test 1"}) in audit(conn)
    cmd.unname_partner(conn, None, naming)
    assert partnership(conn, comp, ann, bea)["status"] == "Ended"
    new = cmd.name_partner(conn, None, ann, target=bea)
    cmd.change_partner(conn, None, new, target=cy)
    assert partnership(conn, comp, ann, bea)["status"] == "Ended" and partnership(conn, comp, ann, cy)["status"] == "One-way"


def test_a_typed_name_waits_unlinked_and_an_identifier_links_it_straight_away(ctx):
    conn, comp, ids = ctx
    ann = ids["Ann Lee"]
    cmd.name_partner(conn, None, ann, text="Bea")
    assert len(q.unresolved_namings(conn, comp)) == 1 and q.partnerships(conn, comp) == []
    n = cmd.name_partner(conn, None, ann, text="Cy", identifier="082 333 3333")  # exactly one person has that number
    row = conn.execute("SELECT target_entry_id, linked_by, evidence FROM programme_namings WHERE id = ?", (n,)).fetchone()
    assert tuple(row) == (ids["Cy Dunn"], "matcher", "identifier")
    assert partnership(conn, comp, ann, ids["Cy Dunn"])["status"] == "One-way"
    assert ("programme.partner_linked", {"member": "Ann Lee", "partner": "Cy Dunn", "by": "matcher", "evidence": "identifier"}) in audit(conn)


def test_a_typed_identifier_for_someone_who_joins_later_is_linked_when_they_are_entered(app, ctx):
    conn, comp, ids = ctx
    cmd.name_partner(conn, None, ids["Ann Lee"], text="Eve", identifier="EVEEVE001")
    assert len(q.unresolved_namings(conn, comp)) == 1
    conn.commit()
    eve = make_user(app, "Eve Ng", role="follow", student="EVEEVE001")
    entry = cmd.create_entry(conn, None, comp, eve)
    assert q.unresolved_namings(conn, comp) == []
    assert partnership(conn, comp, ids["Ann Lee"], entry)["status"] == "One-way"


def test_an_organiser_links_a_weak_match_and_can_turn_one_down(ctx):
    conn, comp, ids = ctx
    n = cmd.name_partner(conn, None, ids["Ann Lee"], text="Bea Cox")
    cmd.dismiss_link(conn, None, n, ids["Cy Dunn"])
    assert (n, ids["Cy Dunn"]) in q.dismissed(conn, comp)
    cmd.link_partner(conn, None, n, ids["Bea Cox"])
    assert partnership(conn, comp, ids["Ann Lee"], ids["Bea Cox"])["status"] == "One-way"
    with pytest.raises(cmd.ProgrammeError, match="already linked"):
        cmd.link_partner(conn, None, n, ids["Cy Dunn"])


def test_bad_names_and_identifiers_are_refused(ctx):
    conn, _, ids = ctx
    for kw, msg in (({}, "Give a name"), ({"text": "x" * 101}, "under 100"), ({"text": "a\x00b"}, "cannot be used"),
                    ({"text": "Bea", "identifier": "nonsense"}, "not a student number")):
        with pytest.raises(cmd.ProgrammeError, match=msg):
            cmd.name_partner(conn, None, ids["Ann Lee"], **kw)


def test_level_availability_and_withdrawing(ctx):
    conn, comp, ids = ctx
    ann, bea = ids["Ann Lee"], ids["Bea Cox"]
    cmd.set_level(conn, None, ann, "gold")
    cmd.set_available(conn, None, ann, True)
    assert tuple(conn.execute("SELECT level, available FROM programme_entries WHERE id = ?", (ann,)).fetchone()) == ("gold", 1)
    with pytest.raises(cmd.ProgrammeError, match="levels"):
        cmd.set_level(conn, None, ann, "made-up")
    cmd.name_partner(conn, None, ann, target=bea)
    cmd.withdraw(conn, None, bea)
    assert partnership(conn, comp, ann, bea)["status"] == "Ended"
    with pytest.raises(cmd.ProgrammeError, match="withdrawn"):
        cmd.set_level(conn, None, bea, "gold")
    assert ("programme.entry_withdrawn", {"member": "Bea Cox", "left_events": 0}) in audit(conn)


# ---- events ---------------------------------------------------------------------------------------------------------------------------

def couple(conn, ids, x, y):
    """The pair x and y, named one way only (x names y), so the app has not made an event for it; returns the partnership's id."""
    a, b = ids[x], ids[y]
    cmd.name_partner(conn, None, a, target=b)
    return next(p["id"] for p in q.partnerships(conn, conn.execute("SELECT programme_id FROM programme_entries WHERE id = ?", (a,)).fetchone()[0])
                if {p["a"], p["b"]} == {a, b})


def test_events_are_made_with_optional_level_and_time_and_names_are_unique(ctx):
    conn, comp, _ = ctx
    e = cmd.create_event(conn, None, comp, "Beginner Medal Test 5", level="beginner", starts_at="10:30")
    assert tuple(conn.execute("SELECT name, level, starts_at FROM programme_events WHERE id = ?", (e,)).fetchone()) == ("Beginner Medal Test 5", "beginner", "10:30")
    assert conn.execute("SELECT starts_at FROM programme_events WHERE id = ?", (cmd.create_event(conn, None, comp, "Beginner Ballroom"),)).fetchone()[0] is None
    with pytest.raises(cmd.ProgrammeError, match="already an event"):
        cmd.create_event(conn, None, comp, "Beginner Medal Test 5")
    with pytest.raises(cmd.ProgrammeError, match="name"):
        cmd.create_event(conn, None, comp, "  ")
    cmd.change_event(conn, None, e, "Beginner Medal Test 5", level=None, starts_at="11:00")
    assert conn.execute("SELECT starts_at FROM programme_events WHERE id = ?", (e,)).fetchone()[0] == "11:00"
    assert [t for t, _ in audit(conn)].count("programme.event_created") == 2


def test_a_dancer_is_in_an_event_with_one_partner_only_but_may_dance_another_event_with_another(ctx):
    conn, comp, ids = ctx
    ev1, ev2 = cmd.create_event(conn, None, comp, "Bronze Medal Test 1"), cmd.create_event(conn, None, comp, "Bronze Medal Test 2")
    ab, ac, cd = couple(conn, ids, "Ann Lee", "Bea Cox"), couple(conn, ids, "Ann Lee", "Cy Dunn"), couple(conn, ids, "Cy Dunn", "Dee Fox")
    cmd.enter_event(conn, None, ev1, ab)
    with pytest.raises(cmd.ProgrammeError, match="Ann Lee is already in Bronze Medal Test 1"):
        cmd.enter_event(conn, None, ev1, ac)
    cmd.enter_event(conn, None, ev2, ac)  # a different partner in another event
    cmd.enter_event(conn, None, ev1, cd)  # Cy is free in event 1
    with pytest.raises(cmd.ProgrammeError, match="Cy Dunn is already in Bronze Medal Test 2"):
        cmd.enter_event(conn, None, ev2, cd)
    assert conn.execute("SELECT COUNT(*) FROM programme_event_dancers").fetchone()[0] == 6
    assert ("programme.couple_approved", {"event": "Bronze Medal Test 1", "member": "Ann Lee", "partner": "Bea Cox", "evaluated": "both"}) in audit(conn)


def test_the_database_itself_refuses_a_dancer_twice_in_one_event(ctx):
    conn, comp, ids = ctx
    ev = cmd.create_event(conn, None, comp, "Bronze Medal Test 1")
    ab, ac = couple(conn, ids, "Ann Lee", "Bea Cox"), couple(conn, ids, "Ann Lee", "Cy Dunn")
    cmd.enter_event(conn, None, ev, ab)
    ee = conn.execute("INSERT INTO programme_event_entries (event_id, partnership_id) VALUES (?, ?)", (ev, ac)).lastrowid
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO programme_event_dancers (event_id, entry_id, event_entry_id) VALUES (?, ?, ?)", (ev, ids["Ann Lee"], ee))


def test_who_is_evaluated_is_both_unless_said_and_level_plays_no_part(ctx):
    conn, comp, ids = ctx
    cmd.set_level(conn, None, ids["Cy Dunn"], "beginner")  # Ann is bronze, Cy beginner: no matter
    ev = cmd.create_event(conn, None, comp, "Mixed")
    ac, ab = couple(conn, ids, "Ann Lee", "Cy Dunn"), couple(conn, ids, "Ann Lee", "Bea Cox")
    c = cmd.enter_event(conn, None, ev, ac)
    assert conn.execute("SELECT evaluated FROM programme_event_entries WHERE id = ?", (c,)).fetchone()[0] == "both"
    cmd.set_evaluated(conn, None, c, "b")  # only Cy is evaluated; Ann is unevaluated
    assert conn.execute("SELECT evaluated FROM programme_event_entries WHERE id = ?", (c,)).fetchone()[0] == "b"
    cmd.set_evaluated(conn, None, c, "both")  # different levels are fine
    with pytest.raises(cmd.ProgrammeError, match="Choose both"):
        cmd.set_evaluated(conn, None, c, "neither")
    ev2 = cmd.create_event(conn, None, comp, "Other")
    assert cmd.enter_event(conn, None, ev2, ab, "a")


def test_a_couple_can_be_moved_and_removed_and_a_move_cannot_double_book(ctx):
    conn, comp, ids = ctx
    e1, e2 = cmd.create_event(conn, None, comp, "One"), cmd.create_event(conn, None, comp, "Two")
    ab, ac = couple(conn, ids, "Ann Lee", "Bea Cox"), couple(conn, ids, "Ann Lee", "Cy Dunn")
    c_ab = cmd.enter_event(conn, None, e1, ab)
    c_ac = cmd.enter_event(conn, None, e2, ac)
    with pytest.raises(cmd.ProgrammeError, match="Ann Lee is already in Two"):
        cmd.move_to_event(conn, None, c_ab, e2)
    cmd.remove_from_event(conn, None, c_ac)
    cmd.move_to_event(conn, None, c_ab, e2)
    assert {r[0] for r in conn.execute("SELECT event_id FROM programme_event_dancers WHERE event_entry_id = ?", (c_ab,))} == {e2}
    assert conn.execute("SELECT event_id FROM programme_event_entries WHERE id = ?", (c_ab,)).fetchone()[0] == e2
    cmd.remove_from_event(conn, None, c_ab)
    assert conn.execute("SELECT COUNT(*) FROM programme_event_entries").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM programme_event_dancers").fetchone()[0] == 0
    with pytest.raises(cmd.ProgrammeError, match="not in an event"):
        cmd.remove_from_event(conn, None, c_ab)


def test_an_ended_pair_cannot_be_entered_by_hand(ctx):
    conn, comp, ids = ctx
    n = cmd.name_partner(conn, None, ids["Ann Lee"], target=ids["Bea Cox"])
    p = partnership(conn, comp, ids["Ann Lee"], ids["Bea Cox"])["id"]
    cmd.enter_event(conn, None, cmd.create_event(conn, None, comp, "One"), p)  # one-way is fine
    cmd.unname_partner(conn, None, n)
    with pytest.raises(cmd.ProgrammeError, match="cannot be entered together"):
        cmd.enter_event(conn, None, cmd.create_event(conn, None, comp, "Two"), p)


def test_withdrawing_takes_a_couple_out_and_its_event_goes_with_it(ctx):
    conn, comp, ids = ctx
    cmd.name_partner(conn, None, ids["Ann Lee"], target=ids["Bea Cox"])
    cmd.name_partner(conn, None, ids["Bea Cox"], target=ids["Ann Lee"])
    custom = cmd.create_event(conn, None, comp, "A hand-made event")
    cmd.enter_event(conn, None, custom, couple(conn, ids, "Bea Cox", "Cy Dunn"))
    assert len(events(conn)) == 2
    cmd.withdraw(conn, None, ids["Bea Cox"])
    assert events(conn) == [("A hand-made event", None, 0)]  # the app's own event went with its last couple; one made by hand stays
    assert conn.execute("SELECT COUNT(*) FROM programme_event_entries").fetchone()[0] == 0 and conn.execute("SELECT COUNT(*) FROM programme_event_dancers").fetchone()[0] == 0
    assert ("programme.entry_withdrawn", {"member": "Bea Cox", "left_events": 2}) in audit(conn)


def test_changing_a_level_makes_or_takes_away_the_event_and_a_pair_at_two_levels_waits_for_a_person(ctx):
    conn, comp, ids = ctx
    ann, bea = ids["Ann Lee"], ids["Bea Cox"]
    cmd.name_partner(conn, None, ann, target=bea)
    cmd.name_partner(conn, None, bea, target=ann)
    cmd.set_level(conn, None, ann, "gold")  # different levels now: the app's event goes and nothing replaces it
    assert events(conn) == []
    p = partnership(conn, comp, ann, bea)
    assert p["mutual"] and p["couples"] == []
    c = cmd.enter_couple(conn, None, p["id"], "b")  # a person decides: Bea (bronze) is evaluated, Ann is not
    row = conn.execute("SELECT evaluated, made_by FROM programme_event_entries WHERE id = ?", (c,)).fetchone()
    assert tuple(row) == ("b", "organiser") and events(conn) == [("Bronze Medal Test 1", "bronze", 1)]
    cmd.set_level(conn, None, ann, "bronze")  # a decision is never undone by the app, even though they now qualify by themselves
    cmd.set_available(conn, None, ann, True)
    assert len(events(conn)) == 1
    with pytest.raises(cmd.ProgrammeError, match="already entered"):
        cmd.enter_couple(conn, None, p["id"])


def test_every_command_in_a_failed_request_leaves_nothing_behind(ctx):
    conn, _comp, ids = ctx
    conn.commit()
    before = conn.execute("SELECT COUNT(*) FROM actions").fetchone()[0]
    cmd.name_partner(conn, None, ids["Ann Lee"], target=ids["Bea Cox"])
    conn.rollback()  # the caller does this when a command fails
    assert conn.execute("SELECT COUNT(*) FROM programme_namings").fetchone()[0] == 0 and conn.execute("SELECT COUNT(*) FROM actions").fetchone()[0] == before
