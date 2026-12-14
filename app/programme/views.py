"""The coordinator's screen: /admin/medals (admin only, like the rest of /admin; real roles for the chair and the coordinator come later).

Every action on it is a command (app/medal/commands.py) that changes ordinary rows and records an audit action; the page is then shown
again with what happened. A refused command rolls back and says why.
"""
import csv
import io
import json
from urllib.parse import parse_qsl, urlencode, urlsplit

from flask import Response, abort, redirect, render_template, request, url_for
from flask_login import current_user

from ..admin import bp
from ..audit import ACTION_TYPES, describe, record_action, sast
from ..db import get_db
from ..entry import signup_open
from ..members import LEVELS, ROLES
from . import commands as cmd
from . import matching, queries, rules

LEVEL_LABEL, ROLE_LABEL = dict(LEVELS), dict(ROLES)
SHOWN_ACTIONS = 150


def _back(message="", ok=True):
    """Back to the page the form was on (`back`, one of the medal pages with its filters), saying what happened."""
    target = request.form.get("back", "")
    if not target.startswith("/admin/medals") or "//" in target or "\\" in target:
        target = url_for("admin.medals")
    parts = urlsplit(target)
    query = [(k, v) for k, v in parse_qsl(parts.query) if k not in ("msg", "ok")]
    if message:
        query += [("msg", message), ("ok", str(int(ok)))]
    return redirect(parts.path + ("?" + urlencode(query) if query else ""))


def _int(name):
    value = request.form.get(name, type=int)
    if value is None:
        raise cmd.ProgrammeError("Something was missing from that form.")
    return value


def _do(action, done="Done."):
    """Run `action(conn)` as the coordinator, then commit; a refused action rolls back and is shown as a message."""
    conn = get_db()
    try:
        action(conn)
        conn.commit()
    except cmd.ProgrammeError as e:
        conn.rollback()
        return _back(str(e), ok=False)
    return _back(done)


ISSUES = {"asked": "Asked", "levels": "Different levels", "busy": "Already in another event", "unmatched": "Unmatched name",
          "also": "Also has someone else", "listedyou": "Listed by someone, not listed back", "withdrawn": "Withdrawn partner"}


def _issues(partners):
    """The kinds of issue among one entry's partners, as a set of ISSUES keys (what the Issue filter looks for)."""
    found = set()
    for m in partners:
        if m["state"] == "approval":
            found |= {code for code, _ in m["reasons"] if code in ISSUES}
        elif m["state"] == "unmatched":
            found.add("unmatched")
        elif m["state"] == "withdrawn":
            found.add("withdrawn")
        elif m["state"] == "info":
            found.add("listedyou" if m["inbound"] else "also" if m["also"] else "")
    found.discard("")
    return found


def _reason_parts(request, mine, other, name, doing, level):
    """Why one partner waits for approval, as [(code, sentence)]: `asked`, `levels` or `busy` (or `mutual` when none applies). The screen shows
    an icon for each code and the sentence as its tooltip. `doing` says who is already in an event (entry id -> (event name, who with)); `level` is
    an entry's level as a label."""
    if request["kind"] == "one-way":
        asker = request["asker"]
        return [("asked", f"{name(asker)} asked; {name(other if asker == mine else mine)} is available to partner")]
    a, b = request["a"], request["b"]
    parts = [("levels", f"{name(a)} ({level(a)}) and {name(b)} ({level(b)}) are at different levels")] if level(a) != level(b) else []
    parts += [("busy", f"{name(x)} is already doing {doing[x][0]} with {doing[x][1]}") for x in (a, b) if x in doing]
    return parts or [("mutual", "They named each other")]


def _reason(request, name):
    """Why a pair waits for approval, naming the people (so the same words read right on either dancer's row)."""
    if request["kind"] == "one-way":
        asker = request["asker"]
        target = request["b"] if asker == request["a"] else request["a"]
        return f"{name(asker)} asked {name(target)}, who is available to partner"
    return f"{name(request['a'])} and {name(request['b'])} named each other: {request['why']}"


