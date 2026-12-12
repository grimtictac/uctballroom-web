"""Anonymous counts (#102): how often each photo is opened in the viewer, and whether an album's visitors get to the bottom.

Two things are kept: daily totals, and a click log (the `clicks` table) of each beacon with its time, the day's one-way visitor code and
phone/desktop, deleted after 180 days. Either way: no account, no cookie, no address, and nothing that links one day to another. The page sends a tiny
beacon at the moment something happens, not when the visitor leaves (static/js/stats.js): the album opened, a photo opened in the
viewer, the end-of-album notice scrolled into view. Switched off unless STATS_ENABLED=1. Members and admins are not counted (the
admin's own browsing would drown the real numbers), and the route sits outside the CSRF check because visitors have no session to
check it against: it only adds to totals, so a forged request is no worse than someone sending the same request by hand.
"""
import hashlib
import hmac
import json
from datetime import date, datetime, time, timedelta, timezone

from flask import Blueprint, current_app, request
from flask_login import current_user

from .db import get_db
from .security import RateLimit

bp = Blueprint("stats", __name__)

MAX_BODY = 8_000
MAX_OPENED = 100  # photos named in one beacon
CLICK_DAYS = 180  # how long the click log (the `clicks` table) is kept
DEVICES = ("phone", "desktop")
ip_beacons = RateLimit("stats", limit=600, window=600)  # per address, in memory only: a brake on abuse, never stored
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
    """One thing that happened on an album page, sent as form data `data` (JSON): the album's slug (`page`) and any of `visit` (the
    album was opened), `end` (the end-of-album notice came on screen) and `opened` (ids of photos opened in the viewer), and `device`
    ("phone" or "desktop", from the screen width). Besides adding to the daily totals, each is written to the click log with its time."""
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
    visit, end = data.get("visit") is True, data.get("end") is True
    device = data.get("device") if data.get("device") in DEVICES else None
    opened = data.get("opened") if isinstance(data.get("opened"), list) else []
    ids = {i for i in opened[:MAX_OPENED] if _whole(i, 1, 2**40)}
    if ids:
        marks = ",".join("?" * len(ids))
        ids = {r[0] for r in conn.execute(f"SELECT id FROM photos WHERE album_id = ? AND id IN ({marks})", [album["id"], *ids])}
    day = conn.execute(f"SELECT {TODAY}").fetchone()[0]
    key = visitor_key(day, request.remote_addr, request.headers.get("User-Agent", ""))
    with conn:
        conn.execute("DELETE FROM seen WHERE day < ?", (day,))  # yesterday's hashes are not kept
        conn.execute("DELETE FROM clicks WHERE ts < strftime('%Y-%m-%d %H:%M:%S', 'now', ?)", (f"-{CLICK_DAYS} days",))

        def log_click(kind, photo_id=None):
            conn.execute("INSERT INTO clicks (album_id, photo_id, kind, visitor, device) VALUES (?, ?, ?, ?, ?)",
                         (album["id"], photo_id, kind, key, device))

        def first_today(kind, ref):
            """True the first time this visitor is seen today for this album or photo."""
            return conn.execute("INSERT OR IGNORE INTO seen (day, kind, key, ref) VALUES (?, ?, ?, ?)", (day, kind, key, ref)).rowcount == 1

        if first_today("site", 0):
            conn.execute("INSERT INTO daily_visitors (day, visitors) VALUES (?, 1) ON CONFLICT (day) DO UPDATE SET visitors = visitors + 1", (day,))
        if first_today("album", album["id"]):
            conn.execute("INSERT INTO album_visitors (day, album_id, visitors) VALUES (?, ?, 1) "
                         "ON CONFLICT (day, album_id) DO UPDATE SET visitors = visitors + 1", (day, album["id"]))
        for happened, tenth in ((visit, 0), (end, 10)):  # album_depth keeps two kinds of row: 0 = a visit, 10 = reached the bottom
            if happened:
                conn.execute(f"INSERT INTO album_depth (day, album_id, tenth, visits) VALUES ({TODAY}, ?, ?, 1) "
                             "ON CONFLICT (day, album_id, tenth) DO UPDATE SET visits = visits + 1", (album["id"], tenth))
                log_click("visit" if tenth == 0 else "end")
        for pid in ids:
            new = int(first_today("photo", pid))
            conn.execute("INSERT INTO photo_opens (day, photo_id, opens, openers) VALUES (?, ?, 1, ?) "
                         "ON CONFLICT (day, photo_id) DO UPDATE SET opens = opens + 1, openers = openers + excluded.openers", (day, pid, new))
            log_click("open", pid)
    return "", 204


# ---- what the admin screens show ----------------------------------------------------------------------------------------------------

SAST = timezone(timedelta(hours=2))
PRESETS = (("today", "Today"), ("yesterday", "Yesterday"), ("7", "Last 7 days"), ("30", "Last 30 days"), ("90", "Last 90 days"),
           ("all", "Everything"))
OLD_DAYS = {"7": "7", "30": "30", "90": "90", "0": "all"}  # the ?days= of the first Counts screen, still understood


def today():
    return datetime.now(SAST).date()


