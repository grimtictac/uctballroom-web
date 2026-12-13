"""Likes: a member marks photos they like while browsing any album. Private to the member."""
import logging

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
from flask_login import current_user, login_required

from .audit import record_action
from .db import get_db

bp = Blueprint("likes", __name__)
log = logging.getLogger(__name__)

MAX_BATCH = 200  # photo ids in one request


def liked_ids():
    """The current member's liked photo ids (empty for a visitor), looked up once per request."""
    if "liked" not in g:
        g.liked = set() if not current_user.is_authenticated else {
            r[0] for r in get_db().execute("SELECT photo_id FROM likes WHERE user_id = ?", (current_user.id,))}
    return g.liked


def like_count():
    return len(liked_ids())


# Routes that do not exist while likes are off (LIKES_ENABLED off): the likes themselves and the Highlights feed built from them.
HIDDEN_WITHOUT_LIKES = ("likes.change", "likes.change_one", "likes.strip", "likes.mine", "gallery.highlights",
                        "gallery.highlights_photos")


@bp.before_app_request
def likes_are_off():
    if request.endpoint in HIDDEN_WITHOUT_LIKES and not current_app.config["LIKES_ENABLED"]:
        abort(404)


@bp.app_context_processor
def helpers():
    enabled = bool(current_app.config["LIKES_ENABLED"])
    # show_likes: this page shows the like buttons, hearts, selection mode and the likes sheet (a logged-in member, with likes on)
    return {"liked_ids": liked_ids, "like_count": like_count, "likes_enabled": enabled,
            "show_likes": enabled and current_user.is_authenticated}


def _ids(value):
    if not isinstance(value, list) or len(value) > MAX_BATCH or not all(
            isinstance(i, int) and not isinstance(i, bool) for i in value):
        abort(400)
    return list(dict.fromkeys(value))


def apply(add, remove):
    """Like `add` (photos that exist) and un-like `remove`, for the logged-in member only."""
    conn = get_db()
    if add:
        marks = ",".join("?" * len(add))
        add = [r[0] for r in conn.execute(f"SELECT id FROM photos WHERE id IN ({marks})", add)]
    touched = [*add, *remove]
    # What was really liked before, so that only real changes are recorded (liking a liked photo changes nothing).
    liked = {r[0] for r in conn.execute(
        f"SELECT photo_id FROM likes WHERE user_id = ? AND photo_id IN ({','.join('?' * len(touched)) or 'NULL'})",
        [current_user.id, *touched])}
    albums = {r["id"]: r["slug"] for r in conn.execute(
        f"SELECT p.id, a.slug FROM photos p JOIN albums a ON a.id = p.album_id "
        f"WHERE p.id IN ({','.join('?' * len(touched)) or 'NULL'})", touched)}
    if add:
        conn.executemany("INSERT OR IGNORE INTO likes (user_id, photo_id) VALUES (?, ?)",
                         [(current_user.id, pid) for pid in add])
    if remove:
        conn.execute(f"DELETE FROM likes WHERE user_id = ? AND photo_id IN ({','.join('?' * len(remove))})",
                     [current_user.id, *remove])
    for pid in add:
        if pid not in liked:
            record_action(conn, "photo.liked", target=("photo", pid), album=albums.get(pid))
    for pid in remove:
        if pid in liked:
            record_action(conn, "photo.unliked", target=("photo", pid), album=albums.get(pid))
    conn.commit()
    g.pop("liked", None)
    if add or remove:
        log.info("User %s liked %s, un-liked %s", current_user.id, add or "none", remove or "none")
    return add, remove


@bp.post("/likes")
def change():
    """JSON from the page scripts: {"add": [photo ids], "remove": [photo ids]}."""
    if not current_user.is_authenticated:
        return jsonify(error="login"), 401
    data = request.get_json(silent=True) or {}
    add, remove = apply(_ids(data.get("add", [])), _ids(data.get("remove", [])))
    return jsonify(ok=True, added=add, removed=remove, count=like_count())


def _local(path, default):
    """Only ever redirect to a path on this site."""
    return path if path and path.startswith("/") and not path.startswith("//") else default


@bp.post("/likes/<int:photo_id>")
@login_required
def change_one(photo_id):
    """A plain form (no JavaScript needed): liked=1 adds the photo, anything else removes it."""
    if request.form.get("liked") == "1":
        if not get_db().execute("SELECT 1 FROM photos WHERE id = ?", (photo_id,)).fetchone():
            abort(404)
        apply([photo_id], [])
    else:
        apply([], [photo_id])
    return redirect(_local(request.form.get("next"), url_for("likes.mine")))


@bp.get("/likes/strip")
@login_required
def strip():
    """htmx fragment for the likes sheet: the member's likes, newest first, across all albums."""
    rows = get_db().execute(
        "SELECT p.*, a.slug AS album_slug, a.title AS album_title FROM likes b "
        "JOIN photos p ON p.id = b.photo_id JOIN albums a ON a.id = p.album_id WHERE b.user_id = ? "
        "ORDER BY b.created_at DESC, p.id DESC", (current_user.id,)).fetchall()
    return render_template("members/_strip.html", photos=rows)


@bp.get("/likes")
@login_required
def mine():
    rows = get_db().execute(
        "SELECT p.*, a.slug AS album_slug, a.title AS album_title FROM likes b "
        "JOIN photos p ON p.id = b.photo_id JOIN albums a ON a.id = p.album_id WHERE b.user_id = ? "
        "ORDER BY a.title COLLATE NOCASE, p.taken_at, p.id", (current_user.id,)).fetchall()
    albums = {}
    for r in rows:
        albums.setdefault((r["album_slug"], r["album_title"]), []).append(r)
    return render_template("members/likes.html", albums=albums, total=len(rows))
