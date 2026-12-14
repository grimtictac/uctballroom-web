"""What can be done to entries, partnerships and events. Each command checks its inputs, changes ordinary rows and records an audit action
(app/audit.py) on the caller's connection, so the two commit or roll back together. None of them commits: the caller does. A refused
command raises ProgrammeError with a message that is fine to show.

`actor` is the user who did it (an admin for now), or None for the system (the matcher, the seed command, and the events the app makes).

There is no step where anyone confirms a pair. When two entries name each other at the same level the app makes the medal-test event and
enters them in it (`sync_events`, run after anything that could change that); it takes the event away again if that stops being true.
A pair at different levels waits for an organiser's decision (`enter_couple`).
"""
import sqlite3
import unicodedata

from ..audit import record_action
from ..members import LEVELS
from . import matching, queries

LEVEL_SLUGS = [slug for slug, _ in LEVELS]
MAX_TEXT = 100


class ProgrammeError(Exception):
    pass


def _text(value, what):
    text = " ".join((value or "").split())
    if len(text) > MAX_TEXT:
        raise ProgrammeError(f"Please keep the {what} under {MAX_TEXT} characters.")
    if any(unicodedata.category(c).startswith("C") for c in text):
        raise ProgrammeError(f"The {what} has characters that cannot be used.")
    return text


def _level(value):
    if value not in LEVEL_SLUGS:
        raise ProgrammeError("Choose one of the levels.")
    return value


def _entry(conn, entry_id, live=True):
    row = conn.execute("SELECT * FROM programme_entries WHERE id = ?", (entry_id,)).fetchone()
    if not row or (live and row["withdrawn"]):
        raise ProgrammeError("That entry does not exist or has been withdrawn.")
    return row


def _name(conn, entry_id):
    row = conn.execute("SELECT u.full_name FROM programme_entries e JOIN users u ON u.id = e.user_id WHERE e.id = ?", (entry_id,)).fetchone()
    return row["full_name"] if row else "(deleted member)"


def _naming(conn, naming_id):
    row = conn.execute("SELECT * FROM programme_namings WHERE id = ?", (naming_id,)).fetchone()
    if not row:
        raise ProgrammeError("That naming does not exist any more.")
    return row


def _event(conn, event_id):
    row = conn.execute("SELECT * FROM programme_events WHERE id = ?", (event_id,)).fetchone()
    if not row:
        raise ProgrammeError("That event does not exist.")
    return row


def _couple(conn, event_entry_id):
    row = conn.execute(
        "SELECT ee.*, p.entry_a, p.entry_b, ev.name AS event_name FROM programme_event_entries ee JOIN programme_partnerships p ON p.id = ee.partnership_id "
        "JOIN programme_events ev ON ev.id = ee.event_id WHERE ee.id = ?", (event_entry_id,)).fetchone()
    if not row:
        raise ProgrammeError("That couple is not in an event.")
    return row


def ensure_partnership(conn, comp_id, a, b):
    """The partnership row for two entries (made if it is not there yet). Returns its id."""
    lo, hi = sorted((a, b))
    row = conn.execute("SELECT id FROM programme_partnerships WHERE entry_a = ? AND entry_b = ?", (lo, hi)).fetchone()
    if row:
        return row["id"]
    return conn.execute("INSERT INTO programme_partnerships (programme_id, entry_a, entry_b) VALUES (?, ?, ?)", (comp_id, lo, hi)).lastrowid


# ---- entries --------------------------------------------------------------------------------------------------------------------------

def create_event(conn, actor, comp_id, name, level=None, starts_at=None):
    name = _text(name, "name")
    if not name:
        raise ProgrammeError("Give the event a name.")
    if level:
        _level(level)
    starts_at = _text(starts_at, "time") or None
    if conn.execute("SELECT 1 FROM programme_events WHERE programme_id = ? AND name = ?", (comp_id, name)).fetchone():
        raise ProgrammeError("There is already an event with that name.")
    position = conn.execute("SELECT COALESCE(MAX(position), 0) + 1 FROM programme_events WHERE programme_id = ?", (comp_id,)).fetchone()[0]
    event_id = conn.execute("INSERT INTO programme_events (programme_id, name, level, starts_at, position) VALUES (?, ?, ?, ?, ?)",
                            (comp_id, name, level or None, starts_at, position)).lastrowid
    record_action(conn, "programme.event_created", user_id=actor, target=("event", event_id), name=name, level=level or None, starts_at=starts_at)
    return event_id


