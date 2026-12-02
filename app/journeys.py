"""What members look at: which albums they open, and how far and how long they look through them (#89).

Two kinds of record, both stored as events (app/audit.py) tied to the member and kept for 180 days:
  - `view.*`: the server noting that a member opened a page (the albums list, an album, a photo, Highlights);
  - `visit.page`: one summary per visit from the page itself (static/js/journey.js), sent when the member leaves: how far
    down they got, how long each photo was on screen, how long they stayed, the zoom level and the screen width.

Switched off unless JOURNEYS_ENABLED=1, so nothing is recorded until the privacy notice is in place. Admin pages are never
recorded; an admin browsing the member pages is recorded but marked `admin`, so analysis can leave them out.
"""
import json
import logging
import re
from urllib.parse import urlparse

from flask import Blueprint, current_app, g, request
from flask_login import current_user

from .audit import record_event
from .db import get_db
from .security import RateLimit

bp = Blueprint("journeys", __name__)
log = logging.getLogger(__name__)

MAX_BODY = 40_000  # bytes of the beacon's JSON: a visit to the biggest album is a few KB
MAX_PHOTOS = 600  # entries kept in a visit's dwell and viewer lists
MAX_PHOTO_MS = 10 * 60 * 1000  # one photo on screen for over ten minutes is a forgotten tab
MAX_VISIT_SECONDS = 4 * 3600
ip_beacons = RateLimit("journey", limit=240, window=600)  # beacons per address: a brake on abuse


def enabled():
    return bool(current_app.config.get("JOURNEYS_ENABLED")) and current_user.is_authenticated


def came_from():
    """Where the member was before: 'albums list', 'front page', 'album', 'highlights', 'photo', 'likes', 'other site' (a link
    from elsewhere) or 'direct' (no referrer)."""
    ref = request.referrer
    if not ref:
        return "direct"
    parsed = urlparse(ref)
    if parsed.netloc != request.host:
        return "other site"
    path = parsed.path
    if path == "/":
        return "front page"
    if path == "/albums/":
        return "albums list"
    if path.startswith("/albums/"):
        return "album"
    if path.startswith("/highlights"):
        return "highlights"
    if path.startswith("/photo/"):
        return "photo"
    if path.startswith("/likes"):
        return "likes"
    return "site"


def record_view(action, target=None, **detail):
    """Note that the logged-in member opened a page. Does nothing unless journeys are switched on."""
    if not enabled():
        return
    if g.get("admin"):
        detail["admin"] = True
    conn = get_db()
    record_event(conn, action, target=target, **detail)
    conn.commit()


def _int(value, low, high):
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        return None
    return value


def _pairs(value, known):
    """A list of [photo id, milliseconds]: only photos that exist (`known`), each once, sane times."""
    out, seen = [], set()
    for item in value if isinstance(value, list) else []:
        if (isinstance(item, list) and len(item) == 2 and item[0] in known and item[0] not in seen
                and _int(item[1], 1, MAX_PHOTO_MS)):
            out.append([item[0], item[1]])
            seen.add(item[0])
        if len(out) >= MAX_PHOTOS:
            break
    return out


@bp.post("/journey")
def journey():
    """The page's summary of one visit, sent by navigator.sendBeacon as form data: `data` (JSON) and `csrf`."""
    from .gallery.routes import (
        ZOOM_LEVELS,  # (imported here: the gallery routes import this module)
    )
    if not enabled():
        return "", 204
    if not ip_beacons.allow(request.remote_addr):
        return "", 429
    raw = request.form.get("data", "")
    if len(raw) > MAX_BODY:
        return "", 413
    try:
        data = json.loads(raw)
    except ValueError:
        return "", 400
    if not isinstance(data, dict):
        return "", 400
    conn = get_db()
    page = data.get("page")
    album = None
    if page != "@highlights":
        album = conn.execute("SELECT id FROM albums WHERE slug = ?", (page,)).fetchone() if isinstance(page, str) else None
        if not album:
            return "", 400
    visit = data.get("visit")
    zoom = data.get("zoom")
    detail = {
        "page": page,
        "visit": visit if isinstance(visit, str) and re.fullmatch(r"[a-z0-9]{6,20}", visit) else None,
        "total": _int(data.get("total"), 0, 100_000),
        "reached": _int(data.get("reached"), 0, 100_000),
        "seconds": _int(data.get("seconds"), 0, MAX_VISIT_SECONDS),
        "zoom": zoom if zoom in ZOOM_LEVELS else None,
        "width": _int(data.get("width"), 200, 8000),
        "pauses": _int(data.get("pauses"), 0, 1000),
    }
    ids = set()
    for key in ("dwell", "viewer"):
        for item in data.get(key) if isinstance(data.get(key), list) else []:
            if isinstance(item, list) and item and isinstance(item[0], int) and not isinstance(item[0], bool):
                ids.add(item[0])
    known = set()
    if ids:
        ids = list(ids)[: MAX_PHOTOS * 2]
        marks = ",".join("?" * len(ids))
        sql = f"SELECT id FROM photos WHERE id IN ({marks})" + (" AND album_id = ?" if album else "")
        known = {r[0] for r in conn.execute(sql, [*ids, album["id"]] if album else ids)}
    if album:  # on an album the server knows the true size and where in the album the furthest photo is
        from .gallery import queries
        order = queries.album_layout(conn, album["id"])[0]
        detail["total"] = len(order)
        furthest = data.get("furthest")
        if isinstance(furthest, int) and not isinstance(furthest, bool) and furthest in order:
            detail["reached"] = order.index(furthest) + 1
    detail["dwell"] = _pairs(data.get("dwell"), known)
    detail["viewer"] = _pairs(data.get("viewer"), known)
    if g.get("admin"):
        detail["admin"] = True
    if not detail["dwell"] and not detail["viewer"] and not (detail["seconds"] or 0) >= 2:
        return "", 204  # nothing worth keeping
    record_event(conn, "visit.page", target=("album", album["id"]) if album else None,
                 **{k: v for k, v in detail.items() if v is not None and v != []})
    conn.commit()
    return "", 204
