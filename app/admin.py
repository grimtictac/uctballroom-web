"""Admin: reorder albums, choose and frame covers, delete photos, approve members.

Admins are members with `users.admin` set ('admin', or the one 'super'; see migration 007). There is
no separate login. The only auth check is `g.admin`, and everything here answers 404 to anyone who
is not an admin. CSRF is checked app-wide (app/security.py).
"""
import json
import logging
from datetime import date, timedelta
from functools import wraps

from flask import (
    Blueprint,
    abort,
    current_app,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    url_for,
)
from flask_login import current_user

from . import accounts, journeys_stats, people
from . import activity as act
from . import stats as counts
from .audit import ACTIONS, GROUPS, describe, record_event, sast, when
from .db import get_db
from .gallery import queries
from .gallery.routes import best_width, photo_url
from .members import LEVELS, ROLES, proof_response, this_year
from .storage import get_storage

bp = Blueprint("admin", __name__)
log = logging.getLogger(__name__)

MAX_DELETE = 500


bp.add_app_template_filter(sast)


@bp.before_app_request
def load_admin():
    g.admin = current_user.is_authenticated and current_user["admin"] in ("admin", "super")
    g.super = g.admin and current_user["admin"] == "super"


@bp.before_app_request
def guard():
    # App-level (registered before the CSRF check), so everyone else gets a 404, not a 400.
    if request.blueprint == "admin" and not g.admin:
        abort(404)  # don't reveal that these routes exist


def super_only(view):
    """The super admin's pages. Plain admins get the same 404 as everyone else."""
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not g.super:
            abort(404)
        return view(*args, **kwargs)
    return wrapped


def alog(action, message, *args, target=None, **detail):
    """Log an admin action with who did it, and record it as an audit event (`action` is a code from app/audit.py)."""
    log.info("Admin %s " + message, current_user.id, *args)
    record_event(get_db(), action, target=target, **detail)
    get_db().commit()


# ---- Admins (the super admin appoints them; 'super' itself is only ever set from the server) ------
@bp.get("/admin/admins")
@super_only
def admins():
    conn = get_db()
    admins = conn.execute("SELECT id, full_name, email, admin FROM users WHERE admin IS NOT NULL "
                          "ORDER BY admin = 'super' DESC, full_name COLLATE NOCASE").fetchall()
    others = conn.execute("SELECT full_name, email FROM users WHERE admin IS NULL "
                          "ORDER BY full_name COLLATE NOCASE").fetchall()
    return render_template("admin/admins.html", admins=admins, others=others, error=request.args.get("error"))


@bp.post("/admin/admins")
@super_only
def appoint():
    email = accounts.normalise_email(request.form.get("email")) or ""
    conn = get_db()
    user = conn.execute("SELECT id, admin FROM users WHERE email = ?", (email,)).fetchone()
    if not user:
        return redirect(url_for("admin.admins", error="No member has that email address."))
    if user["admin"] is None:  # the WHERE keeps 'super' (and existing admins) untouched
        conn.execute("UPDATE users SET admin = 'admin', updated_at = datetime('now') "
                     "WHERE id = ? AND admin IS NULL", (user["id"],))
        conn.commit()
        alog("admin.appointed", "made user %s an admin", user["id"], target=("member", user["id"]))
    return redirect(url_for("admin.admins"))


@bp.post("/admin/admins/<int:user_id>/remove")
@super_only
def remove_admin(user_id):
    conn = get_db()
    if conn.execute("UPDATE users SET admin = NULL, updated_at = datetime('now') "
                    "WHERE id = ? AND admin = 'admin'", (user_id,)).rowcount:
        conn.commit()
        alog("admin.removed", "removed user %s as an admin", user_id, target=("member", user_id))
    return redirect(url_for("admin.admins"))


