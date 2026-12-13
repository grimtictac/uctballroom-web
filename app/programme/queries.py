"""Reading: what the coordinator's screen and the commands need to know. Nothing here writes, except `competition` (which makes the one the
site is configured for the first time it is asked for)."""
from flask import current_app

KINDS = {"medal-test": "Medal test", "competition": "Competition", "intervarsity": "Intervarsity"}


def competition(conn, slug=None):
    """The competition this site works with (config MEDAL_COMPETITION, 'medal-test' by default), made on first use."""
    slug = slug or current_app.config.get("MEDAL_COMPETITION", "medal-test")
    row = conn.execute("SELECT * FROM programmes WHERE slug = ?", (slug,)).fetchone()
    if not row:
        conn.execute("INSERT INTO programmes (slug, name) VALUES (?, ?)", (slug, slug.replace("-", " ").capitalize()))
        row = conn.execute("SELECT * FROM programmes WHERE slug = ?", (slug,)).fetchone()
    return row


def users_by_id(conn):
    return {r["id"]: r for r in conn.execute(
        "SELECT id, full_name, phone, email, student_number, level, role FROM users")}


def entries(conn, comp_id, live_only=False):
    sql = "SELECT * FROM programme_entries WHERE programme_id = ?" + (" AND withdrawn = 0" if live_only else "") + " ORDER BY id"
    return conn.execute(sql, (comp_id,)).fetchall()


def unresolved_namings(conn, comp_id):
    """Typed names not linked to an entry yet, from entries that are still in."""
    return conn.execute(
        "SELECT n.* FROM programme_namings n JOIN programme_entries e ON e.id = n.entry_id "
        "WHERE e.programme_id = ? AND e.withdrawn = 0 AND n.target_entry_id IS NULL ORDER BY n.id", (comp_id,)).fetchall()


def dismissed(conn, comp_id):
    return {(r["naming_id"], r["entry_id"]) for r in conn.execute(
        "SELECT d.naming_id, d.entry_id FROM programme_link_dismissals d JOIN programme_entries e ON e.id = d.entry_id WHERE e.programme_id = ?", (comp_id,))}


def partnerships(conn, comp_id):
    """Every pair of entries where at least one has named the other, with its status: Mutual (both named each other), One-way (only one did)
    or Ended (nobody names the other now, or one has withdrawn). A pair is not a couple: a couple is a pair entered in an event. Rows are dicts
    with a, b (entry ids, a < b), mutual, status, named_by (the entries that named the other) and `couples` (the events it is entered in:
    event_entry id, event id, event name, evaluated, made_by, auto)."""
    rows = conn.execute("SELECT * FROM programme_partnerships WHERE programme_id = ? ORDER BY id", (comp_id,)).fetchall()
    named = {(r["entry_id"], r["target_entry_id"]) for r in conn.execute(
        "SELECT n.entry_id, n.target_entry_id FROM programme_namings n JOIN programme_entries e ON e.id = n.entry_id "
        "WHERE e.programme_id = ? AND n.target_entry_id IS NOT NULL", (comp_id,))}
    withdrawn = {r["id"] for r in conn.execute("SELECT id FROM programme_entries WHERE programme_id = ? AND withdrawn = 1", (comp_id,))}
    couples = {}
    for r in conn.execute(
            "SELECT ee.id, ee.partnership_id, ee.event_id, ee.evaluated, ee.made_by, ev.name AS event_name, ev.auto FROM programme_event_entries ee "
            "JOIN programme_events ev ON ev.id = ee.event_id WHERE ev.programme_id = ? ORDER BY ev.position, ev.id", (comp_id,)):
        couples.setdefault(r["partnership_id"], []).append(dict(r))
    out = []
    for p in rows:
        a, b = p["entry_a"], p["entry_b"]
        mutual = (a, b) in named and (b, a) in named and a not in withdrawn and b not in withdrawn
        if a in withdrawn or b in withdrawn:
            status = "Ended"
        elif mutual:
            status = "Mutual"
        elif (a, b) in named or (b, a) in named:
            status = "One-way"
        else:
            status = "Ended"
        out.append({"id": p["id"], "a": a, "b": b, "mutual": mutual, "status": status,
                    "named_by": [x for x, y in ((a, b), (b, a)) if (x, y) in named], "couples": couples.get(p["id"], [])})
    return out


def events(conn, comp_id):
    return conn.execute("SELECT * FROM programme_events WHERE programme_id = ? ORDER BY position, COALESCE(starts_at, ''), id", (comp_id,)).fetchall()
