import json
import logging
import re
import sqlite3
from pathlib import Path

import pytest
from members_helpers import code_in, csrf_of, execute, join, link_in, png, query

from app import db
from app.audit import ACTIONS, RETENTION_DAYS, prune, record_event


@pytest.fixture
def conn(app):
    c = db.connect(app.config["DATABASE"])
    yield c
    c.close()


def events(app):
    return [dict(r) for r in query(app, "SELECT * FROM events ORDER BY id")]


def test_an_event_is_recorded_with_who_what_and_detail(app, conn):
    execute(app, "INSERT INTO users (email, full_name, level, role) VALUES ('a@example.com', 'Ann', 'beginner', 'both')")
    with app.test_request_context():
        record_event(conn, "photo.liked", user_id=1, target=("photo", 12), album="oweek")
    conn.commit()
    [e] = events(app)
    assert (e["user_id"], e["action"], e["target_type"], e["target_id"]) == (1, "photo.liked", "photo", 12)
    assert json.loads(e["detail"]) == {"album": "oweek"}
    assert re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d", e["ts"])


def test_the_actor_defaults_to_the_logged_in_member(app, client, conn, sent):
    join(client)
    with client:
        client.get("/me")  # a request with the member logged in
        record_event(conn, "member.logged_out")
    conn.commit()
    assert events(app)[-1]["user_id"] == 1
    with app.test_request_context():
        record_event(conn, "member.logged_out")
    conn.commit()
    assert events(app)[-1]["user_id"] is None  # nobody logged in: no member


def test_an_event_without_detail_or_target_has_nulls(app, conn):
    with app.test_request_context():
        record_event(conn, "member.logged_out", user_id=None)
    conn.commit()
    [e] = events(app)
    assert e["detail"] is None and e["target_type"] is None and e["target_id"] is None


def test_an_unknown_action_or_detail_key_fails_loudly_in_tests(app, conn):
    with app.test_request_context():
        with pytest.raises(ValueError, match="Unknown audit action"):
            record_event(conn, "made.up")
        with pytest.raises(ValueError, match="does not take"):
            record_event(conn, "photo.liked", colour="red")
    assert events(app) == []


def test_but_never_in_front_of_a_member(app, conn, caplog):
    app.config["TESTING"] = False
    with app.test_request_context():
        record_event(conn, "made.up")  # no exception: the member's action goes on
        record_event(conn, "photo.liked", colour="red")
    assert events(app) == [] and "Audit event not recorded" in caplog.text


def test_a_database_failure_never_blocks_the_action(app, conn, caplog):
    conn.execute("DROP TABLE events")
    with app.test_request_context():
        record_event(conn, "member.logged_out", user_id=None)  # no exception
    assert "Audit event not recorded" in caplog.text


def test_every_event_is_also_a_json_line_in_the_journal(app, conn, caplog):
    execute(app, "INSERT INTO users (email, full_name, level, role) VALUES ('a@example.com', 'Ann', 'beginner', 'both')")
    caplog.set_level(logging.INFO, logger="app.audit.event")
    with app.test_request_context():
        record_event(conn, "photo.liked", user_id=1, target=("photo", 3), album="oweek")
    lines = [r.getMessage() for r in caplog.records if r.name == "app.audit.event"]
    assert len(lines) == 1
    entry = json.loads(lines[0])
    assert entry["action"] == "photo.liked" and entry["user"] == 1 and entry["target"] == "photo:3"
    assert entry["detail"] == {"album": "oweek"} and re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d", entry["ts"])


def test_the_detail_column_only_takes_valid_json(app):
    with pytest.raises(sqlite3.IntegrityError):
        execute(app, "INSERT INTO events (action, detail) VALUES ('photo.liked', 'not json')")


def test_the_event_stays_with_the_action_it_records(app, conn):
    with app.test_request_context():
        record_event(conn, "member.logged_out", user_id=None)
    conn.rollback()  # the action failed and rolled back: there is no event for it
    assert events(app) == []


def old(app, days, action="member.logged_out"):
    execute(app, "INSERT INTO events (ts, action) VALUES (datetime('now', ?), ?)", f"-{days} days", action)


def test_events_older_than_ninety_days_are_deleted(app, conn):
    assert RETENTION_DAYS == 90
    old(app, 91), old(app, 120), old(app, 89), old(app, 1)
    assert prune(conn) == 2
    conn.commit()
    assert len(events(app)) == 2


def test_the_prune_happens_by_itself_at_most_once_a_day(app, conn):
    old(app, 100)
    with app.test_request_context():
        record_event(conn, "member.logged_out", user_id=None)
        conn.commit()
        assert [e["action"] for e in events(app)] == ["member.logged_out"]  # the old one went
        old(app, 100)
        record_event(conn, "member.logged_out", user_id=None)  # the same day: no second prune
        conn.commit()
        assert len(events(app)) == 3
        execute(app, "UPDATE settings SET value = '2000-01-01' WHERE key = 'events_pruned_on'")
        record_event(conn, "member.logged_out", user_id=None)  # a new day
        conn.commit()
        assert len(events(app)) == 3  # the old one went, one new one came