def build(conn):
    comp = queries.programme(conn)
    cid = comp["id"]
    users = queries.users_by_id(conn)
    entry_rows = queries.entries(conn, cid)
    live = [e for e in entry_rows if not e["withdrawn"]]
    by_id = {e["id"]: e for e in entry_rows}
    name = lambda eid: users[by_id[eid]["user_id"]]["full_name"] if eid in by_id and by_id[eid]["user_id"] in users else "(deleted member)"
    parts = queries.partnerships(conn, cid)
    requests = queries.requests(conn, cid)
    asking = {r["partnership"] for r in requests}  # pairs waiting for a person to approve them
    namings = conn.execute("SELECT n.* FROM programme_namings n JOIN programme_entries e ON e.id = n.entry_id WHERE e.programme_id = ? ORDER BY n.id", (cid,)).fetchall()

    def said(eid):
        """What an entry named, as (label, entry id or None): the entry's name when it was matched, else what was typed."""
        return [(name(n["target_entry_id"]), n["target_entry_id"]) if n["target_entry_id"] else (n["text"] or "(identifier only)", None)
                for n in namings if n["entry_id"] == eid]

    doing = {}  # who is already in an event, and with whom
    for p in parts:
        for c in p["couples"]:
            doing.setdefault(p["a"], (c["event_name"], name(p["b"])))
            doing.setdefault(p["b"], (c["event_name"], name(p["a"])))
    level = lambda eid: LEVEL_LABEL.get(by_id[eid]["level"], by_id[eid]["level"])

    rows = []
    for e in sorted(entry_rows, key=lambda e: (e["withdrawn"], name(e["id"]).casefold())):
        mine = []
        for n in (n for n in namings if n["entry_id"] == e["id"]):
            if n["target_entry_id"]:
                other = by_id.get(n["target_entry_id"])
                p = next((p for p in parts if {p["a"], p["b"]} == {e["id"], n["target_entry_id"]}), None)
                events = [c["event_name"] for c in p["couples"]] if p else []
                if events:
                    detail, flag = ", ".join(events), False
                elif other and other["withdrawn"]:
                    detail, flag = "withdrawn", True
                elif p and p["id"] in asking:
                    detail, flag = "needs approval", True
                elif p and p["mutual"]:
                    detail, flag = "have each other", False
                else:
                    detail, flag = ("also has " + ", ".join(label for label, _ in said(n["target_entry_id"]))) if said(n["target_entry_id"]) else "has nobody", True
                mine.append({"naming": n["id"], "label": name(n["target_entry_id"]), "other": n["target_entry_id"], "linked": True, "detail": detail,
                             "flag": flag, "identifier": n["identifier"], "events": events, "inbound": False,
                             "also": said(n["target_entry_id"]) if detail.startswith("also has") else []})
            else:
                mine.append({"naming": n["id"], "label": n["text"] or "(identifier only)", "other": None, "linked": False, "detail": "unmatched",
                             "flag": True, "identifier": n["identifier"], "events": [], "also": [], "inbound": False})
        for p in parts:  # someone who named this entry when this entry did not name them back
            if e["id"] in (p["a"], p["b"]) and p["named_by"] and e["id"] not in p["named_by"]:
                other = p["a"] if p["b"] == e["id"] else p["b"]
                events = [c["event_name"] for c in p["couples"]]
                theirs = [x for x in said(other) if x[1] != e["id"]]  # what they listed besides this entry
                has = f"has {name(e['id'])}" + (f", +{len(theirs)} others" if len(theirs) > 1 else ", +1 other" if theirs else "")
                mine.append({"naming": None, "label": name(other), "other": other, "linked": True, "detail": ", ".join(events) or ("needs approval" if p["id"] in asking else has),
                             "flag": not events, "identifier": "", "events": events, "also": theirs, "inbound": True})
        confirmed = any(m["events"] for m in mine)
        status = ("Withdrawn" if e["withdrawn"] else "Confirmed" if confirmed else "Pending" if mine else "Looking")
        approvals = [r for r in requests if e["id"] in (r["a"], r["b"])] if not e["withdrawn"] else []
        has_named = any(n["entry_id"] == e["id"] for n in namings)
        for m in mine:  # a partner who is waiting for approval carries the request, so the table can put the buttons next to their name
            m["approval"] = next((r for r in approvals if m["other"] in (r["a"], r["b"])), None)
            m["reasons"] = _reason_parts(m["approval"], e["id"], m["other"], name, doing, level) if m["approval"] else []
            m["reason"] = "; ".join(text for _, text in m["reasons"])
            # What kind of partner this is: confirmed (in an event together), approval (waiting for a person), unmatched (a typed name nobody
            # has matched), withdrawn, or info (one-way and nothing to approve: nothing to do).
            m["state"] = ("confirmed" if m["events"] else "withdrawn" if m["detail"] == "withdrawn" else "approval" if m["approval"]
                          else "unmatched" if not m["linked"] else "info")
        rows.append({"entry": e, "name": name(e["id"]), "level": LEVEL_LABEL.get(e["level"], e["level"]),
                     "role": ROLE_LABEL.get(users[e["user_id"]]["role"], "") if e["user_id"] in users else "",
                     "role_slug": users[e["user_id"]]["role"] if e["user_id"] in users else "", "status": status, "partners": mine, "own": [m for m in mine if not m["inbound"]], "inbound": [m for m in mine if m["inbound"]], "issues": _issues(mine),
                     "available": bool(e["available"]) and not e["withdrawn"], "confirmed": confirmed, "events": list(dict.fromkeys(ev for m in mine for ev in m["events"])),
                     "looking": not e["withdrawn"] and not confirmed and not has_named,
                     "approvals": approvals, "reason": "; ".join(dict.fromkeys(_reason(r, name) for r in approvals))})

    queue = []
    dismissed = queries.dismissed(conn, cid)
    for n in queries.unresolved_namings(conn, cid):
        cands = matching.candidates(n, by_id[n["entry_id"]], live, users, dismissed)
        queue.append({"naming": n, "namer": name(n["entry_id"]), "since": n["created_at"],
                      "candidates": [{"entry_id": c.entry_id, "name": name(c.entry_id), "level": LEVEL_LABEL.get(by_id[c.entry_id]["level"], ""),
                                      "evidence": c.evidence, "score": round(c.score * 100), "warnings": c.warnings} for c in cands]})

    audit = []
    for r in conn.execute(
            "SELECT a.ts, a.type, a.detail, u.full_name FROM actions a LEFT JOIN users u ON u.id = a.user_id "
            "WHERE a.type LIKE 'programme.%' ORDER BY a.id DESC LIMIT ?", (SHOWN_ACTIONS,)):
        audit.append({"ts": r["ts"], "who": r["full_name"] or "the system", "label": ACTION_TYPES.get(r["type"], (r["type"],))[0],
                      "text": describe(json.loads(r["detail"]) if r["detail"] else None)})
    entered = {e["user_id"] for e in live}
    return {"programme": comp, "rows": rows, "queue": queue, "audit": audit, "live": live,
            "names": {e["id"]: name(e["id"]) for e in entry_rows}, "levels": LEVELS,
            "not_entered": sorted(((u["id"], u["full_name"]) for u in users.values() if u["id"] not in entered and u["full_name"]), key=lambda x: x[1].casefold())}