# ---- Members (the tablet at the front of class) -------------------------------------------------
@bp.get("/admin/members")
def members():
    year = request.args.get("year", type=int) or this_year()
    rows = get_db().execute(
        "SELECT u.id, u.full_name, m.kind, m.approved_at, p.uploaded_at AS proof_at FROM memberships m "
        "JOIN users u ON u.id = m.user_id LEFT JOIN proofs p ON p.membership_id = m.id "
        "WHERE m.year = ? ORDER BY u.full_name COLLATE NOCASE", (year,)).fetchall()
    waiting = sorted((r for r in rows if not r["approved_at"] and r["proof_at"]), key=lambda r: r["proof_at"])
    return render_template(
        "admin/members.html", year=year,
        waiting=waiting,  # oldest proof first: the queue is first come, first served
        no_proof=[r for r in rows if not r["approved_at"] and not r["proof_at"]],
        approved=[r for r in rows if r["approved_at"]])


def _member(user_id, year):
    conn = get_db()
    user = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone() or abort(404)
    membership = conn.execute(
        "SELECT m.*, p.content_type AS proof_type, p.filename AS proof_name, p.uploaded_at AS proof_uploaded_at "
        "FROM memberships m LEFT JOIN proofs p ON p.membership_id = m.id WHERE m.user_id = ? AND m.year = ?",
        (user_id, year)).fetchone()
    return user, membership


@bp.get("/admin/members/<int:user_id>")
def member(user_id):
    year = request.args.get("year", type=int) or this_year()
    user, membership = _member(user_id, year)
    return render_template("admin/member.html", user=user, membership=membership, year=year,
                           levels=dict(LEVELS), roles=dict(ROLES), error=request.args.get("error"))


@bp.get("/admin/members/<int:user_id>/proof")
def member_proof(user_id):
    year = request.args.get("year", type=int) or this_year()
    _, membership = _member(user_id, year)
    if not membership:
        abort(404)
    alog("admin.proof_viewed", "viewed the %s proof of user %s", year, user_id, target=("member", user_id), year=year)
    return proof_response(membership["id"])


@bp.post("/admin/members/<int:user_id>/approve")
def approve(user_id):
    year = request.form.get("year", type=int) or this_year()
    _, membership = _member(user_id, year)
    if not membership:
        abort(404)
    conn = get_db()
    if request.form.get("approve") == "1":
        conn.execute("UPDATE memberships SET approved_at = datetime('now'), approved_by = ? "
                     "WHERE id = ? AND approved_at IS NULL", (str(current_user.id), membership["id"]))
    else:
        conn.execute("UPDATE memberships SET approved_at = NULL, approved_by = NULL WHERE id = ?",
                     (membership["id"],))
    conn.commit()
    if request.form.get("approve") == "1":
        alog("admin.membership_approved", "approved the %s membership of user %s", year, user_id,
             target=("member", user_id), year=year)
    else:
        alog("admin.membership_unapproved", "undid approval of the %s membership of user %s", year, user_id,
             target=("member", user_id), year=year)
    if request.form.get("approve") == "1":  # on to the next person in the queue, or back to the list
        nxt = conn.execute(
            "SELECT m.user_id FROM memberships m JOIN proofs p ON p.membership_id = m.id "
            "WHERE m.year = ? AND m.approved_at IS NULL AND m.user_id != ? "
            "ORDER BY p.uploaded_at, m.id LIMIT 1", (year, user_id)).fetchone()
        if nxt:
            return redirect(url_for("admin.member", user_id=nxt["user_id"], year=year))
        return redirect(url_for("admin.members", year=year))
    return redirect(url_for("admin.member", user_id=user_id, year=year))


@bp.post("/admin/members/<int:user_id>/competitive")
def set_competitive(user_id):
    _member(user_id, this_year())
    conn = get_db()
    conn.execute("UPDATE users SET competitive = ?, updated_at = datetime('now') WHERE id = ?",
                 (1 if request.form.get("competitive") == "1" else 0, user_id))
    conn.commit()
    if request.form.get("competitive") == "1":
        alog("admin.competitive_marked", "marked user %s as competitive", user_id, target=("member", user_id))
    else:
        alog("admin.competitive_unmarked", "unmarked user %s as competitive", user_id, target=("member", user_id))
    return redirect(url_for("admin.member", user_id=user_id))


