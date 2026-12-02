"""The numbers behind the admin Journeys screens (#89): turn the stored view.* and visit.page events into answers.

Everything is computed in Python from the events of the last `days` days: a few thousand rows at most while there are tens of
members. A visit is one page load; its summaries (the page sends one each time the member leaves or switches away) are merged.
"""
import json
from collections import Counter, defaultdict
from statistics import median

from .gallery import queries

PHONE_WIDTH = 700  # px: a screen narrower than this is called a phone
BUCKET = 10  # photos per bar in the attention chart


def _rows(conn, action, days, album_id=None, user_id=None):
    sql = "SELECT id, ts, user_id, target_id, detail FROM events WHERE action = ? AND ts >= datetime('now', ?)"
    args = [action, f"-{int(days)} days"]
    if album_id is not None:
        sql += " AND target_type = 'album' AND target_id = ?"
        args.append(album_id)
    if user_id is not None:
        sql += " AND user_id = ?"
        args.append(user_id)
    for r in conn.execute(sql + " ORDER BY id", args):
        yield {**dict(r), "detail": json.loads(r["detail"]) if r["detail"] else {}}


def visits(conn, days, album_id=None, user_id=None, include_admin=False):
    """Merged visits (one per page load), oldest first. Summaries sharing a member and a visit id are added together."""
    merged = {}
    for r in _rows(conn, "visit.page", days, album_id, user_id):
        d = r["detail"]
        if d.get("admin") and not include_admin:
            continue
        key = (r["user_id"], d["visit"]) if d.get("visit") else ("single", r["id"])
        v = merged.setdefault(key, {"user_id": r["user_id"], "ts": r["ts"], "page": d.get("page"), "album_id": r["target_id"],
                                    "total": 0, "reached": 0, "seconds": 0, "pauses": 0, "dwell": Counter(),
                                    "viewer": Counter(), "zoom": None, "width": None, "admin": bool(d.get("admin"))})
        v["total"] = d.get("total", v["total"])
        v["reached"] = max(v["reached"], d.get("reached", 0))
        v["seconds"] += d.get("seconds", 0)
        v["pauses"] += d.get("pauses", 0)
        v["zoom"] = d.get("zoom") or v["zoom"]
        v["width"] = d.get("width") or v["width"]
        for photo, ms in d.get("dwell", []):
            v["dwell"][photo] += ms
        for photo, ms in d.get("viewer", []):
            v["viewer"][photo] += ms
    return list(merged.values())


def is_phone(v):
    return v["width"] is not None and v["width"] < PHONE_WIDTH


def _keep(vs, zoom="", device=""):
    return [v for v in vs if (not zoom or v["zoom"] == zoom)
            and (not device or (device == "phone") == is_phone(v) and v["width"] is not None)]


def _median(values):
    return median(values) if values else None


def overview(conn, days, include_admin=False):
    """One row per album, most opened first: how often it was opened and by how many members, and how far and how long
    members looked through it. Also how many times the albums list itself was opened."""
    opens, members = Counter(), defaultdict(set)
    for r in _rows(conn, "view.album", days):
        if r["detail"].get("admin") and not include_admin:
            continue
        opens[r["target_id"]] += 1
        members[r["target_id"]].add(r["user_id"])
    list_opens = sum(1 for r in _rows(conn, "view.albums", days) if include_admin or not r["detail"].get("admin"))
    by_album = defaultdict(list)
    for v in visits(conn, days, include_admin=include_admin):
        if v["album_id"]:
            by_album[v["album_id"]].append(v)
    rows = []
    for a in conn.execute("SELECT id, slug, title FROM albums ORDER BY title"):
        vs = by_album.get(a["id"], [])
        if not opens[a["id"]] and not vs:
            continue
        shares = [100 * v["reached"] / v["total"] for v in vs if v["total"]]
        rows.append({"id": a["id"], "slug": a["slug"], "title": a["title"], "opens": opens[a["id"]],
                     "members": len(members[a["id"]]), "visits": len(vs),
                     "reached_pct": _median(shares), "seconds": _median([v["seconds"] for v in vs]),
                     "phones": sum(1 for v in vs if is_phone(v)), "desktops": sum(1 for v in vs if v["width"] and not is_phone(v))})
    rows.sort(key=lambda r: (-r["opens"], -r["visits"], r["title"]))
    return {"albums": rows, "list_opens": list_opens}


