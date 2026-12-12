"""What the Activity screen shows (admin): charts of clicks per album and per photo, the most clicked photos, and a timeline of clicks.

The charts come from the daily totals (stats.py: photo_opens, album_depth), so they cover any dates. The timeline comes from the click
log (the `clicks` table), one SAST day at a time, with one lane per visitor code. A click is a photo held open in the viewer for a moment."""
from collections import Counter
from datetime import date, datetime, timedelta

from . import stats
from .gallery.queries import PHOTO_ORDER
from .stats import today

TOP = 25  # bars in the photo chart unless the whole album is asked for
LANE_STEP = 36  # px a lane row takes (a thumbnail is 32 px)
OPEN_W, MARK_W = 34, 14  # px an open (a thumbnail) and a visit/end mark take on the time line
ZOOM_MIN, ZOOM_MAX, ZOOM_STEP, DEFAULT_ZOOM = 50, 1000, 50, 150  # px per minute: 10 minutes at 150 is about a screen wide
WINDOW = 10  # minutes the timeline shows unless asked for another span
MAX_WINDOW = 360


def photo_label(photo):
    """The file name people know a photo by (the viewer JPEG's name), or its number when it has none yet."""
    return photo["viewer_name"] or f"photo {photo['id']}"


def album_totals(conn, p):
    """Per album with any activity: times it was opened (visits) and photos opened in it, for the period."""
    if p["timed"]:
        rows = conn.execute(
            """SELECT a.id, a.slug, a.title, COALESCE(SUM(c.kind = 'visit'), 0) AS visits, COALESCE(SUM(c.kind = 'open'), 0) AS opens
               FROM clicks c JOIN albums a ON a.id = c.album_id WHERE c.ts >= ? AND c.ts < ? GROUP BY a.id""", (p["start_ts"], p["end_ts"])).fetchall()
    else:
        rows = conn.execute(
            """SELECT a.id, a.slug, a.title,
                      COALESCE((SELECT SUM(d.visits) FROM album_depth d WHERE d.album_id = a.id AND d.tenth = 0 AND d.day BETWEEN ?1 AND ?2), 0) AS visits,
                      COALESCE((SELECT SUM(o.opens) FROM photo_opens o JOIN photos p ON p.id = o.photo_id
                                WHERE p.album_id = a.id AND o.day BETWEEN ?1 AND ?2), 0) AS opens
               FROM albums a""", (p["start"], p["end"])).fetchall()
    rows = [dict(r) for r in rows if r["visits"] or r["opens"]]
    return sorted(rows, key=lambda r: (-(r["opens"] + r["visits"]), r["title"]))


def albums_with_clicks(conn, p):
    """(id, slug, title, opens) of albums that had photos opened, most opened first: the choices for the photo chart."""
    if p["timed"]:
        return conn.execute(
            """SELECT a.id, a.slug, a.title, COUNT(*) AS opens FROM clicks c JOIN albums a ON a.id = c.album_id
               WHERE c.kind = 'open' AND c.ts >= ? AND c.ts < ? GROUP BY a.id ORDER BY opens DESC, a.title""", (p["start_ts"], p["end_ts"])).fetchall()
    return conn.execute(
        """SELECT a.id, a.slug, a.title, SUM(o.opens) AS opens FROM photo_opens o JOIN photos p ON p.id = o.photo_id
           JOIN albums a ON a.id = p.album_id WHERE o.day BETWEEN ? AND ? GROUP BY a.id ORDER BY opens DESC, a.title""", (p["start"], p["end"])).fetchall()


def album_photos(conn, album_id, p, whole=False):
    """The photos of one album with their opens for the period, each with its number in the album. Only the TOP most opened (and any
    that were opened at all) unless `whole`, which gives every photo in album order."""
    if p["timed"]:
        opens = "(SELECT COUNT(*) FROM clicks c WHERE c.photo_id = p.id AND c.kind = 'open' AND c.ts >= ? AND c.ts < ?)"
        args = (p["start_ts"], p["end_ts"], album_id)
    else:
        opens = "COALESCE((SELECT SUM(o.opens) FROM photo_opens o WHERE o.photo_id = p.id AND o.day BETWEEN ? AND ?), 0)"
        args = (p["start"], p["end"], album_id)
    rows = conn.execute(
        f"""SELECT p.id, p.viewer_name, p.base_key, p.variants, p.width, p.height,
                   ROW_NUMBER() OVER (ORDER BY {PHOTO_ORDER}) AS number, {opens} AS opens
            FROM photos p WHERE p.album_id = ? ORDER BY {PHOTO_ORDER}""", args).fetchall()
    if whole:
        return rows
    opened = [r for r in rows if r["opens"]]
    return sorted(opened, key=lambda r: (-r["opens"], r["number"]))[:TOP]