def change_event(conn, actor, event_id, name, level=None, starts_at=None):
    event = _event(conn, event_id)
    name = _text(name, "name")
    if not name:
        raise ProgrammeError("Give the event a name.")
    if level:
        _level(level)
    starts_at = _text(starts_at, "time") or None
    if conn.execute("SELECT 1 FROM programme_events WHERE programme_id = ? AND name = ? AND id != ?", (event["programme_id"], name, event_id)).fetchone():
        raise ProgrammeError("There is already an event with that name.")
    conn.execute("UPDATE programme_events SET name = ?, level = ?, starts_at = ? WHERE id = ?", (name, level or None, starts_at, event_id))
    record_action(conn, "programme.event_changed", user_id=actor, target=("event", event_id), name=name, level=level or None, starts_at=starts_at)


def create_entry(conn, actor, comp_id, user_id, level=None):
    """Enter a member. The level defaults to the one on their account. A strong identifier match then links anything already typed for them."""
    user = queries.users_by_id(conn).get(user_id)
    if not user:
        raise ProgrammeError("There is no such member.")
    if conn.execute("SELECT 1 FROM programme_entries WHERE programme_id = ? AND user_id = ? AND withdrawn = 0", (comp_id, user_id)).fetchone():
        raise ProgrammeError("That member is already entered.")
    level = _level(level or user["level"])
    conn.execute("DELETE FROM programme_entries WHERE programme_id = ? AND user_id = ? AND withdrawn = 1", (comp_id, user_id))  # coming back after withdrawing
    entry_id = conn.execute("INSERT INTO programme_entries (programme_id, user_id, level) VALUES (?, ?, ?)", (comp_id, user_id, level)).lastrowid
    record_action(conn, "programme.entry_created", user_id=actor, target=("entry", entry_id), member=user["full_name"], level=level)
    auto_link(conn, actor, comp_id)
    return entry_id


def set_level(conn, actor, entry_id, level):
    entry = _entry(conn, entry_id)
    level = _level(level)
    conn.execute("UPDATE programme_entries SET level = ? WHERE id = ?", (level, entry_id))
    record_action(conn, "programme.entry_level_changed", user_id=actor, target=("entry", entry_id), member=_name(conn, entry_id), level=level,
                  was=entry["level"])
    sync_events(conn, entry["programme_id"])


def set_available(conn, actor, entry_id, available):
    _entry(conn, entry_id)
    conn.execute("UPDATE programme_entries SET available = ? WHERE id = ?", (int(bool(available)), entry_id))
    record_action(conn, "programme.entry_available_set", user_id=actor, target=("entry", entry_id), member=_name(conn, entry_id),
                  available=bool(available))


def withdraw(conn, actor, entry_id):
    """An entry leaves. Their couples are taken out of every event (an event the app made goes with its last couple); the row is kept for the
    record."""
    entry = _entry(conn, entry_id)
    couples = conn.execute("SELECT ee.id FROM programme_event_entries ee JOIN programme_partnerships p ON p.id = ee.partnership_id "
                           "WHERE ? IN (p.entry_a, p.entry_b)", (entry_id,)).fetchall()
    conn.execute("UPDATE programme_entries SET withdrawn = 1 WHERE id = ?", (entry_id,))
    record_action(conn, "programme.entry_withdrawn", user_id=actor, target=("entry", entry_id), member=_name(conn, entry_id), left_events=len(couples))
    for c in couples:
        remove_from_event(conn, None, c["id"])
    sync_events(conn, entry["programme_id"])


# ---- naming partners ------------------------------------------------------------------------------------------------------------------

