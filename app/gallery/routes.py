from flask import (
    Blueprint,
    abort,
    current_app,
    jsonify,
    redirect,
    render_template,
    request,
    url_for,
)
from flask_login import login_required

from ..db import get_db
from ..journeys import came_from, enabled, record_view
from ..security import RateLimit
from ..storage import get_storage
from ..zips import human_size, zip_is_current
from . import queries

bp = Blueprint("gallery", __name__)

zip_downloads = RateLimit("album-zips", limit=5, window=600)  # whole-album zips per address (each is tens of MB)
ROW_HEIGHT = 240  # target row height (px) of the justified grid; keep in sync with CSS
ALL_MAX = 500  # an album up to this many photos sends everything after its first page in one go (see page_of)
EAGER_TOP = 12  # the first photos of an album page load straight away; the rest of the grid loads lazily
# Photo size in the grid (the zoom pill): each level multiplies the row height. The level is remembered in a cookie; with no
# cookie a phone starts on medium and everything else on large.
# Row heights of 240, 100 and 66 px: chosen so that even a 360 px wide phone shows 1, 2 and 3 landscape photos across
# (a row fits as many photos as their widths allow at that height, then stretches them to fill the screen).
ZOOM_LEVELS = {"large": 1.0, "medium": 0.42, "small": 0.275}
ZOOM_PAGES = ("gallery.album", "gallery.album_photos", "gallery.highlights", "gallery.highlights_photos")


def variants_of(photo):
    return [int(w) for w in photo["variants"].split(",")]


def best_width(photo, target):
    ws = variants_of(photo)
    return next((w for w in ws if w >= target), ws[-1])


def photo_url(photo, width):
    return get_storage().public_url(f"{photo['base_key']}/{width}.webp")


def photo_srcset(photo):
    return ", ".join(f"{photo_url(photo, w)} {w}w" for w in variants_of(photo))


def viewer_url(photo):
    """The image the photo viewer shows and the download button gives: the photo's JPEG, named for its album and photo. A photo
    that does not have one yet falls back to its largest WebP."""
    if photo["viewer_name"]:
        return get_storage().public_url(f"{photo['base_key']}/{photo['viewer_name']}")
    return photo_url(photo, best_width(photo, 1600))


def original_url(photo):
    return get_storage().public_url(f"{photo['base_key']}/original.{photo['original_ext']}")


def zoom_level():
    chosen = request.cookies.get("zoom")
    if chosen in ZOOM_LEVELS:
        return chosen
    return "medium" if "Mobi" in request.headers.get("User-Agent", "") else "large"


@bp.app_context_processor
def helpers():
    zoom = zoom_level() if request.endpoint in ZOOM_PAGES else "large"  # only the album and highlights grids zoom
    return {
        "zoom": zoom,
        "zoom_factor": ZOOM_LEVELS[zoom],
        "zoom_levels": ZOOM_LEVELS,
        "photo_url": photo_url,
        "photo_srcset": photo_srcset,
        "best_width": best_width,
        "original_url": original_url,
        "viewer_url": viewer_url,
        "row_height": ROW_HEIGHT,
    }


STRIP_BATCH = 14


def strip_tiles(conn, seed, offset, click):
    """One batch of strip tiles as plain dicts (used for the first batch and for the JSON that follows it)."""
    tiles = []
    for p in queries.strip_photos(conn, seed, offset, STRIP_BATCH):
        href = url_for("gallery.album", slug=p["slug"])
        tiles.append({"id": p["id"], "src": photo_url(p, best_width(p, 400)), "w": p["width"], "h": p["height"],
                      "placeholder": p["placeholder"], "album": p["title"], "top": href,
                      "href": f"{href}?at={p['id']}" if click == "photo" else href})
    return tiles


@bp.get("/strip")
def strip():
    """JSON: the next batch of front-page strip tiles."""
    seed = request.args.get("seed", 0, type=int)
    offset = max(0, request.args.get("offset", 0, type=int))
    conn = get_db()
    return jsonify(tiles=strip_tiles(conn, seed, offset, queries.get_settings(conn)["strip_click"]))


@bp.get("/albums/")
def albums():
    record_view("view.albums")
    conn = get_db()
    hl = queries.get_settings(conn)
    return render_template("gallery/albums.html", albums=queries.shuffled(queries.list_albums(conn), hl), hl=hl)


def page_of(album, offset, rest_of=None):
    """One page of an album's tiles. For the follow-up request (`rest_of` = how many photos the album has) a small
    album returns everything after the first page at once, so the scrollbar is honest and the viewer knows every photo."""
    size = current_app.config.get("GALLERY_PAGE_SIZE", 60)
    if rest_of is not None and rest_of <= current_app.config.get("GALLERY_ALL_MAX", ALL_MAX):
        size = max(size, rest_of)
    photos, has_more = queries.album_photos(get_db(), album["id"], size, offset)
    return photos, (offset + size if has_more else None)


