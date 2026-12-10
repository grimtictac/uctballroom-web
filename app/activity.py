"""What the Activity screen shows (admin): charts of clicks per album and per photo, the most clicked photos, and a timeline of clicks.

The charts come from the daily totals (stats.py: photo_opens, album_depth), so they cover any dates. The timeline comes from the click
log (the `clicks` table), one SAST day at a time, with one lane per visitor code. A click is a photo held open in the viewer for a moment."""
from collections import Counter
from datetime import date, datetime, timedelta

from .gallery.queries import PHOTO_ORDER
from .stats import today

TOP = 25  # bars in the photo chart unless the whole album is asked for
LANE_STEP = 36  # px a lane row takes (a thumbnail is 32 px)
OPEN_W, MARK_W = 34, 14  # px an open (a thumbnail) and a visit/end mark take on the time line
ZOOMS = (1, 3, 10, 30)  # px per minute
DEFAULT_ZOOM = 3


def photo_label(photo):
    """The file name people know a photo by (the viewer JPEG's name), or its number when it has none yet."""
    return photo["viewer_name"] or f"photo {photo['id']}"


def album_totals(conn, start, end):
    """Per album with any activity: times it was opened (visits) and photos opened in it, for the dates."""
    rows = conn.execute(
        """SELECT a.id, a.slug, a.title,
                  COALESCE((SELECT SUM(d.visits) FROM album_depth d WHERE d.album_id = a.id AND d.tenth = 0 AND d.day BETWEEN ?1 AND ?2), 0) AS visits,
                  COALESCE((SELECT SUM(o.opens) FROM photo_opens o JOIN photos p ON p.id = o.photo_id
                            WHERE p.album_id = a.id AND o.day BETWEEN ?1 AND ?2), 0) AS opens
           FROM albums a""", (start, end)).fetchall()
    rows = [dict(r) for r in rows if r["visits"] or r["opens"]]
    return sorted(rows, key=lambda r: (-(r["opens"] + r["visits"]), r["title"]))


def albums_with_clicks(conn, start, end):
    """(id, slug, title) of albums that had photos opened, most opened first: the choices for the photo chart."""
    return conn.execute(
        """SELECT a.id, a.slug, a.title, SUM(o.opens) AS opens FROM photo_opens o JOIN photos p ON p.id = o.photo_id
           JOIN albums a ON a.id = p.album_id WHERE o.day BETWEEN ? AND ? GROUP BY a.id ORDER BY opens DESC, a.title""", (start, end)).fetchall()


def album_photos(conn, album_id, start, end, whole=False):
    """The photos of one album with their opens for the dates, each with its number in the album. Only the TOP most opened (and any
    that were opened at all) unless `whole`, which gives every photo in album order."""
    rows = conn.execute(
        f"""SELECT p.id, p.viewer_name, p.base_key, p.variants, p.width, p.height,
                   ROW_NUMBER() OVER (ORDER BY {PHOTO_ORDER}) AS number,
                   COALESCE((SELECT SUM(o.opens) FROM photo_opens o WHERE o.photo_id = p.id AND o.day BETWEEN ? AND ?), 0) AS opens
            FROM photos p WHERE p.album_id = ? ORDER BY {PHOTO_ORDER}""", (start, end, album_id)).fetchall()
    if whole:
        return rows
    opened = [r for r in rows if r["opens"]]
    return sorted(opened, key=lambda r: (-r["opens"], r["number"]))[:TOP]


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


def timeline(conn, day, album_id=None, device=None, visitor=None, zoom=DEFAULT_ZOOM):
    """Lanes for one day: {lanes, ticks, width, tick_px, zoom, visitors}. Each lane is one visitor code; its events are placed at
    their time (zoom px per minute) and, where they would overlap, stacked in sub-rows so nothing hides another."""
    zoom = zoom if zoom in ZOOMS else DEFAULT_ZOOM
    numbers = visitors_of_day(conn, day)
    rows = [r for r in day_clicks(conn, day, album_id, device) if visitor is None or numbers.get(r["visitor"]) == visitor]
    if not rows:
        return {"lanes": [], "ticks": [], "width": 0, "tick_px": 0, "zoom": zoom, "visitors": numbers}
    mins = [minutes_into_day(r["ts"]) for r in rows]
    first = int(min(mins) // 60) * 60  # the window starts on the hour of the first click ...
    last = int(max(mins) // 60 + 1) * 60  # ... and ends on the hour after the last one
    width = int((last - first) * zoom) + OPEN_W
    step = 60 if zoom <= 3 else 15 if zoom <= 10 else 5
    ticks = [{"x": int((m - first) * zoom), "label": f"{m // 60:02d}:{m % 60:02d}"} for m in range(first, last + 1, step)]
    by_code = {}
    for r, m in zip(rows, mins, strict=True):
        by_code.setdefault(r["visitor"], []).append((r, m))
    lanes = []
    for code, events in sorted(by_code.items(), key=lambda kv: numbers[kv[0]]):
        ends, items = [], []  # ends: where each sub-row is used up to
        for r, m in events:
            x = int((m - first) * zoom)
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
    return {"lanes": lanes, "ticks": ticks, "width": width, "tick_px": step * zoom, "zoom": zoom, "visitors": numbers}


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