def attention(conn, album, days, zoom="", device="", include_admin=False):
    """How members looked through one album, by position: for each block of 10 photos, the share of visits that got as far
    as it and the average seconds each photo was on screen (over the visits that got there; a photo never on screen counts 0)."""
    order = queries.album_layout(conn, album["id"])[0]
    position = {pid: i + 1 for i, pid in enumerate(order)}
    vs = _keep(visits(conn, days, album_id=album["id"], include_admin=include_admin), zoom, device)
    total = len(order)
    blocks = []
    for start in range(1, total + 1, BUCKET):
        end = min(start + BUCKET - 1, total)
        reached = [v for v in vs if v["reached"] >= start]
        ms = sum(m for v in reached for pid, m in v["dwell"].items() if start <= position.get(pid, 0) <= end)
        blocks.append({"start": start, "end": end, "visits": len(reached),
                       "reached_pct": 100 * len(reached) / len(vs) if vs else 0,
                       "seconds_per_photo": ms / 1000 / len(reached) / (end - start + 1) if reached else None})
    photos = Counter()
    for v in vs:
        for pid, m in v["dwell"].items():
            photos[pid] += m
        for pid, m in v["viewer"].items():
            photos[pid] += m
    came = Counter()
    for r in _rows(conn, "view.album", days, album_id=album["id"]):
        if include_admin or not r["detail"].get("admin"):
            came[r["detail"].get("came_from", "direct")] += 1
    return {"visits": len(vs), "members": len({v["user_id"] for v in vs}), "total": total, "blocks": blocks,
            "median_reached": _median([v["reached"] for v in vs]), "median_seconds": _median([v["seconds"] for v in vs]),
            "pauses": sum(v["pauses"] for v in vs), "came_from": came.most_common(),
            "top_photos": [(pid, position.get(pid), ms / 1000) for pid, ms in photos.most_common(8)],
            "zooms": Counter(v["zoom"] or "unknown" for v in vs), "phones": sum(1 for v in vs if is_phone(v)),
            "desktops": sum(1 for v in vs if v["width"] and not is_phone(v))}


def trail(conn, user_id, days, limit=300):
    """What one member looked at, newest first: pages they opened and visits they made, with the times."""
    names = {r["id"]: r["title"] for r in conn.execute("SELECT id, title FROM albums")}
    items = []
    for action in ("view.albums", "view.album", "view.photo", "view.highlights"):
        for r in _rows(conn, action, days, user_id=user_id):
            d = r["detail"]
            what = {"view.albums": "Opened the albums list", "view.highlights": "Opened Highlights",
                    "view.album": f"Opened {names.get(r['target_id'], d.get('album', 'an album'))}",
                    "view.photo": f"Opened photo {r['target_id']}" + (f" in {d['album']}" if d.get("album") else "")}[action]
            items.append({"ts": r["ts"], "what": what, "detail": f"from {d['came_from']}" if d.get("came_from") else "",
                          "admin": bool(d.get("admin"))})
    for v in visits(conn, days, user_id=user_id, include_admin=True):
        title = "Highlights" if v["page"] == "@highlights" else names.get(v["album_id"], v["page"])
        bits = [f"reached photo {v['reached']} of {v['total']}" if v["total"] else f"reached photo {v['reached']}",
                f"{v['seconds']} s", f"{v['pauses']} pauses" if v["pauses"] else "", v["zoom"] or "",
                f"{v['width']} px" if v["width"] else ""]
        top = ", ".join(f"photo {p} {m // 1000}s" for p, m in v["dwell"].most_common(4))
        items.append({"ts": v["ts"], "what": f"Looked through {title}",
                      "detail": " · ".join(b for b in bits if b) + (f" · longest on: {top}" if top else ""), "admin": v["admin"]})
    items.sort(key=lambda i: i["ts"], reverse=True)
    return items[:limit]