@bp.get("/admin/medals")
def medals():
    return render_template("admin/medals.html", message=request.args.get("msg", ""), ok=request.args.get("ok", "1") == "1", sast=sast, signup_open=signup_open(get_db()), **build(get_db()))


LEVEL_ORDER = {slug: i for i, (slug, _) in enumerate(LEVELS)}
YES_NO = ("available", "looking", "confirmed", "approval", "partner", "listedby")  # the yes/no columns, each a filter too
_flag = lambda r, k: {"approval": bool(r["approvals"]), "partner": bool(r["own"]), "listedby": bool(r["inbound"])}.get(k) if k in ("approval", "partner", "listedby") else r[k]
def _yes_first(k):
    return lambda r: (not _flag(r, k), r["name"].casefold())


SORT_KEYS = {"name": lambda r: r["name"].casefold(), "level": lambda r: (LEVEL_ORDER.get(r["entry"]["level"], 99), r["name"].casefold()),
             "role": lambda r: (r["role"], r["name"].casefold()),
             **{k: _yes_first(k) for k in YES_NO}}


@bp.get("/admin/medals/entries")
def medals_entries():
    """The entries table on its own, to search, filter and sort (htmx swaps just the table; the URL keeps the choices)."""
    data = build(get_db())
    f = {k: request.args.get(k, "").strip() for k in ("q", "level", "role", "withdrawn", "match", *YES_NO)}
    key = request.args.get("sort") if request.args.get("sort") in SORT_KEYS else ""
    direction = "desc" if request.args.get("dir") == "desc" else "asc"
    rows = data["rows"] if f["withdrawn"] else [r for r in data["rows"] if not r["entry"]["withdrawn"]]
    if f["q"]:
        needle = f["q"].casefold()
        rows = [r for r in rows if needle in r["name"].casefold() or any(needle in p["label"].casefold() for p in r["partners"])]
    if f["level"]:
        rows = [r for r in rows if r["entry"]["level"] == f["level"]]
    wanted = [(k, f[k] == "1") for k in YES_NO if f[k]]
    if wanted:  # the yes/no columns: all of them must hold, or (match=any) at least one
        combine = any if f["match"] == "any" else all
        rows = [r for r in rows if combine(_flag(r, k) == want for k, want in wanted)]
    if f["role"]:
        rows = [r for r in rows if r["role_slug"] == f["role"]]
    issues = [i for i in request.args.getlist("issue") if i in ISSUES]
    if issues:  # any of the chosen issues
        rows = [r for r in rows if r["issues"] & set(issues)]
    if key:
        rows = sorted(rows, key=SORT_KEYS[key], reverse=direction == "desc")
    keep = {k: v for k, v in f.items() if v} | ({"issue": issues} if issues else {})
    links = {k: url_for("admin.medals_entries", **keep, sort=k, dir="desc" if key == k and direction == "asc" else "asc") for k in SORT_KEYS}
    back = request.full_path.rstrip("?")
    data.update(rows=rows, total=len(data["rows"]), f=f, issues=issues, issue_choices=ISSUES, yes_no=YES_NO, roles=ROLES, sort_links=links, sort_key=key, sort_dir=direction,
                back=back, drawer=True, message=request.args.get("msg", ""), ok=request.args.get("ok", "1") == "1")
    if request.headers.get("HX-Request"):
        return render_template("admin/_entries_results.html", oob=True, **data)
    return render_template("admin/medal_entries.html", oob=False, **data)