def more_url(slug, next_offset):
    """Where the paging marker fetches the next page of an album from, or None on the last page."""
    return None if next_offset is None else url_for("gallery.album_photos", slug=slug, offset=next_offset)


def group_context(layout, offset):
    """What the tile template needs to draw group headings for a page that starts at `offset`."""
    ids, group_of, _groups = layout
    return {"gmap": group_of, "prev_gid": group_of.get(ids[offset - 1]) if 0 < offset <= len(ids) else None}


@bp.get("/albums/<slug>")
def album(slug):
    conn = get_db()
    album = queries.get_album(conn, slug) or abort(404)
    record_view("view.album", target=("album", album["id"]), album=slug, came_from=came_from())
    layout = queries.album_layout(conn, album["id"])
    ids = layout[0]
    at = request.args.get("at", type=int)
    offset = ids.index(at) if at in ids else 0  # ?at=<photo> opens the album starting at that photo
    photos, next_offset = page_of(album, offset)
    zip_ready = zip_is_current(conn, album)
    return render_template("gallery/album.html", album=album, photos=photos, more_url=more_url(slug, next_offset),
                           jumped=offset > 0, zip_ready=zip_ready, zip_size=human_size(album["zip_bytes"]) if zip_ready else None,
                           prefetch=True, eager_top=EAGER_TOP,  # the rest follows by itself once the top has loaded
                           total=len(ids), double_tap_ms=queries.get_settings(conn)["double_tap_ms"],
                           journey_page=slug if enabled() else None, **group_context(layout, 0))


@bp.get("/albums/<slug>/zip")
def album_zip(slug):
    """Send the visitor to the album's pre-built zip. The zip's own address is not in the page (it has a random part), and each
    address may fetch only a few zips in a while. No current zip (none built, or the album changed since) is a plain 404."""
    conn = get_db()
    album = queries.get_album(conn, slug) or abort(404)
    if not zip_is_current(conn, album):
        abort(404)
    if not zip_downloads.allow(request.remote_addr):
        return "Too many album downloads just now: please try again in a few minutes.", 429, {"Retry-After": "600"}
    record_view("view.album_zip", target=("album", album["id"]), album=slug)
    return redirect(get_storage().public_url(album["zip_key"]))


@bp.get("/albums/<slug>/photos")
def album_photos(slug):
    """htmx fragment: the next page of tiles plus an out-of-band replacement of the sentinel."""
    conn = get_db()
    album = queries.get_album(conn, slug) or abort(404)
    offset = max(0, request.args.get("offset", 0, type=int))
    layout = queries.album_layout(conn, album["id"])
    photos, next_offset = page_of(album, offset, rest_of=len(layout[0]))
    return render_template("gallery/_page.html", album=album, photos=photos, more_url=more_url(slug, next_offset),
                           total=len(layout[0]), **group_context(layout, offset))


def _highlights_page(offset):
    """(photos, URL of the next page or None) for the highlights feed."""
    size = current_app.config.get("GALLERY_PAGE_SIZE", 60)
    photos, has_more = queries.highlight_photos(get_db(), size, offset)
    return photos, url_for("gallery.highlights_photos", offset=offset + size) if has_more else None


@bp.get("/highlights")
@login_required
def highlights():
    """Photos members have liked, as a feed: for logged-in members only, with no counts and no names."""
    photos, more = _highlights_page(0)
    record_view("view.highlights", came_from=came_from())
    return render_template("gallery/highlights.html", photos=photos, more_url=more,
                           journey_page="@highlights" if enabled() else None,
                           double_tap_ms=queries.get_settings(get_db())["double_tap_ms"])


@bp.get("/highlights/photos")
@login_required
def highlights_photos():
    """htmx fragment: the next page of the highlights feed plus an out-of-band replacement of the paging marker."""
    photos, more = _highlights_page(max(0, request.args.get("offset", 0, type=int)))
    return render_template("gallery/_page.html", photos=photos, more_url=more)


@bp.get("/photo/<int:photo_id>")
def photo(photo_id):
    conn = get_db()
    photo = queries.get_photo(conn, photo_id) or abort(404)
    record_view("view.photo", target=("photo", photo_id), album=photo["album_slug"], came_from=came_from())
    prev_id, next_id = queries.neighbours(conn, photo["album_id"], photo_id)
    return render_template("gallery/photo.html", photo=photo, prev_id=prev_id, next_id=next_id)