@bp.post("/admin/members/<int:user_id>/email")
def set_email(user_id):
    """Correct a mistyped email. The new address is unconfirmed until its owner logs in with it."""
    _member(user_id, this_year())
    email = accounts.normalise_email(request.form.get("email"))
    conn = get_db()
    if not email:
        return redirect(url_for("admin.member", user_id=user_id, error="That isn't a valid email address."))
    if conn.execute("SELECT 1 FROM users WHERE email = ? AND id != ?", (email, user_id)).fetchone():
        return redirect(url_for("admin.member", user_id=user_id, error="Another account already uses that email."))
    conn.execute("UPDATE users SET email = ?, email_verified_at = NULL, updated_at = datetime('now') "
                 "WHERE id = ? AND email != ?", (email, user_id, email))
    conn.commit()
    alog("admin.email_changed", "changed the email of user %s to %s", user_id, email, target=("member", user_id))
    return redirect(url_for("admin.member", user_id=user_id))


@bp.post("/admin/members/<int:user_id>/logout-all")
def logout_everywhere(user_id):
    """For a disputed account: every device has to log in again by email."""
    _member(user_id, this_year())
    alog("admin.member_logged_out", "logged user %s out on every device", user_id, target=("member", user_id))
    accounts.log_out_everywhere(user_id)
    return redirect(url_for("admin.member", user_id=user_id))


def payload():
    return request.get_json(silent=True) or request.form


@bp.post("/admin/albums/order")
def order_albums():
    slugs = (request.get_json(silent=True) or {}).get("slugs")
    if not isinstance(slugs, list) or not all(isinstance(s, str) for s in slugs):
        abort(400)
    conn = get_db()
    for position, slug in enumerate(slugs, 1):
        conn.execute("UPDATE albums SET sort_order = ? WHERE slug = ?", (position, slug))
    conn.commit()
    alog("admin.albums_reordered", "reordered albums: %s", ", ".join(slugs), slugs=slugs)
    return jsonify(ok=True)


def featured_data(conn, album):
    """What the admin's framing dialog needs (None for everyone else)."""
    if not g.get("admin"):
        return None
    slides, fallback = queries.album_slides(conn, album)
    return {"slug": album["slug"], "fit": album["cover_fit"], "fallback": fallback,
            "slides": [{"id": s["id"], "src": photo_url(s, best_width(s, 800)), "w": s["width"], "h": s["height"],
                        "x": s["x"], "y": s["y"]} for s in slides]}


@bp.get("/admin/albums")
def albums():
    """Every album, in the order the public page uses; drag the rows to reorder. Each links to its edit page."""
    return render_template("admin/albums.html", albums=queries.list_albums(get_db(), exclude=""))


def _journey_filters():
    """The shared filters of the Journeys screens: how many days back, whether admins' own browsing counts, zoom and device."""
    days = request.args.get("days", type=int)
    return {"days": days if days in (7, 30, 90, 180) else 30, "include_admin": request.args.get("admins") == "1",
            "zoom": request.args.get("zoom") if request.args.get("zoom") in ("large", "medium", "small") else "",
            "device": request.args.get("device") if request.args.get("device") in ("phone", "desktop") else ""}


@bp.get("/admin/counts")
def counts_screen():
    """The anonymous counts (app/stats.py): visits and bottom-reached per album, and the most opened photos."""
    p = counts.period(request.args, "30")
    conn = get_db()
    return render_template("admin/counts.html", p=p, presets=counts.PRESETS, albums=counts.album_depths(conn, p["start"], p["end"]),
                           photos=counts.top_photos(conn, p["start"], p["end"]), per_day=counts.visitors_per_day(conn, p["start"], p["end"]),
                           enabled=current_app.config["STATS_ENABLED"])