def name_partner(conn, actor, entry_id, text="", identifier="", target=None):
    """Entry `entry_id` says who it wants to dance with: another entry (`target`), or a typed name with an optional identifier. Free text is
    linked straight away if an identifier matches exactly one entry. Returns the naming's id."""
    entry = _entry(conn, entry_id)
    text, identifier = _text(text, "name"), _text(identifier, "identifier")
    if target is not None:
        other = _entry(conn, target)
        if other["id"] == entry_id or other["programme_id"] != entry["programme_id"]:
            raise ProgrammeError("Nobody can be their own partner." if other["id"] == entry_id else "That entry is in another programme.")
        if conn.execute("SELECT 1 FROM programme_namings WHERE entry_id = ? AND target_entry_id = ?", (entry_id, target)).fetchone():
            raise ProgrammeError("They have already named that partner.")
    elif not text and not identifier:
        raise ProgrammeError("Give a name, or choose an entry.")
    elif identifier and not matching.normalise_identifier(identifier):
        raise ProgrammeError("That is not a student number, email address or phone number.")
    naming_id = conn.execute(
        "INSERT INTO programme_namings (entry_id, text, identifier, target_entry_id, linked_by) VALUES (?, ?, ?, ?, ?)",
        (entry_id, text, identifier, target, "chosen" if target is not None else "")).lastrowid
    if target is not None:
        ensure_partnership(conn, entry["programme_id"], entry_id, target)
    record_action(conn, "programme.partner_named", user_id=actor, target=("entry", entry_id), member=_name(conn, entry_id),
                  partner=_name(conn, target) if target is not None else None, text=text or None, identifier=identifier or None)
    auto_link(conn, actor, entry["programme_id"])
    sync_events(conn, entry["programme_id"])
    return naming_id


def unname_partner(conn, actor, naming_id):
    n = _naming(conn, naming_id)
    conn.execute("DELETE FROM programme_namings WHERE id = ?", (naming_id,))
    record_action(conn, "programme.partner_unnamed", user_id=actor, target=("entry", n["entry_id"]), member=_name(conn, n["entry_id"]),
                  partner=_name(conn, n["target_entry_id"]) if n["target_entry_id"] else None, text=n["text"] or None)
    sync_events(conn, _entry(conn, n["entry_id"], live=False)["programme_id"])


def change_partner(conn, actor, naming_id, text="", identifier="", target=None):
    """Replace one partner by another: the old naming is taken back and a new one made, together. Returns the new naming's id."""
    n = _naming(conn, naming_id)
    unname_partner(conn, actor, naming_id)
    return name_partner(conn, actor, n["entry_id"], text, identifier, target)


def link_partner(conn, actor, naming_id, entry_id, by="organiser", evidence=""):
    n = _naming(conn, naming_id)
    if n["target_entry_id"] is not None:
        raise ProgrammeError("That name is already linked to an entry.")
    namer, other = _entry(conn, n["entry_id"]), _entry(conn, entry_id)
    if other["id"] == namer["id"]:
        raise ProgrammeError("Nobody can be their own partner.")
    conn.execute("UPDATE programme_namings SET target_entry_id = ?, linked_by = ?, evidence = ? WHERE id = ?", (entry_id, by, evidence, naming_id))
    ensure_partnership(conn, namer["programme_id"], namer["id"], entry_id)
    record_action(conn, "programme.partner_linked", user_id=actor, target=("entry", namer["id"]), member=_name(conn, namer["id"]),
                  partner=_name(conn, entry_id), by=by, evidence=evidence or None)
    sync_events(conn, namer["programme_id"])


def dismiss_link(conn, actor, naming_id, entry_id):
    n = _naming(conn, naming_id)
    _entry(conn, entry_id)
    conn.execute("INSERT OR IGNORE INTO programme_link_dismissals (naming_id, entry_id) VALUES (?, ?)", (naming_id, entry_id))
    record_action(conn, "programme.link_dismissed", user_id=actor, target=("entry", n["entry_id"]), member=_name(conn, n["entry_id"]),
                  partner=_name(conn, entry_id))


def auto_link(conn, actor, comp_id):
    """Link every typed name that has exactly one strong (identifier) match, as the matcher. Everything weaker waits for a person. Run after a
    new entry or a new naming: the first catches people who joined after they were named, the second people already entered. Returns the
    links made as [(naming id, entry id)]."""
    users = queries.users_by_id(conn)
    live = queries.entries(conn, comp_id, live_only=True)
    by_id = {e["id"]: e for e in live}
    dismissed = queries.dismissed(conn, comp_id)
    made = []
    for n in queries.unresolved_namings(conn, comp_id):
        best = matching.strong_match(matching.candidates(n, by_id.get(n["entry_id"]), live, users, dismissed))
        if best:
            link_partner(conn, actor, n["id"], best.entry_id, by="matcher", evidence="identifier")
            made.append((n["id"], best.entry_id))
    return made


# ---- events ---------------------------------------------------------------------------------------------------------------------------

def _check_evaluated(who):
    if who not in ("both", "a", "b"):
        raise ProgrammeError("Choose both, or one of the two.")


def _busy(conn, event_id, entries, ignore=None):
    """The name of the first of `entries` who already dances in the event (not counting the couple `ignore`), or None."""
    for e in entries:
        row = conn.execute("SELECT 1 FROM programme_event_dancers WHERE event_id = ? AND entry_id = ? AND event_entry_id IS NOT ?", (event_id, e, ignore)).fetchone()
        if row:
            return _name(conn, e)
    return None


