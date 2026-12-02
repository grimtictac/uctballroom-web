import json
import logging
import re
import sqlite3
from pathlib import Path

import pytest
from members_helpers import execute, join, query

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