@bp.get("/admin/activity")
def activity():
    """Charts of clicks per album and per photo, the most clicked photos, and a timeline of who clicked what and when (app/activity.py)."""
    args = request.args
    tab = args.get("tab") if args.get("tab") in ("albums", "photos", "top", "timeline") else "albums"
    p = counts.period(args, "7")
    conn = get_db()
    ctx = {"tab": tab, "p": p, "pq": counts.period_query(p), "presets": counts.PRESETS, "enabled": current_app.config["STATS_ENABLED"]}
    if tab != "timeline" and p["timed"]:
        ctx["log_starts"] = act.first_click(conn)  # minute-level charts come from the click log, which only goes back so far
    if tab == "albums":
        ctx["albums"] = act.album_totals(conn, p)
    elif tab == "photos":
        choices = act.albums_with_clicks(conn, p)
        chosen = next((c for c in choices if c["slug"] == args.get("album")), choices[0] if choices else None)
        whole = args.get("whole") == "1"
        ctx.update(choices=choices, chosen=chosen, whole=whole, photos=act.album_photos(conn, chosen["id"], p, whole) if chosen else [])
    elif tab == "top":
        ctx["photos"] = act.top_photos(conn, p)
    else:
        day = act.parse_day(args.get("day"))
        album = next((a for a in act.day_albums(conn, day) if str(a["id"]) == args.get("album")), None)
        device = args.get("device") if args.get("device") in ("phone", "desktop") else None
        visitor = args.get("visitor", type=int)
        tl = act.timeline(conn, day, act.parse_time(args.get("tstart")), act.parse_time(args.get("tend")), album["id"] if album else None,
                          device, visitor, args.get("zoom", type=int))
        def window_link(first, last):
            """The same timeline, moved to another window."""
            return url_for("admin.activity", tab="timeline", day=day, tstart=act.hhmm(first), tend=act.hhmm(last), zoom=tl["zoom"],
                           album=album["id"] if album else None, device=device, visitor=visitor)

        length = (tl["end"] - tl["start"]) if tl["start"] is not None else 0
        earlier = window_link(tl["earlier"], tl["start"]) if tl["earlier"] is not None else None
        later = window_link(tl["later"], tl["later"] + length) if tl["later"] is not None else None
        ctx.update(day=day, albums_that_day=act.day_albums(conn, day), album_id=album["id"] if album else None, device=device, visitor=visitor,
                   tl=tl, hhmm=act.hhmm, zoom_range=(act.ZOOM_MIN, act.ZOOM_MAX, act.ZOOM_STEP), earlier_url=earlier, later_url=later,
                   yesterday=(date.fromisoformat(day) - timedelta(days=1)).isoformat(), today=counts.today().isoformat())
    return render_template("admin/activity.html", **ctx)


@bp.get("/admin/journeys")
def journeys():
    """Which albums members open, and how far and how long they look through them (events from journey.js, app/journeys.py)."""
    f = _journey_filters()
    return render_template("admin/journeys.html", f=f, data=journeys_stats.overview(get_db(), f["days"], f["include_admin"]),
                           enabled=current_app.config.get("JOURNEYS_ENABLED"))


@bp.get("/admin/journeys/albums/<slug>")
def journeys_album(slug):
    """One album: how far down members got and how long each photo was on screen, in blocks of ten photos."""
    f = _journey_filters()
    conn = get_db()
    album = queries.get_album(conn, slug) or abort(404)
    return render_template("admin/journeys_album.html", f=f, album=album,
                           data=journeys_stats.attention(conn, album, f["days"], f["zoom"], f["device"], f["include_admin"]))


@bp.get("/admin/journeys/members/<int:user_id>")
def journeys_member(user_id):
    """What one member looked at and when."""
    f = _journey_filters()
    conn = get_db()
    user = conn.execute("SELECT id, full_name, email FROM users WHERE id = ?", (user_id,)).fetchone() or abort(404)
    return render_template("admin/journeys_member.html", f=f, user=user, items=journeys_stats.trail(conn, user_id, f["days"]))


AUDIT_PAGE = 100


