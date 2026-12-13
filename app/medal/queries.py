"""Reading: what the coordinator's screen and the commands need to know. Nothing here writes, except `competition` (which makes the one the
site is configured for the first time it is asked for)."""
from flask import current_app

KINDS = {"medal-test": "Medal test", "competition": "Competition", "intervarsity": "Intervarsity"}


def competition(conn, slug=None):
    """The competition this site works with (config MEDAL_COMPETITION, 'medal-test' by default), made on first use."""
    slug = slug or current_app.config.get("MEDAL_COMPETITION", "medal-test")
    row = conn.execute("SELECT * FROM competitions WHERE slug = ?", (slug,)).fetchone()
    if not row:
        conn.execute("INSERT INTO competitions (slug, name) VALUES (?, ?)", (slug, slug.replace("-", " ").capitalize()))
        row = conn.execute("SELECT * FROM competitions WHERE slug = ?", (slug,)).fetchone()
    return row


def users_by_id(conn):
    return {r["id"]: r for r in conn.execute(
        "SELECT id, full_name, phone, email, student_number, level, role FROM users")}


def entries(conn, comp_id, live_only=False):
    sql = "SELECT * FROM entries WHERE competition_id = ?" + (" AND withdrawn = 0" if live_only else "") + " ORDER BY id"
    return conn.execute(sql, (comp_id,)).fetchall()


def unresolved_namings(conn, comp_id):
    """Typed names not linked to an entry yet, from entries that are still in."""
    return conn.execute(
        "SELECT n.* FROM namings n JOIN entries e ON e.id = n.entry_id "
        "WHERE e.competition_id = ? AND e.withdrawn = 0 AND n.target_entry_id IS NULL ORDER BY n.id", (comp_id,)).fetchall()


def dismissed(conn, comp_id):
    return {(r["naming_id"], r["entry_id"]) for r in conn.execute(
        "SELECT d.naming_id, d.entry_id FROM link_dismissals d JOIN entries e ON e.id = d.entry_id WHERE e.competition_id = ?", (comp_id,))}


def partnerships(conn, comp_id):
    """Every partnership with its status: Confirmed (both named each other, or an organiser confirmed it), Pending (one of them named the
    other), or Ended (nobody names the other now, or one has withdrawn). Rows are dicts with a, b (entry ids, a < b) and `couples` (the
    events it is entered in: event_entry id, event id, event name, evaluated)."""
    rows = conn.execute("SELECT * FROM partnerships WHERE competition_id = ? ORDER BY id", (comp_id,)).fetchall()
    named = {(r["entry_id"], r["target_entry_id"]) for r in conn.execute(
        "SELECT n.entry_id, n.target_entry_id FROM namings n JOIN entries e ON e.id = n.entry_id "
        "WHERE e.competition_id = ? AND n.target_entry_id IS NOT NULL", (comp_id,))}
    withdrawn = {r["id"] for r in conn.execute("SELECT id FROM entries WHERE competition_id = ? AND withdrawn = 1", (comp_id,))}
    couples = {}
    for r in conn.execute(
            "SELECT ee.id, ee.partnership_id, ee.event_id, ee.evaluated, ev.name AS event_name FROM event_entries ee "
            "JOIN events ev ON ev.id = ee.event_id WHERE ev.competition_id = ? ORDER BY ev.position, ev.id", (comp_id,)):
        couples.setdefault(r["partnership_id"], []).append(dict(r))
    out = []
    for p in rows:
        a, b = p["entry_a"], p["entry_b"]
        mutual = (a, b) in named and (b, a) in named
        if a in withdrawn or b in withdrawn:
            status = "Ended"
        elif p["confirmed"] or mutual:
            status = "Confirmed"
        elif (a, b) in named or (b, a) in named:
            status = "Pending"
        else:
            status = "Ended"
        out.append({"id": p["id"], "a": a, "b": b, "confirmed": bool(p["confirmed"]), "status": status,
                    "named_by": [x for x, y in ((a, b), (b, a)) if (x, y) in named], "couples": couples.get(p["id"], [])})
    return out


def entry_status(entry, parts):
    """Withdrawn, Seeking (no partner yet), Pending (partners named, none mutual) or Confirmed (at least one partner both ways)."""
    if entry["withdrawn"]:
        return "Withdrawn"
    mine = [p["status"] for p in parts if entry["id"] in (p["a"], p["b"]) and p["status"] != "Ended"]
    if "Confirmed" in mine:
        return "Confirmed"
    return "Pending" if mine else "Seeking"


def events(conn, comp_id):
    return conn.execute("SELECT * FROM events WHERE competition_id = ? ORDER BY position, COALESCE(starts_at, ''), id", (comp_id,)).fetchall()