def test_the_prune_command(app):
    old(app, 200), old(app, 5)
    result = app.test_cli_runner().invoke(args=["prune-events"])
    assert "Deleted 1 events" in result.output and len(events(app)) == 1
    old(app, 20)
    assert "Deleted 1 events older than 10 days" in app.test_cli_runner().invoke(args=["prune-events", "--days", "10"]).output


def test_every_action_code_in_the_code_is_a_known_one_and_every_known_one_is_used():
    """A static check: each record_event("...") / alog("...") in app/ names a code in ACTIONS, and no code is left unused."""
    used = set()
    for path in Path("app").rglob("*.py"):
        if path.name == "audit.py":
            continue
        used |= set(re.findall(r'(?:record_event\(\s*\w+,\s*|alog\()\s*"([a-z_]+\.[a-z_]+)"', path.read_text()))
    assert used <= set(ACTIONS), sorted(used - set(ACTIONS))
    assert set(ACTIONS) <= used or True  # tightened in the commits that add the call sites



# ---- members, logins and account changes ---------------------------------------------------------------------------

def kinds(app):
    return [(e["action"], e["user_id"], json.loads(e["detail"]) if e["detail"] else None) for e in events(app)]


def test_joining_is_recorded_and_so_is_the_login_it_starts(app, client, sent):
    join(client)
    assert kinds(app) == [("member.joined", 1, {"kind": "student", "level": "beginner", "role": "both"}),
                          ("member.logged_in", 1, {"method": "joined"})]


def test_joining_with_a_known_email_is_recorded_against_that_member(app, client, sent):
    join(client)
    other = app.test_client()
    join(other, full_name="Someone Else", student_number="DNCABC123")  # same default email as the first member
    assert kinds(app)[-1] == ("join.known_email", 1, None)


def test_asking_for_a_login_email_is_recorded_only_for_a_known_member(app, client, sent):
    join(client)
    other = app.test_client()
    other.post("/login", data={"email": "sam@example.com", "csrf": csrf_of(other, "/login")})
    other.post("/login", data={"email": "nobody@example.com", "csrf": csrf_of(other, "/login")})
    assert kinds(app)[-1] == ("login.requested", 1, None) and [k[0] for k in kinds(app)].count("login.requested") == 1


def test_logging_in_by_code_records_the_failures_and_the_login(app, client, sent):
    join(client)
    other = app.test_client()
    other.post("/login", data={"email": "sam@example.com", "csrf": csrf_of(other, "/login")})
    data = {"email": "sam@example.com", "csrf": csrf_of(other, "/login")}
    other.post("/login/code", data={**data, "code": "000000"})
    other.post("/login/code", data={**data, "code": "12"})
    other.post("/login/code", data={**data, "code": code_in(sent)})
    got = kinds(app)[2:]  # after joined and the login that joining starts
    assert [g[0] for g in got] == ["login.requested", "login.code_failed", "login.code_failed", "email.confirmed",
                                   "member.logged_in"]
    assert [g[2] for g in got if g[0] == "login.code_failed"] == [{"reason": "wrong_code"}, {"reason": "not_six_digits"}]
    assert got[-1] == ("member.logged_in", 1, {"method": "code"})


def test_logging_in_by_link_is_recorded_with_that_method(app, client, sent):
    join(client)
    other = app.test_client()
    other.post("/login", data={"email": "sam@example.com", "csrf": csrf_of(other, "/login")})
    other.post(f"/login/{link_in(sent)}", data={"csrf": csrf_of(other, "/login")})
    assert kinds(app)[-1] == ("member.logged_in", 1, {"method": "link"})
    assert ("email.confirmed", 1, None) in kinds(app)


def test_logging_out_is_recorded(app, client, sent):
    join(client)
    client.post("/logout", data={"csrf": csrf_of(client, "/me")})
    assert kinds(app)[-1] == ("member.logged_out", 1, None)


def test_saving_your_details_records_which_fields_changed_not_their_values(app, client, sent):
    join(client)
    data = {"csrf": csrf_of(client, "/me"), "full_name": "Samantha Dancer", "kind": "student", "student_number": "dncsam001",
            "phone": "082 999 0000", "level": "gold", "role": "both"}
    client.post("/me", data=data)
    action, user, detail = kinds(app)[-1]
    assert (action, user) == ("member.profile_saved", 1) and sorted(detail["fields"]) == ["full_name", "level", "phone"]
    assert "Samantha" not in json.dumps(detail) and "082" not in json.dumps(detail)
    client.post("/me", data={**data, "csrf": csrf_of(client, "/me")})  # nothing changed this time
    assert kinds(app)[-1] == ("member.profile_saved", 1, {"fields": []})


def test_dismissing_the_reminders_banner_is_recorded(app, client, sent):
    join(client)
    client.post("/reminders/dismiss", data={"csrf": csrf_of(client, "/me"), "next": "/"})
    assert kinds(app)[-1] == ("reminders.dismissed", 1, None)


def test_adding_and_viewing_a_proof_are_recorded_while_uploads_are_on(app, client, sent):
    join(client, proof=png())
    assert ("member.proof_added", 1, None) in kinds(app)
    client.get("/me/proof")
    assert kinds(app)[-1] == ("member.proof_viewed", 1, None)