def period(args, default="30"):
    """The dates (and, if asked, times) a screen covers, from its query string: `from` and `to` (YYYY-MM-DD, or YYYY-MM-DDTHH:MM to the
    minute; either may be left out), or `range` (one of PRESETS; the old `days` is understood too). Returns a dict:
      start, end   the dates, both included, as text (for the daily totals)
      timed        True if a time of day was given: the screens then read the click log, which has minutes
      start_ts, end_ts  the same span as UTC text for the click log (end excluded)
      preset, label, from_value, to_value, from_time, to_time  for the picker."""
    def parse(text):
        """(date, time or None), or None."""
        try:
            if text and "T" in text:
                moment = datetime.fromisoformat(text)
                return moment.date(), moment.time().replace(second=0, microsecond=0)
            return date.fromisoformat(text), None
        except (TypeError, ValueError):
            return None

    def with_time(day_text, time_text):
        """A date box and an optional time box (HH:MM) as one text; a time with no date means today."""
        okay = isinstance(time_text, str) and len(time_text) == 5 and time_text[2] == ":"
        if okay and not day_text:
            day_text = today().isoformat()
        return f"{day_text}T{time_text}" if okay and day_text and "T" not in day_text else day_text

    first, last = parse(with_time(args.get("from"), args.get("ftime"))), parse(with_time(args.get("to"), args.get("ttime")))
    if first or last:
        first = first or (date(2000, 1, 1), None)
        last = last or (today(), None)
        (d0, t0), (d1, t1) = first, last
        timed = t0 is not None or t1 is not None
        a = datetime.combine(d0, t0 or time(0, 0))
        b = datetime.combine(d1, t1 or time(23, 59))
        if a > b:
            (d0, t0), (d1, t1), a, b = (d1, t1), (d0, t0), b, a
        utc = timedelta(hours=2)
        fmt = "%Y-%m-%d %H:%M:%S"
        shown = f"{a:%Y-%m-%d %H:%M}" if timed else f"{d0}"
        shown_end = f"{b:%Y-%m-%d %H:%M}" if timed else f"{d1}"
        same_day = timed and d0 == d1
        label = f"{d0} {a:%H:%M} to {b:%H:%M}" if same_day else shown if (not timed and d0 == d1) else f"{shown} to {shown_end}"
        return {"start": d0.isoformat(), "end": d1.isoformat(), "preset": None, "label": label, "timed": timed,
                "start_ts": (a - utc).strftime(fmt), "end_ts": (b + timedelta(minutes=1) - utc).strftime(fmt),
                "from_value": d0.isoformat(), "to_value": d1.isoformat(),
                "from_time": f"{a:%H:%M}" if t0 is not None else "", "to_time": f"{b:%H:%M}" if t1 is not None else ""}
    preset = args.get("range") or OLD_DAYS.get(args.get("days", ""), default)
    preset = preset if preset in dict(PRESETS) else default
    now = today()
    if preset == "all":
        d0, d1 = date(2000, 1, 1), date(2100, 1, 1)
    elif preset == "today":
        d0 = d1 = now
    elif preset == "yesterday":
        d0 = d1 = now - timedelta(days=1)
    else:
        d0, d1 = now - timedelta(days=int(preset) - 1), now
    utc = timedelta(hours=2)
    fmt = "%Y-%m-%d %H:%M:%S"
    return {"start": d0.isoformat(), "end": d1.isoformat(), "preset": preset, "label": dict(PRESETS)[preset], "timed": False,
            "start_ts": (datetime.combine(d0, time(0, 0)) - utc).strftime(fmt),
            "end_ts": (datetime.combine(d1, time(0, 0)) + timedelta(days=1) - utc).strftime(fmt), "from_value": "", "to_value": "",
            "from_time": "", "to_time": ""}


def period_query(p):
    """The query-string values that give the same period again (for links and hidden form fields)."""
    if p["preset"]:
        return {"range": p["preset"]}
    return {k: v for k, v in (("from", p["from_value"]), ("ftime", p["from_time"]), ("to", p["to_value"]), ("ttime", p["to_time"])) if v}


def album_depths(conn, start, end):
    """Per album: visits, and how many reached the bottom. album_depth rows for tenths 1-9 are from when depth was recorded; they are
    ignored."""
    rows = conn.execute(
        """SELECT a.id AS album_id, a.slug, a.title,
                  COALESCE(SUM(CASE WHEN d.tenth = 0 THEN d.visits END), 0) AS visits,
                  COALESCE(SUM(CASE WHEN d.tenth = 10 THEN d.visits END), 0) AS ended
           FROM album_depth d JOIN albums a ON a.id = d.album_id WHERE d.day BETWEEN ? AND ? AND d.tenth IN (0, 10)
           GROUP BY a.id ORDER BY visits DESC, a.title""", (start, end)).fetchall()
    visitors = {r["album_id"]: r["n"] for r in conn.execute(
        "SELECT album_id, SUM(visitors) AS n FROM album_visitors WHERE day BETWEEN ? AND ? GROUP BY album_id", (start, end))}
    return [dict(r, ended_pct=100.0 * r["ended"] / r["visits"] if r["visits"] else 0.0, visitors=visitors.get(r["album_id"], 0)) for r in rows]


def top_photos(conn, start, end, limit=24):
    """The most opened photos (with what a thumbnail and a link need)."""
    return conn.execute(
        """SELECT p.*, a.slug AS album_slug, a.title AS album_title, SUM(o.opens) AS opens, SUM(o.openers) AS openers
           FROM photo_opens o JOIN photos p ON p.id = o.photo_id JOIN albums a ON a.id = p.album_id
           WHERE o.day BETWEEN ? AND ? GROUP BY p.id ORDER BY opens DESC, p.id LIMIT ?""", (start, end, limit)).fetchall()


def visitors_per_day(conn, start, end):
    """(day, visitors) newest first, for the period (at most the last 60 days are listed)."""
    return conn.execute("SELECT day, visitors FROM daily_visitors WHERE day BETWEEN ? AND ? ORDER BY day DESC LIMIT 60", (start, end)).fetchall()
