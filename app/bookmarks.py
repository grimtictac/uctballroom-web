"""Bookmarks: a member marks photos they like while browsing any album. Private to the member."""
import logging

from flask import Blueprint, abort, g, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from .db import get_db

bp = Blueprint("bookmarks", __name__)
log = logging.getLogger(__name__)

MAX_BATCH = 200  # photo ids in one request


def bookmarked_ids():
    """The current member's bookmarked photo ids (empty for a visitor), looked up once per request."""
    if "bookmarked" not in g:
        g.bookmarked = set() if not current_user.is_authenticated else {
            r[0] for r in get_db().execute("SELECT photo_id FROM bookmarks WHERE user_id = ?", (current_user.id,))}
    return g.bookmarked


def bookmark_count():
    return len(bookmarked_ids())


@bp.app_context_processor
def helpers():
    return {"bookmarked_ids": bookmarked_ids, "bookmark_count": bookmark_count}


def _ids(value):
    if not isinstance(value, list) or len(value) > MAX_BATCH or not all(
            isinstance(i, int) and not isinstance(i, bool) for i in value):
        abort(400)
    return list(dict.fromkeys(value))


def apply(add, remove):
    """Bookmark `add` (photos that exist) and un-bookmark `remove`, for the logged-in member only."""
    conn = get_db()
    if add:
        marks = ",".join("?" * len(add))
        add = [r[0] for r in conn.execute(f"SELECT id FROM photos WHERE id IN ({marks})", add)]
        conn.executemany("INSERT OR IGNORE INTO bookmarks (user_id, photo_id) VALUES (?, ?)",
                         [(current_user.id, pid) for pid in add])
    if remove:
        conn.execute(f"DELETE FROM bookmarks WHERE user_id = ? AND photo_id IN ({','.join('?' * len(remove))})",
                     [current_user.id, *remove])
    conn.commit()
    g.pop("bookmarked", None)
    if add or remove:
        log.info("User %s bookmarked %s, un-bookmarked %s", current_user.id, add or "none", remove or "none")
    return add, remove


@bp.post("/bookmarks")
def change():
    """JSON from the page scripts: {"add": [photo ids], "remove": [photo ids]}."""
    if not current_user.is_authenticated:
        return jsonify(error="login"), 401
    data = request.get_json(silent=True) or {}
    add, remove = apply(_ids(data.get("add", [])), _ids(data.get("remove", [])))
    return jsonify(ok=True, added=add, removed=remove, count=bookmark_count())


def _local(path, default):
    """Only ever redirect to a path on this site."""
    return path if path and path.startswith("/") and not path.startswith("//") else default


@bp.post("/bookmarks/<int:photo_id>")
@login_required
def change_one(photo_id):
    """A plain form (no JavaScript needed): bookmarked=1 adds the photo, anything else removes it."""
    if request.form.get("bookmarked") == "1":
        if not get_db().execute("SELECT 1 FROM photos WHERE id = ?", (photo_id,)).fetchone():
            abort(404)
        apply([photo_id], [])
    else:
        apply([], [photo_id])
    return redirect(_local(request.form.get("next"), url_for("bookmarks.mine")))


@bp.get("/bookmarks/strip")
@login_required
def strip():
    """htmx fragment for the bookmarks sheet: the member's bookmarks, newest first, across all albums."""
    rows = get_db().execute(
        "SELECT p.*, a.slug AS album_slug, a.title AS album_title FROM bookmarks b "
        "JOIN photos p ON p.id = b.photo_id JOIN albums a ON a.id = p.album_id WHERE b.user_id = ? "
        "ORDER BY b.created_at DESC, p.id DESC", (current_user.id,)).fetchall()
    return render_template("members/_strip.html", photos=rows)


@bp.get("/bookmarks")
@login_required
def mine():
    rows = get_db().execute(
        "SELECT p.*, a.slug AS album_slug, a.title AS album_title FROM bookmarks b "
        "JOIN photos p ON p.id = b.photo_id JOIN albums a ON a.id = p.album_id WHERE b.user_id = ? "
        "ORDER BY a.title COLLATE NOCASE, p.taken_at, p.id", (current_user.id,)).fetchall()
    albums = {}
    for r in rows:
        albums.setdefault((r["album_slug"], r["album_title"]), []).append(r)
    return render_template("members/bookmarks.html", albums=albums, total=len(rows))