def top_photos(conn, p, limit=30):
    """The most opened photos across albums, with what a thumbnail and a link need."""
    if p["timed"]:
        return conn.execute(
            """SELECT ph.*, a.slug AS album_slug, a.title AS album_title, COUNT(*) AS opens, COUNT(DISTINCT c.visitor) AS openers
               FROM clicks c JOIN photos ph ON ph.id = c.photo_id JOIN albums a ON a.id = ph.album_id
               WHERE c.kind = 'open' AND c.ts >= ? AND c.ts < ? GROUP BY ph.id ORDER BY opens DESC, ph.id LIMIT ?""",
            (p["start_ts"], p["end_ts"], limit)).fetchall()
    return stats.top_photos(conn, p["start"], p["end"], limit)


def first_click(conn):
    """When the click log begins (South African time, to the minute), or None: shown beside minute-level charts."""
    ts = conn.execute("SELECT MIN(ts) FROM clicks").fetchone()[0]
    return (datetime.strptime(ts, "%Y-%m-%d %H:%M:%S") + timedelta(hours=2)).strftime("%Y-%m-%d %H:%M") if ts else None


# ---- the timeline ---------------------------------------------------------------------------------------------------------------------

def day_window(day):
    """The UTC times a South African day runs between, as text for comparing with `clicks.ts`."""
    start = datetime.fromisoformat(day) - timedelta(hours=2)
    return start.strftime("%Y-%m-%d %H:%M:%S"), (start + timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S")


def minutes_into_day(ts):
    """Minutes since midnight (South African time) of a stored UTC time."""
    t = datetime.strptime(ts, "%Y-%m-%d %H:%M:%S") + timedelta(hours=2)
    return t.hour * 60 + t.minute + t.second / 60


def clock(ts):
    return (datetime.strptime(ts, "%Y-%m-%d %H:%M:%S") + timedelta(hours=2)).strftime("%H:%M:%S")


def visitors_of_day(conn, day):
    """The day's visitor codes in the order they first clicked, so 'Visitor 1' is the earliest: {code: number}. Numbers are made from the
    whole day, so a filter on an album or device does not renumber anyone."""
    lo, hi = day_window(day)
    codes = [r[0] for r in conn.execute("SELECT visitor FROM clicks WHERE ts >= ? AND ts < ? GROUP BY visitor ORDER BY MIN(ts), visitor", (lo, hi))]
    return {code: i for i, code in enumerate(codes, 1)}


def day_clicks(conn, day, album_id=None, device=None):
    lo, hi = day_window(day)
    sql = """SELECT c.id, c.ts, c.kind, c.visitor, c.device, c.album_id, a.slug, a.title AS album_title,
                    c.photo_id, p.base_key, p.variants, p.viewer_name
             FROM clicks c JOIN albums a ON a.id = c.album_id LEFT JOIN photos p ON p.id = c.photo_id
             WHERE c.ts >= ? AND c.ts < ?"""
    args = [lo, hi]
    if album_id:
        sql += " AND c.album_id = ?"
        args.append(album_id)
    if device in ("phone", "desktop"):
        sql += " AND c.device = ?"
        args.append(device)
    return conn.execute(sql + " ORDER BY c.ts, c.id", args).fetchall()


def clamp_zoom(zoom):
    """A zoom the slider could give: a multiple of ZOOM_STEP between ZOOM_MIN and ZOOM_MAX (the default if it is not a number)."""
    if not isinstance(zoom, int):
        return DEFAULT_ZOOM
    return max(ZOOM_MIN, min(ZOOM_MAX, round(zoom / ZOOM_STEP) * ZOOM_STEP))


def parse_time(text):
    """'HH:MM' as minutes since midnight, or None."""
    try:
        h, m = text.split(":")
        h, m = int(h), int(m)
    except (AttributeError, ValueError):
        return None
    return h * 60 + m if 0 <= h < 24 and 0 <= m < 60 else None


def hhmm(minutes):
    minutes = max(0, min(1439, int(minutes)))
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def tick_step(zoom):
    """Minutes between labelled ticks: the first of a few round steps that leaves the labels about 80 px apart."""
    return next((m for m in (1, 2, 5, 10, 15, 30, 60) if m * zoom >= 80), 60)


def timeline(conn, day, start=None, end=None, album_id=None, device=None, visitor=None, zoom=DEFAULT_ZOOM):
    """One window of one day as lanes. `start` and `end` are minutes since midnight (South African time); a window that is not given
    starts at the first click that matches the filters and runs WINDOW minutes. Each lane is one visitor code that clicked in the
    window; its events are placed at their time (zoom px per minute) and, where they would overlap, stacked in sub-rows so nothing hides
    another. Returns {lanes, ticks, width, tick_px, zoom, visitors, start, end, earlier, later}: the last two are where the window
    starts if it is moved back or forward by its own length (None at the edges of the day)."""
    zoom = clamp_zoom(zoom)
    numbers = visitors_of_day(conn, day)
    rows = [r for r in day_clicks(conn, day, album_id, device) if visitor is None or numbers.get(r["visitor"]) == visitor]
    mins = [minutes_into_day(r["ts"]) for r in rows]
    empty = {"lanes": [], "ticks": [], "width": 0, "tick_px": 0, "zoom": zoom, "visitors": numbers, "start": None, "end": None,
             "earlier": None, "later": None, "clicks": len(rows)}
    if not rows:
        return empty
    start = int(min(mins)) if start is None else start
    end = start + WINDOW if end is None else end
    end = min(max(end, start + 1), start + MAX_WINDOW, 1440)
    inside = [(r, m) for r, m in zip(rows, mins, strict=True) if start <= m < end]
    length = end - start
    width = int(length * zoom) + OPEN_W
    step = tick_step(zoom)
    first_tick = -(-start // step) * step  # the first multiple of step at or after the window start
    ticks = [{"x": int((m - start) * zoom), "label": f"{m // 60:02d}:{m % 60:02d}"} for m in range(first_tick, end + 1, step)]
    by_code = {}
    for r, m in inside:
        by_code.setdefault(r["visitor"], []).append((r, m))
    lanes = []
    for code, events in sorted(by_code.items(), key=lambda kv: numbers[kv[0]]):
        ends, items = [], []  # ends: where each sub-row is used up to
        for r, m in events:
            x = int((m - start) * zoom)
            w = OPEN_W if r["kind"] == "open" else MARK_W
            row = next((i for i, e in enumerate(ends) if x >= e), len(ends))
            if row == len(ends):
                ends.append(0)
            ends[row] = x + w + 2
            items.append({"x": x, "y": row * LANE_STEP, "kind": r["kind"], "time": clock(r["ts"]), "album": r["album_title"], "slug": r["slug"],
                          "photo": r if r["photo_id"] else None})
        kinds = Counter(r["kind"] for r, _ in events)
        devices = Counter(r["device"] for r, _ in events if r["device"])
        lanes.append({"number": numbers[code], "device": devices.most_common(1)[0][0] if devices else None, "events": items,
                      "height": max(1, len(ends)) * LANE_STEP, "opens": kinds["open"], "albums": len({r["album_id"] for r, _ in events}),
                      "from": clock(events[0][0]["ts"]), "to": clock(events[-1][0]["ts"])})
    return {"lanes": lanes, "ticks": ticks, "width": width, "tick_px": step * zoom, "zoom": zoom, "visitors": numbers, "start": start, "end": end,
            "earlier": max(0, start - length) if start > 0 else None, "later": start + length if end < 1440 else None, "clicks": len(rows)}


def day_albums(conn, day):
    """(id, title) of the albums clicked on that day: the choices for the timeline's album filter."""
    lo, hi = day_window(day)
    return conn.execute("SELECT a.id, a.title FROM clicks c JOIN albums a ON a.id = c.album_id WHERE c.ts >= ? AND c.ts < ? GROUP BY a.id ORDER BY a.title",
                        (lo, hi)).fetchall()


def parse_day(text):
    try:
        return date.fromisoformat(text).isoformat()
    except (TypeError, ValueError):
        return today().isoformat()
