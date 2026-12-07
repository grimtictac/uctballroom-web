"""Whole-album zips: built once on the server from the photos' viewer JPEGs, stored on the Space, offered as one download."""
import hashlib
import secrets
import tempfile
import zipfile
from pathlib import Path

import click
from flask import current_app
from flask.cli import with_appcontext

from . import db as dbmod
from .gallery.queries import PHOTO_ORDER
from .storage import get_storage

ZIP_TYPE = "application/zip"


def album_files(conn, album_id):
    """The album's photos that have a viewer JPEG, in album order, as (storage key, file name inside the zip). Two photos with
    the same file name get a number added so nothing is overwritten."""
    rows = conn.execute(f"SELECT p.base_key, p.viewer_name FROM photos p WHERE p.album_id = ? AND p.viewer_name IS NOT NULL "
                        f"ORDER BY {PHOTO_ORDER}", (album_id,)).fetchall()
    seen, files = set(), []
    for r in rows:
        name, n = r["viewer_name"], 1
        while name in seen:
            n += 1
            stem, dot, ext = r["viewer_name"].rpartition(".")
            name = f"{stem}-{n}{dot}{ext}"
        seen.add(name)
        files.append((f"{r['base_key']}/{r['viewer_name']}", name))
    return files


def signature(files):
    """A fingerprint of what a zip holds: which files, in which order."""
    return hashlib.sha256("\n".join(f"{key}|{name}" for key, name in files).encode()).hexdigest()


def zip_is_current(conn, album):
    """Whether the album's stored zip matches its photos as they are now (False when it has none)."""
    if not album["zip_key"]:
        return False
    return album["zip_signature"] == signature(album_files(conn, album["id"]))


def build_zip(conn, storage, album, tmp_dir=None, say=lambda text: None):
    """Build the album's zip, upload it, record it, and delete the one it replaces. Returns (photos, bytes), or None for an album
    with no viewer JPEGs. The JPEGs are already compressed, so they are stored as they are."""
    files = album_files(conn, album["id"])
    if not files:
        return None
    old_key = album["zip_key"]
    key = f"zips/{album['slug']}-{secrets.token_hex(8)}.zip"
    with tempfile.TemporaryDirectory(dir=tmp_dir) as work:
        path = Path(work) / "album.zip"
        with zipfile.ZipFile(path, "w", zipfile.ZIP_STORED) as z:
            for i, (source, name) in enumerate(files, 1):
                z.writestr(name, storage.download(source))
                if i % 50 == 0:
                    say(f"  {i}/{len(files)}")
        size = path.stat().st_size
        storage.upload_file(key, path, ZIP_TYPE, content_disposition=f'attachment; filename="{album["slug"]}.zip"')
    conn.execute("UPDATE albums SET zip_key = ?, zip_signature = ?, zip_photos = ?, zip_bytes = ?, zip_built_at = datetime('now') "
                 "WHERE id = ?", (key, signature(files), len(files), size, album["id"]))
    conn.commit()
    if old_key:
        storage.delete_keys([old_key])
    return len(files), size


def human_size(n):
    return f"{n / 1_000_000:.0f} MB" if n >= 1_000_000 else f"{max(1, round(n / 1000))} KB"


@click.command("build-zips")
@click.argument("slugs", nargs=-1)
@click.option("--all", "everything", is_flag=True, help="Every album (only those without a current zip unless --force).")
@click.option("--force", is_flag=True, help="Rebuild even when the zip is current.")
@click.option("--tmp", "tmp_dir", type=click.Path(file_okay=False), help="Where to build the zip (default: the system temp folder).")
@with_appcontext
def build_zips_cmd(slugs, everything, force, tmp_dir):
    """Build the whole-album zips that are missing or out of date (or the named albums)."""
    if not slugs and not everything:
        raise click.UsageError("Name the albums to build, or pass --all.")
    conn = dbmod.connect(current_app.config["DATABASE"])
    storage = get_storage()
    try:
        if slugs:
            albums = [conn.execute("SELECT * FROM albums WHERE slug = ?", (s,)).fetchone() or click.UsageError(f"No album {s}")
                      for s in slugs]
            for a in albums:
                if isinstance(a, click.UsageError):
                    raise a
        else:
            albums = conn.execute("SELECT * FROM albums ORDER BY slug").fetchall()
        built = current = empty = 0
        for a in albums:
            if not force and zip_is_current(conn, a):
                current += 1
                continue
            click.echo(f"{a['slug']}: building")
            result = build_zip(conn, storage, a, tmp_dir, say=click.echo)
            if result is None:
                empty += 1
                click.echo(f"{a['slug']}: no viewer JPEGs, skipped")
            else:
                built += 1
                click.echo(f"{a['slug']}: {result[0]} photos, {human_size(result[1])}")
        click.echo(f"built {built}, already current {current}, skipped {empty}")
    finally:
        conn.close()