def enter_event(conn, actor, event_id, partnership_id, who=None, made_by="organiser"):
    """Enter a couple in an event. `who` is who is evaluated: 'both', 'a' or 'b' (the first or second entry of the pair; the other is
    unevaluated); both by default. Level plays no part. Each dancer can be in an event with one partner only."""
    event = _event(conn, event_id)
    p = conn.execute("SELECT * FROM programme_partnerships WHERE id = ?", (partnership_id,)).fetchone()
    if not p:
        raise ProgrammeError("That partnership does not exist.")
    a, b = _entry(conn, p["entry_a"]), _entry(conn, p["entry_b"])
    if event["programme_id"] != p["programme_id"]:
        raise ProgrammeError("That event is in another programme.")
    if next(x for x in queries.partnerships(conn, p["programme_id"]) if x["id"] == partnership_id)["status"] == "Ended":
        raise ProgrammeError("Nobody is naming each other any more, so they cannot be entered together.")
    who = who or "both"
    _check_evaluated(who)
    busy = _busy(conn, event_id, (a["id"], b["id"]))
    if busy:
        raise ProgrammeError(f"{busy} is already in {event['name']} with someone.")
    couple_id = conn.execute("INSERT INTO programme_event_entries (event_id, partnership_id, evaluated, made_by) VALUES (?, ?, ?, ?)",
        (event_id, partnership_id, who, made_by)).lastrowid
    for e in (a["id"], b["id"]):
        try:
            conn.execute("INSERT INTO programme_event_dancers (event_id, entry_id, event_entry_id) VALUES (?, ?, ?)", (event_id, e, couple_id))
        except sqlite3.IntegrityError:  # the database's own rule, behind the check above
            raise ProgrammeError(f"{_name(conn, e)} is already in {event['name']} with someone.") from None
    if made_by == "system":  # the app did it: they named each other
        record_action(conn, "programme.couple_confirmed", user_id=actor, target=("event", event_id), event=event["name"], member=_name(conn, a["id"]),
                      partner=_name(conn, b["id"]), evaluated=who)
    else:  # a person did it: an approval
        record_action(conn, "programme.couple_approved", user_id=actor, target=("event", event_id), event=event["name"], member=_name(conn, a["id"]),
                      partner=_name(conn, b["id"]), evaluated=who)
    return couple_id


def set_evaluated(conn, actor, couple_id, who):
    c = _couple(conn, couple_id)
    _check_evaluated(who)
    conn.execute("UPDATE programme_event_entries SET evaluated = ? WHERE id = ?", (who, couple_id))
    record_action(conn, "programme.evaluated_changed", user_id=actor, target=("event", c["event_id"]), event=c["event_name"],
                  member=_name(conn, c["entry_a"]), partner=_name(conn, c["entry_b"]), evaluated=who)


def move_to_event(conn, actor, couple_id, event_id):
    c = _couple(conn, couple_id)
    event = _event(conn, event_id)
    if event_id == c["event_id"]:
        return
    if event["programme_id"] != conn.execute("SELECT programme_id FROM programme_events WHERE id = ?", (c["event_id"],)).fetchone()[0]:
        raise ProgrammeError("That event is in another programme.")
    busy = _busy(conn, event_id, (c["entry_a"], c["entry_b"]))
    if busy:
        raise ProgrammeError(f"{busy} is already in {event['name']} with someone.")
    conn.execute("UPDATE programme_event_entries SET event_id = ? WHERE id = ?", (event_id, couple_id))
    conn.execute("UPDATE programme_event_dancers SET event_id = ? WHERE event_entry_id = ?", (event_id, couple_id))
    record_action(conn, "programme.couple_moved", user_id=actor, target=("event", event_id), event=event["name"], was=c["event_name"],
                  member=_name(conn, c["entry_a"]), partner=_name(conn, c["entry_b"]))


def remove_from_event(conn, actor, couple_id):
    c = _couple(conn, couple_id)
    conn.execute("DELETE FROM programme_event_entries WHERE id = ?", (couple_id,))
    record_action(conn, "programme.couple_removed", user_id=actor, target=("event", c["event_id"]), event=c["event_name"],
                  member=_name(conn, c["entry_a"]), partner=_name(conn, c["entry_b"]))
    event = _event(conn, c["event_id"])
    if event["auto"] and not conn.execute("SELECT 1 FROM programme_event_entries WHERE event_id = ?", (c["event_id"],)).fetchone():
        conn.execute("DELETE FROM programme_events WHERE id = ?", (c["event_id"],))
        record_action(conn, "programme.event_removed", user_id=actor, name=event["name"])


