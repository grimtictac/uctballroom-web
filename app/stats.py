"""Anonymous counts (#102): how often each photo is opened in the viewer, and how far down an album visitors get.

Only daily totals are kept: no account, no cookie, no address, and nothing that links one day to another. The page sends one
tiny beacon when the visitor leaves (static/js/stats.js). Switched off unless STATS_ENABLED=1. Members and admins are not counted (the
admin's own browsing would drown the real numbers), and the route sits outside the CSRF check because visitors have no session to
check it against: it only adds to totals, so a forged request is no worse than someone sending the same request by hand.
"""
import hashlib
import hmac
import json

from flask import Blueprint, current_app, request
from flask_login import current_user

from .db import get_db
from .security import RateLimit

bp = Blueprint("stats", __name__)

MAX_BODY = 8_000
MAX_OPENED = 100  # photos named in one beacon
ip_beacons = RateLimit("stats", limit=120, window=600)  # per address, in memory only: a brake on abuse, never stored
TODAY = "date('now', '+2 hours')"  # South African time


def visitor_key(day, address, browser):
    """Who a visitor is for one day: a one-way hash of address + browser, keyed with a secret that changes every day (made from the
    site's secret key and the date, so there is nothing more to store). The same person on another day gets a different key, and the
    address cannot be recovered from it."""
    secret = hmac.new(current_app.config["SECRET_KEY"].encode(), f"stats|{day}".encode(), hashlib.sha256).digest()
    return hmac.new(secret, f"{address}|{browser}".encode(), hashlib.sha256).hexdigest()[:32]


def _whole(value, low, high):
    return value if isinstance(value, int) and not isinstance(value, bool) and low <= value <= high else None


@bp.post("/stats")
def count():
    """One visit's summary, sent by navigator.sendBeacon as form data `data` (JSON): the album's slug, the furthest photo reached
    (1 = the first) and the ids of the photos that were opened in the viewer."""
    if not current_app.config["STATS_ENABLED"] or current_user.is_authenticated:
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
    slug = data.get("page") if isinstance(data, dict) else None
    conn = get_db()
    album = conn.execute("SELECT a.id, (SELECT COUNT(*) FROM photos p WHERE p.album_id = a.id) AS n FROM albums a WHERE a.slug = ?",
                         (slug,)).fetchone() if isinstance(slug, str) else None
    if not album or not album["n"]:
        return "", 400
    reached = _whole(data.get("reached"), 1, album["n"])
    opened = data.get("opened") if isinstance(data.get("opened"), list) else []
    ids = {i for i in opened[:MAX_OPENED] if _whole(i, 1, 2**40)}
    if ids:
        marks = ",".join("?" * len(ids))
        ids = {r[0] for r in conn.execute(f"SELECT id FROM photos WHERE album_id = ? AND id IN ({marks})", [album["id"], *ids])}
    day = conn.execute(f"SELECT {TODAY}").fetchone()[0]
    key = visitor_key(day, request.remote_addr, request.headers.get("User-Agent", ""))
    with conn:
        conn.execute("DELETE FROM seen WHERE day < ?", (day,))  # yesterday's hashes are not kept

        def first_today(kind, ref):
            """True the first time this visitor is seen today for this album or photo."""
            return conn.execute("INSERT OR IGNORE INTO seen (day, kind, key, ref) VALUES (?, ?, ?, ?)", (day, kind, key, ref)).rowcount == 1

        if first_today("site", 0):
            conn.execute("INSERT INTO daily_visitors (day, visitors) VALUES (?, 1) ON CONFLICT (day) DO UPDATE SET visitors = visitors + 1", (day,))
        if first_today("album", album["id"]):
            conn.execute("INSERT INTO album_visitors (day, album_id, visitors) VALUES (?, ?, 1) "
                         "ON CONFLICT (day, album_id) DO UPDATE SET visitors = visitors + 1", (day, album["id"]))
        if reached:
            conn.execute(f"INSERT INTO album_depth (day, album_id, tenth, visits) VALUES ({TODAY}, ?, ?, 1) "
                         "ON CONFLICT (day, album_id, tenth) DO UPDATE SET visits = visits + 1",
                         (album["id"], reached * 10 // album["n"]))
        for pid in ids:
            new = int(first_today("photo", pid))
            conn.execute("INSERT INTO photo_opens (day, photo_id, opens, openers) VALUES (?, ?, 1, ?) "
                         "ON CONFLICT (day, photo_id) DO UPDATE SET opens = opens + 1, openers = openers + excluded.openers", (day, pid, new))
    return "", 204


# ---- what the admin screen shows ----------------------------------------------------------------------------------------------------

def _since(days):
    """SQL for the first day counted: `days` = 0 means everything."""
    return f"date('now', '+2 hours', '-{int(days)} days')" if days else "'0000-00-00'"


def album_depths(conn, days):
    """Per album: visits counted, the typical depth reached (as a percentage, from the tenths) and how many got to the end."""
    rows = conn.execute(
        f"""SELECT a.id AS album_id, a.slug, a.title, SUM(d.visits) AS visits, SUM(d.visits * d.tenth) * 10.0 / SUM(d.visits) AS depth,
                   COALESCE(SUM(CASE WHEN d.tenth = 10 THEN d.visits END), 0) AS ended
            FROM album_depth d JOIN albums a ON a.id = d.album_id WHERE d.day >= {_since(days)}
            GROUP BY a.id ORDER BY visits DESC, a.title""").fetchall()
    visitors = {r["album_id"]: r["n"] for r in conn.execute(
        f"SELECT album_id, SUM(visitors) AS n FROM album_visitors WHERE day >= {_since(days)} GROUP BY album_id")}
    return [dict(r, ended_pct=100.0 * r["ended"] / r["visits"], visitors=visitors.get(r["album_id"], 0)) for r in rows]


def top_photos(conn, days, limit=24):
    """The most opened photos (with what a thumbnail and a link need)."""
    return conn.execute(
        f"""SELECT p.*, a.slug AS album_slug, a.title AS album_title, SUM(o.opens) AS opens, SUM(o.openers) AS openers
            FROM photo_opens o JOIN photos p ON p.id = o.photo_id JOIN albums a ON a.id = p.album_id
            WHERE o.day >= {_since(days)} GROUP BY p.id ORDER BY opens DESC, p.id LIMIT ?""", (limit,)).fetchall()


def visitors_per_day(conn, days):
    """(day, visitors) newest first, for the period (at most the last 60 days are listed)."""
    return conn.execute(f"SELECT day, visitors FROM daily_visitors WHERE day >= {_since(days)} ORDER BY day DESC LIMIT 60").fetchall()