@bp.get("/admin/audit")
def audit():
    """What members and admins did, newest first: filter by member (as the actor, or what an admin did to them), by
    action and by date (South African time). Events are kept for 90 days (app/audit.py)."""
    member = (request.args.get("member") or "").strip()
    action = request.args.get("action") or ""
    since, until = request.args.get("from") or "", request.args.get("to") or ""
    before = request.args.get("before", type=int)
    where, args = [], []
    if member:
        like = "%" + member.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        ids = "SELECT id FROM users WHERE id = ? OR full_name LIKE ? ESCAPE '\\' OR email LIKE ? ESCAPE '\\'"
        where.append(f"(e.user_id IN ({ids}) OR (e.target_type = 'member' AND e.target_id IN ({ids})))")
        args += [int(member) if member.isdigit() else -1, like, like] * 2
    if action.startswith("group:") and action[6:] in GROUPS:
        codes = GROUPS[action[6:]][1]
        where.append(f"e.action IN ({','.join('?' * len(codes))})")
        args += codes
    elif action in ACTIONS:
        where.append("e.action = ?")
        args.append(action)
    for value, clause in ((since, "e.ts >= datetime(?, '-2 hours')"), (until, "e.ts < datetime(?, '+1 day', '-2 hours')")):
        try:
            date.fromisoformat(value)  # a real date in South African time (stored as UTC); anything else is ignored
        except ValueError:
            continue
        where.append(clause)
        args.append(value)
    if before:
        where.append("e.id < ?")
        args.append(before)
    rows = get_db().execute(
        "SELECT e.*, u.full_name, u.email, t.full_name AS target_name FROM events e "
        "LEFT JOIN users u ON u.id = e.user_id "
        "LEFT JOIN users t ON e.target_type = 'member' AND t.id = e.target_id "
        + ("WHERE " + " AND ".join(where) if where else "") + " ORDER BY e.id DESC LIMIT ?", [*args, AUDIT_PAGE + 1]).fetchall()
    more = len(rows) > AUDIT_PAGE
    rows = rows[:AUDIT_PAGE]
    events = []
    for r in rows:
        detail = json.loads(r["detail"]) if r["detail"] else None
        album = r["target_type"] == "album"  # an album target shows its name, so the detail need not repeat it
        events.append({**dict(r), "when": when(r["ts"]), "label": ACTIONS.get(r["action"], (r["action"],))[0],
                       "album_name": ((detail or {}).get("album") or (detail or {}).get("page")) if album else None,
                       "text": describe(detail, skip=(("album", "page") if album else ())
                                        + (("dwell", "viewer", "visit") if r["action"] == "visit.page" else ()))})
    filters = {k: v for k, v in (("member", member), ("action", action), ("from", since), ("to", until)) if v}
    return render_template("admin/audit.html", events=events, filters=filters, groups=GROUPS, actions=ACTIONS,
                           older=rows[-1]["id"] if more else None)


@bp.get("/admin/highlights")
def highlights():
    """The members' highlights, across every album, with the admin's tools: how many likes and who liked each photo, and
    keeping photos out of (or allowing them back into) the highlights. The album edit page stays as it is."""
    conn = get_db()
    return render_template("admin/highlights.html", photos=queries.admin_highlight_photos(conn), likers=_likers(conn))


@bp.get("/admin/albums/<slug>")
def album_edit(slug):
    """One album, all its photos on one page, with the tools: featured photos, groups and dancer names, delete."""
    conn = get_db()
    album = queries.get_album(conn, slug) or abort(404)
    _ids, group_of, groups = queries.album_layout(conn, album["id"])
    photos = conn.execute(
        f"SELECT p.* FROM photos p WHERE p.album_id = ? ORDER BY {queries.PHOTO_ORDER}", (album["id"],)).fetchall()
    return render_template("admin/album.html", album=album, photos=photos, gmap=group_of, ginfo=groups,
                           likers=_likers(conn, album["id"]),
                           featured=queries.featured_ids(conn, album["id"]),
                           featured_data=featured_data(conn, album), people_names=people.all_people(conn))


def _likers(conn, album_id=None):
    """{photo id: [{name, email}, ...]} for liked photos: one album's, or all of them. Admin pages only: likes are
    anonymous to members."""
    out = {}
    where, args = ("WHERE p.album_id = ?", (album_id,)) if album_id is not None else ("", ())
    for r in conn.execute(
            "SELECT l.photo_id, u.full_name, u.email FROM likes l JOIN photos p ON p.id = l.photo_id "
            f"JOIN users u ON u.id = l.user_id {where} ORDER BY u.full_name COLLATE NOCASE", args):
        out.setdefault(r["photo_id"], []).append({"name": r["full_name"], "email": r["email"]})
    return out