# ---- events the app makes -------------------------------------------------------------------------------------------------------------

def _new_medal_event(conn, comp_id, level):
    """An event for one couple at `level`, named 'Beginner Medal Test 3' (the next free number for that level); flagged auto so it goes with its
    last couple."""
    label, n = dict(LEVELS)[level], 1
    taken = {r[0] for r in conn.execute("SELECT name FROM programme_events WHERE programme_id = ?", (comp_id,))}
    while f"{label} Medal Test {n}" in taken:
        n += 1
    event_id = create_event(conn, None, comp_id, f"{label} Medal Test {n}", level)
    conn.execute("UPDATE programme_events SET auto = 1 WHERE id = ?", (event_id,))
    return event_id


def _qualifies(p, entries):
    """Do these two still qualify for an event of their own? They named each other, both are still in, at the same level."""
    a, b = entries.get(p["a"]), entries.get(p["b"])
    return bool(p["mutual"] and a and b and not a["withdrawn"] and not b["withdrawn"] and a["level"] == b["level"])


def sync_events(conn, comp_id):
    """Make the medal-test events that should exist by themselves and take away the ones that should not. A pair who named each other at the
    same level, when neither is in an event yet, is entered in an event of its own. A couple the app made, whose pair no longer qualifies (one
    took the other back, changed level or withdrew), is taken out again (and its event goes if nobody is left in it). Anything else that
    needs a decision is a request (queries.requests); couples a person decided are never touched. Safe to run any number of times."""
    entries = {e["id"]: e for e in queries.entries(conn, comp_id)}
    parts = queries.partnerships(conn, comp_id)
    for p in parts:
        if not _qualifies(p, entries):
            for c in p["couples"]:
                if c["made_by"] == "system":
                    remove_from_event(conn, None, c["id"])
    parts = queries.partnerships(conn, comp_id)
    busy = {e for p in parts if p["couples"] for e in (p["a"], p["b"])}  # in an event already, with anyone
    for p in parts:
        if _qualifies(p, entries) and not p["couples"] and p["a"] not in busy and p["b"] not in busy:
            enter_event(conn, None, _new_medal_event(conn, comp_id, entries[p["a"]]["level"]), p["id"], made_by="system")
            busy |= {p["a"], p["b"]}


def enter_couple(conn, actor, partnership_id, who=None):
    """Approve a request: an organiser's decision to enter a pair the app did not enter by itself (see queries.requests): a new medal-test
    event for them, at the level of whoever is evaluated. `who` is 'a', 'b' or 'both' (both by default)."""
    p = conn.execute("SELECT * FROM programme_partnerships WHERE id = ?", (partnership_id,)).fetchone()
    if not p:
        raise ProgrammeError("That pair does not exist.")
    a, b = _entry(conn, p["entry_a"]), _entry(conn, p["entry_b"])
    if conn.execute("SELECT 1 FROM programme_event_entries WHERE partnership_id = ?", (partnership_id,)).fetchone():
        raise ProgrammeError("They are already entered.")
    who = who or "both"
    _check_evaluated(who)
    level = (b if who == "b" else a)["level"]
    return enter_event(conn, actor, _new_medal_event(conn, p["programme_id"], level), partnership_id, who, made_by="organiser")


def decline_request(conn, actor, partnership_id):
    """Turn down a one-way request by taking the asker's naming back. (A request where they named each other has nobody to take back: change
    the namings on the entry instead.)"""
    p = conn.execute("SELECT * FROM programme_partnerships WHERE id = ?", (partnership_id,)).fetchone()
    if not p:
        raise ProgrammeError("That pair does not exist.")
    req = next((r for r in queries.requests(conn, p["programme_id"]) if r["partnership"] == partnership_id), None)
    if not req or req["kind"] != "one-way":
        raise ProgrammeError("There is no one-way request for them to turn down.")
    other = p["entry_b"] if req["asker"] == p["entry_a"] else p["entry_a"]
    for n in conn.execute("SELECT id FROM programme_namings WHERE entry_id = ? AND target_entry_id = ?", (req["asker"], other)).fetchall():
        unname_partner(conn, actor, n["id"])
