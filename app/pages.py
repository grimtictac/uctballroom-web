"""Site pages: just the home page for now."""
import random
from datetime import date
from functools import cache
from pathlib import Path

from flask import Blueprint, Response, current_app, render_template, url_for

from .db import get_db
from .gallery import queries
from .gallery.routes import more_url, page_of, strip_tiles

bp = Blueprint("pages", __name__)



@cache
def _file_version(path):
    try:
        return int(Path(path).stat().st_mtime)
    except OSError:
        return 0


def asset(filename):
    """Static file URL stamped with the file's modification time, so a changed file is never served from
    a browser's cache (static files are cached for a day, and a stale stylesheet breaks the new HTML)."""
    version = _file_version(str(Path(current_app.static_folder) / filename))
    return url_for("static", filename=filename, v=version)


@bp.app_context_processor
def site_context():
    return {"current_year": date.today().year, "asset": asset,
            "members_enabled": bool(current_app.config["MEMBERS_ENABLED"]),
            "stats_enabled": bool(current_app.config["STATS_ENABLED"])}


# No crawling or indexing by anyone: well-behaved bots read robots.txt; the header also covers pages a
# search engine finds through a link elsewhere without crawling (robots.txt alone doesn't stop indexing).
@bp.get("/robots.txt")
def robots():
    return Response("User-agent: *\nDisallow: /\n", mimetype="text/plain")


@bp.after_app_request
def no_index(response):
    response.headers["X-Robots-Tag"] = "noindex, nofollow, noimageindex"
    return response


@bp.get("/")
def home():
    album = queries.get_album(get_db(), queries.HOME_ALBUM)
    photos, next_offset = page_of(album, 0) if album else ([], None)
    conn = get_db()
    seed = random.randrange(1_000_000)
    tiles = strip_tiles(conn, seed, 0, queries.get_settings(conn)["strip_click"]) if current_app.config["HOME_STRIP_ENABLED"] else []
    return render_template("home.html", album=album, photos=photos, more_url=more_url(album["slug"], next_offset) if album else None,
                           strip=tiles, strip_seed=seed, strip_next=len(tiles))