def _album(slug):
    return get_db().execute("SELECT id FROM albums WHERE slug = ?", (slug,)).fetchone() or abort(404)


def _ints(value):
    if not isinstance(value, list) or not all(isinstance(i, int) and not isinstance(i, bool) for i in value):
        abort(400)
    return value


@bp.post("/admin/photos/no-feature")
def set_no_feature():
    """Keep photos out of the highlights and the featured photos (the person in them would rather not be featured), or
    allow them again. Marking also takes them out of the featured set at once. The photos stay in their albums."""
    data = request.get_json(silent=True) or {}
    ids, on = data.get("ids"), data.get("on")
    if (not isinstance(ids, list) or not ids or len(ids) > MAX_DELETE or not isinstance(on, bool)
            or not all(isinstance(i, int) and not isinstance(i, bool) for i in ids)):
        abort(400)
    ids = list(dict.fromkeys(ids))
    conn = get_db()
    marks = ",".join("?" * len(ids))
    if {r[0] for r in conn.execute(f"SELECT id FROM photos WHERE id IN ({marks})", ids)} != set(ids):
        abort(400)
    conn.execute(f"UPDATE photos SET no_feature = ? WHERE id IN ({marks})", [int(on), *ids])
    if on:
        conn.execute(f"DELETE FROM album_featured WHERE photo_id IN ({marks})", ids)
    conn.commit()
    if on:
        alog("admin.photos_opted_out", "photos kept out of highlights: %s", ids, ids=ids)
    else:
        alog("admin.photos_allowed", "photos allowed in highlights: %s", ids, ids=ids)
    return jsonify(ok=True, count=len(ids))


@bp.post("/admin/albums/<slug>/featured")
def edit_featured(slug):
    """Add photos to, or remove them from, an album's featured photos (the card cycles through them)."""
    album = _album(slug)
    data = request.get_json(silent=True) or {}
    add, remove = _ints(data.get("add", [])), _ints(data.get("remove", []))
    conn = get_db()
    if add:
        marks = ",".join("?" * len(add))
        found = {r[0] for r in conn.execute(
            f"SELECT id FROM photos WHERE album_id = ? AND id IN ({marks})", [album["id"], *add])}
        if found != set(add):
            abort(400)
        blocked = [r[0] for r in conn.execute(f"SELECT id FROM photos WHERE no_feature = 1 AND id IN ({marks})", add)]
        if blocked:  # nothing has been changed yet
            return jsonify(error=f"Kept out of highlights, so it can't be featured: photo{'s' if len(blocked) > 1 else ''} "
                                 + ", ".join(map(str, blocked)) + "."), 400
    if remove:
        conn.execute(f"DELETE FROM album_featured WHERE album_id = ? AND photo_id IN ({','.join('?' * len(remove))})",
                     [album["id"], *remove])
    have = {r[0] for r in conn.execute("SELECT photo_id FROM album_featured WHERE album_id = ?", (album["id"],))}
    new = [pid for pid in dict.fromkeys(add) if pid not in have]  # keeps the order given, drops repeats
    if len(have) + len(new) > queries.MAX_FEATURED:
        conn.rollback()
        return jsonify(error=f"An album can have at most {queries.MAX_FEATURED} featured photos."), 400
    position = conn.execute("SELECT COALESCE(MAX(position), 0) FROM album_featured WHERE album_id = ?",
                            (album["id"],)).fetchone()[0]
    for pid in new:
        position += 1
        conn.execute("INSERT INTO album_featured (album_id, photo_id, position) VALUES (?, ?, ?)",
                     (album["id"], pid, position))
    conn.commit()
    alog("admin.featured_changed", "changed featured photos of %s: added %s, removed %s", slug, new or "none", remove or "none",
         target=("album", album["id"]), album=slug, added=new, removed=remove)
    ids = [r[0] for r in conn.execute(
        "SELECT photo_id FROM album_featured WHERE album_id = ? ORDER BY position", (album["id"],))]
    return jsonify(ok=True, featured=ids)