@bp.get("/admin/medals/entries/<int:entry_id>")
def medals_entry_page(entry_id):
    """Everything to do with one entry: its partners (replace, remove, confirm), adding a partner, level, availability, withdrawing."""
    data = build(get_db())
    r = next((r for r in data["rows"] if r["entry"]["id"] == entry_id), None)
    if r is None:
        abort(404)
    drawer = bool(request.headers.get("HX-Request"))  # htmx asks for just the editor, to show in the drawer
    return render_template("admin/_entry_editor.html" if drawer else "admin/medal_entry.html", r=r, drawer=drawer, back=request.full_path.rstrip("?"),
                           message=request.args.get("msg", ""), ok=request.args.get("ok", "1") == "1", **data)


@bp.post("/admin/medals/signup")
def medals_signup():
    """Open or close the entrants' own sign-up form (app/entry.py)."""
    opened = request.form.get("open") == "1"
    conn = get_db()
    conn.execute("INSERT INTO settings (key, value) VALUES ('medal_signup_open', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                 ("1" if opened else "0",))
    record_action(conn, "programme.signup_set", user_id=current_user.id, open=opened)
    conn.commit()
    return _back("Sign-ups are open." if opened else "Sign-ups are closed.")


@bp.post("/admin/medals/entry")
def medals_add_entry():
    return _do(lambda c: cmd.create_entry(c, current_user.id, queries.programme(c)["id"], _int("user_id"), request.form.get("level") or None))


@bp.post("/admin/medals/entry/<int:entry_id>")
def medals_entry(entry_id):
    what = request.form.get("do")

    def act(c):
        if what == "level":
            cmd.set_level(c, current_user.id, entry_id, request.form.get("level", ""))
        elif what == "available":
            cmd.set_available(c, current_user.id, entry_id, request.form.get("available") == "1")
        elif what == "withdraw":
            cmd.withdraw(c, current_user.id, entry_id)
        else:
            raise cmd.ProgrammeError("Unknown action.")
    return _do(act)


@bp.post("/admin/medals/partner")
def medals_partner():
    """Name a partner for an entry (an entry, or typed text with an identifier); with `naming_id`, replace that partner instead."""
    target = request.form.get("target", type=int)
    text, identifier = request.form.get("text", ""), request.form.get("identifier", "")

    def act(c):
        if request.form.get("naming_id", type=int):
            cmd.change_partner(c, current_user.id, request.form.get("naming_id", type=int), text, identifier, target)
        else:
            cmd.name_partner(c, current_user.id, _int("entry_id"), text, identifier, target)
    return _do(act)


@bp.post("/admin/medals/unname")
def medals_unname():
    return _do(lambda c: cmd.unname_partner(c, current_user.id, _int("naming_id")))


@bp.post("/admin/medals/link")
def medals_link():
    def act(c):
        if request.form.get("do") == "dismiss":
            cmd.dismiss_link(c, current_user.id, _int("naming_id"), _int("entry_id"))
        else:
            cmd.link_partner(c, current_user.id, _int("naming_id"), _int("entry_id"), "organiser", request.form.get("evidence", ""))
    return _do(act)


@bp.post("/admin/medals/event")
def medals_event():
    """Make an event, or with `event_id` change one."""
    def act(c):
        args = (request.form.get("name", ""), request.form.get("level") or None, request.form.get("starts_at", ""))
        if request.form.get("event_id", type=int):
            cmd.change_event(c, current_user.id, request.form.get("event_id", type=int), *args)
        else:
            cmd.create_event(c, current_user.id, queries.programme(c)["id"], *args)
    return _do(act)


@bp.post("/admin/medals/couple/<int:couple_id>")
def medals_couple(couple_id):
    what = request.form.get("do")

    def act(c):
        if what == "evaluated":
            cmd.set_evaluated(c, current_user.id, couple_id, request.form.get("who", ""))
        elif what == "move":
            cmd.move_to_event(c, current_user.id, couple_id, _int("event_id"))
        elif what == "remove":
            cmd.remove_from_event(c, current_user.id, couple_id)
        else:
            raise cmd.ProgrammeError("Unknown action.")
    return _do(act)


def build_events(conn):
    """The events with their couples (a medal-test event has one), in time order, and the requests waiting for a person's approval."""
    comp = queries.programme(conn)
    users = queries.users_by_id(conn)
    by_id = {e["id"]: e for e in queries.entries(conn, comp["id"])}
    name = lambda eid: users[by_id[eid]["user_id"]]["full_name"] if eid in by_id and by_id[eid]["user_id"] in users else "(deleted member)"
    level = lambda eid: LEVEL_LABEL.get(by_id[eid]["level"], "") if eid in by_id else ""
    parts = queries.partnerships(conn, comp["id"])
    role = lambda eid: users[by_id[eid]["user_id"]]["role"] if eid in by_id and by_id[eid]["user_id"] in users else ""
    events = []
    for ev in sorted(queries.events(conn, comp["id"]), key=lambda ev: (ev["starts_at"] is None, ev["starts_at"] or "", ev["position"], ev["id"])):
        couples = []
        for p in parts:
            for c in p["couples"]:
                if c["event_id"] == ev["id"]:
                    evaluated_label = "both" if c["evaluated"] == "both" else name(p["a"] if c["evaluated"] == "a" else p["b"]) + " only"
                    warnings = rules.check_pair(by_id[p["a"]]["level"], role(p["a"]), by_id[p["b"]]["level"], role(p["b"])).warnings
                    couples.append({"id": c["id"], "a": name(p["a"]), "b": name(p["b"]), "a_level": level(p["a"]), "b_level": level(p["b"]),
                                    "evaluated_label": evaluated_label, "evaluated": c["evaluated"], "made_by": c["made_by"], "warnings": warnings})
        events.append({"id": ev["id"], "name": ev["name"], "level_slug": ev["level"], "level": LEVEL_LABEL.get(ev["level"], ""),
                       "starts_at": ev["starts_at"], "auto": bool(ev["auto"]), "couples": couples})
    requests = [{"id": r["partnership"], "a": name(r["a"]), "b": name(r["b"]), "a_level": level(r["a"]), "b_level": level(r["b"]), "kind": r["kind"],
                 "why": r["why"], "evaluated": r["evaluated"], "asker": name(r["asker"]) if r["asker"] else None}
                for r in queries.requests(conn, comp["id"])]
    return {"programme": comp, "events": events, "requests": requests, "levels": LEVELS}


@bp.get("/admin/medals/events")
def medals_events():
    return render_template("admin/medal_events.html", back=request.full_path.rstrip("?"), drawer=True, message=request.args.get("msg", ""),
                           ok=request.args.get("ok", "1") == "1", **build_events(get_db()))


@bp.get("/admin/medals/events/<int:event_id>")
def medals_event_page(event_id):
    """One event: who is evaluated, its name, level and time. htmx asks for just the editor, to show in the drawer."""
    data = build_events(get_db())
    ev = next((e for e in data["events"] if e["id"] == event_id), None)
    if ev is None:
        abort(404)
    drawer = bool(request.headers.get("HX-Request"))
    return render_template("admin/_event_editor.html" if drawer else "admin/medal_event.html", ev=ev, drawer=drawer,
                           back=request.full_path.rstrip("?"), message=request.args.get("msg", ""), ok=request.args.get("ok", "1") == "1", **data)


@bp.post("/admin/medals/approve")
def medals_approve():
    """A person approves a request: the pair is entered in an event of its own, with who is evaluated as chosen."""
    return _do(lambda c: cmd.enter_couple(c, current_user.id, _int("partnership_id"), request.form.get("who") or None))


@bp.post("/admin/medals/decline")
def medals_decline():
    return _do(lambda c: cmd.decline_request(c, current_user.id, _int("partnership_id")))


@bp.get("/admin/medals/export.csv")
def medals_export():
    """The current state as a spreadsheet file for the organisers: ?what=entries or events."""
    conn = get_db()
    data = build(conn)
    what = request.args.get("what", "entries")
    out = io.StringIO()
    writer = csv.writer(out)

    def w_row(cells):  # a name that starts with = + - or @ would be a formula to a spreadsheet: make it plain text
        writer.writerow([("'" + c if isinstance(c, str) and c[:1] in ("=", "+", "-", "@") else c) for c in cells])
    if what == "events":
        w_row(["Event", "Level", "Time", "Dancer 1", "Dancer 2", "Evaluated"])
        for e in build_events(conn)["events"]:
            for c in e["couples"] or [None]:
                w_row([e["name"], e["level"], e["starts_at"] or ""] + ([c["a"], c["b"], c["evaluated_label"]] if c else []))
    else:
        w_row(["Name", "Level", "Role", "Status", "Available", "Partners"])
        for r in data["rows"]:
            w_row([r["name"], r["level"], r["role"], r["status"], "yes" if r["entry"]["available"] else "", "; ".join(
                f"{p['label']} ({p['detail']})" for p in r["partners"])])
    return Response("﻿" + out.getvalue(), mimetype="text/csv", headers={"Content-Disposition": f"attachment; filename=medals-{what}.csv"})