def _percent(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        abort(400)
    if not 0 <= number <= 100:
        abort(400)
    return number


@bp.post("/admin/albums/<slug>/crop")
def set_crop(slug):
    """Save how each featured photo is framed in the card, and whether the card shows photos whole."""
    album = _album(slug)
    data = payload()
    fit = data.get("fit")
    if fit not in ("crop", "full"):
        abort(400)
    conn = get_db()
    items = data.get("items")
    if items is not None:
        if not isinstance(items, list):
            abort(400)
        for item in items:
            if not isinstance(item, dict) or not isinstance(item.get("photo_id"), int):
                abort(400)
            conn.execute("UPDATE album_featured SET x = ?, y = ? WHERE album_id = ? AND photo_id = ?",
                         (_percent(item.get("x")), _percent(item.get("y")), album["id"], item["photo_id"]))
    else:  # no featured photos chosen: the single fallback cover is framed on the album itself
        conn.execute("UPDATE albums SET cover_x = ?, cover_y = ? WHERE id = ?",
                     (_percent(data.get("x")), _percent(data.get("y")), album["id"]))
    conn.execute("UPDATE albums SET cover_fit = ? WHERE id = ?", (fit, album["id"]))
    conn.commit()
    alog("admin.featured_reframed", "reframed the featured photos of %s (%s)", slug, fit, target=("album", album["id"]), album=slug, fit=fit)
    return jsonify(ok=True)


@bp.get("/admin/panel")
def panel():
    conn = get_db()
    settings = queries.get_settings(conn)
    albums = queries.shuffled(queries.list_albums(conn), settings)
    return render_template("admin/panel.html", settings=settings, double_tap_range=queries.DOUBLE_TAP_RANGE,
                           preview=next((a for a in albums if len(a["slides"]) > 1), None))


@bp.post("/admin/settings")
def save_settings():
    data = request.get_json(silent=True) or {}
    mode = data.get("mode")
    try:
        seconds = float(data.get("seconds"))
    except (TypeError, ValueError):
        abort(400)
    if mode not in queries.FEATURED_MODES or not 1.5 <= seconds <= 30:
        abort(400)
    values = [("featured_mode", mode), ("featured_seconds", f"{seconds:g}")]
    if "shuffle" in data:  # optional, so older callers leave it as it is
        if not isinstance(data["shuffle"], bool):
            abort(400)
        values.append(("featured_shuffle", "1" if data["shuffle"] else "0"))
    if "strip_click" in data:  # optional, like shuffle
        if data["strip_click"] not in queries.STRIP_CLICKS:
            abort(400)
        values.append(("strip_click", data["strip_click"]))
    if "double_tap_ms" in data:  # optional, like shuffle
        ms = data["double_tap_ms"]
        low, high = queries.DOUBLE_TAP_RANGE
        if not isinstance(ms, int) or isinstance(ms, bool) or not low <= ms <= high:
            abort(400)
        values.append(("double_tap_ms", str(ms)))
    conn = get_db()
    for key, value in values:
        conn.execute("INSERT INTO settings (key, value) VALUES (?, ?) "
                     "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))
    conn.commit()
    alog("admin.settings_changed", "changed settings: %s", ", ".join(f"{k}={v}" for k, v in values), changes=dict(values))
    return jsonify(ok=True)


@bp.post("/admin/albums/<slug>/groups")
def add_group(slug):
    """Start a new group at a photo (the marker sits just before it)."""
    album = _album(slug)
    start = (request.get_json(silent=True) or {}).get("start")
    conn = get_db()
    if not isinstance(start, int) or isinstance(start, bool) or not conn.execute(
            "SELECT 1 FROM photos WHERE id = ? AND album_id = ?", (start, album["id"])).fetchone():
        abort(400)
    conn.execute("INSERT OR IGNORE INTO photo_groups (album_id, start_photo_id) VALUES (?, ?)", (album["id"], start))
    conn.commit()
    row = conn.execute("SELECT id FROM photo_groups WHERE album_id = ? AND start_photo_id = ?",
                       (album["id"], start)).fetchone()
    alog("admin.group_started", "started group %s in %s at photo %s", row["id"], slug, start, target=("album", album["id"]),
         album=slug, photo=start, group_id=row["id"])
    return jsonify(ok=True, group=row["id"])


def _group(group_id):
    return get_db().execute("SELECT id FROM photo_groups WHERE id = ?", (group_id,)).fetchone() or abort(404)


@bp.post("/admin/groups/<int:group_id>/people")
def set_people(group_id):
    """Name the dancers on a group (replaces the list). Names are shared 'person' tags."""
    _group(group_id)
    names = (request.get_json(silent=True) or {}).get("names")
    if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
        abort(400)
    names = [n for n in (people.clean_name(n) for n in names) if n]
    if len(names) > people.MAX_PEOPLE or any(len(n) > people.MAX_NAME for n in names):
        abort(400)
    conn = get_db()
    people.set_group_people(conn, group_id, names)
    conn.commit()
    alog("admin.group_named", "named the dancers of group %s: %s", group_id, " & ".join(names) or "none", group_id=group_id, names=names)
    return jsonify(ok=True)


@bp.post("/admin/groups/<int:group_id>/delete")
def delete_group(group_id):
    """Remove a group marker. The photos stay; the people stay available as tags."""
    _group(group_id)
    conn = get_db()
    conn.execute("DELETE FROM photo_groups WHERE id = ?", (group_id,))
    conn.commit()
    alog("admin.group_removed", "removed group %s", group_id, group_id=group_id)
    return jsonify(ok=True)


def _rehome_group_starts(conn, rows):
    """Deleting a group's first photo must not delete the group: move its marker to the next photo that
    stays. If nothing is left in the group (or the next photo already starts a group), drop the group."""
    doomed = {r["id"] for r in rows}
    for album_id in {r["album_id"] for r in rows}:
        starts = conn.execute(
            "SELECT id, start_photo_id FROM photo_groups WHERE album_id = ?", (album_id,)).fetchall()
        affected = [grp for grp in starts if grp["start_photo_id"] in doomed]
        if not affected:
            continue
        order = [r[0] for r in conn.execute(
            f"SELECT p.id FROM photos p WHERE p.album_id = ? ORDER BY {queries.PHOTO_ORDER}", (album_id,))]
        taken = {grp["start_photo_id"] for grp in starts}
        for grp in affected:
            later = order[order.index(grp["start_photo_id"]) + 1:]
            nxt = next((pid for pid in later if pid not in doomed), None)
            if nxt is not None and nxt not in taken:
                conn.execute("UPDATE photo_groups SET start_photo_id = ? WHERE id = ?", (nxt, grp["id"]))
                taken.add(nxt)
            else:
                conn.execute("DELETE FROM photo_groups WHERE id = ?", (grp["id"],))


@bp.post("/admin/photos/delete")
def delete_photos():
    ids = (request.get_json(silent=True) or {}).get("ids")
    if not isinstance(ids, list) or not ids or len(ids) > MAX_DELETE or not all(isinstance(i, int) for i in ids):
        abort(400)
    conn = get_db()
    marks = ",".join("?" * len(ids))
    rows = conn.execute(
        f"SELECT id, album_id, base_key, variants, original_ext, source_sha256 FROM photos WHERE id IN ({marks})",
        ids).fetchall()
    _rehome_group_starts(conn, rows)
    keys = []
    for r in rows:
        if r["source_sha256"]:  # remember it, so re-running an import doesn't bring the photo back
            conn.execute("INSERT OR IGNORE INTO removed_photos (album_id, source_sha256) VALUES (?, ?)",
                         (r["album_id"], r["source_sha256"]))
        keys += [f"{r['base_key']}/{w}.webp" for w in r["variants"].split(",")]
        keys.append(f"{r['base_key']}/original.{r['original_ext']}")
    conn.execute(f"DELETE FROM photos WHERE id IN ({marks})", [r["id"] for r in rows])
    conn.commit()  # the database is the source of truth: do this first so the site never shows broken images
    leftover = False
    try:
        get_storage().delete_keys(keys)
    except Exception:
        log.exception("Deleted %s photo rows but could not delete their files", len(rows))
        leftover = True
    alog("admin.photos_deleted", "deleted %s photos: %s", len(rows), [r["id"] for r in rows], ids=[r["id"] for r in rows])
    return jsonify(deleted=len(rows), files_left_behind=leftover)
