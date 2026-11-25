#!/usr/bin/env python3
"""A local page for importing albums into the LIVE site.

    uv run python deploy/import_ui.py [--workers N] [--start-dir DIR] [--no-browser]

Opens a page on this machine (127.0.0.1, protected by a random token): pick a folder, look through its
photos (and untick any you don't want), name the album, and add it to the queue. Keep adding folders while
an import is running: they join the run and start by themselves, one after another. It is the same engine
as deploy/import_batch.py: your cores resize the photos, they go straight to the live Space, and only the
finished database rows are sent to the server. Re-importing a folder is safe: photos already in the album
(or deleted from it) are skipped.
"""
import argparse
import hashlib
import logging
import os
import secrets
import socket
import sys
import tempfile
import threading
import time
import webbrowser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import import_batch as ib
from flask import Flask, abort, jsonify, make_response, request, send_file

HERE = Path(__file__).resolve().parent
MAX_MESSAGES = 200
RESTARTABLE = ("stopped", "failed")  # started once but not finished: these are re-planned before running again
THUMB_DIR = Path(tempfile.gettempdir()) / "uct-import-thumbs"


class WebDisplay:
    """Stands in for the terminal meter: keeps the messages the page shows above the progress bars."""

    def __init__(self):
        self.messages = []

    def draw(self, now, force=False):
        pass

    def say(self, msg, now):
        self.messages.append(msg.strip())
        del self.messages[:-MAX_MESSAGES]


def open_in_file_manager(path):
    """Show a folder in the system's file manager."""
    import subprocess
    if sys.platform.startswith("win"):
        os.startfile(path)
    else:
        opener = "open" if sys.platform == "darwin" else "xdg-open"
        subprocess.Popen([opener, str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


class Run:
    def __init__(self, albums, progress, display):
        self.albums, self.progress, self.display = albums, progress, display
        self.state = "running"  # running | done | stopped | error
        self.closed = False  # no more albums will be picked up: anything added now needs another Start
        self.stats = []
        self.stop = threading.Event()
        self.thread = None
        self.finished = None


class Importer:
    """Everything the page can do, kept apart from Flask so it can be tested directly."""

    def __init__(self, workers, log_path, start_dir, make_pool=None, opener=open_in_file_manager):
        self.workers, self.log_path, self.start_dir = workers, Path(log_path), Path(start_dir).expanduser()
        self.make_pool, self.opener = make_pool, opener
        self.queue = []  # every album added this session, with its status
        self.run = None
        self.lock = threading.RLock()

    @property
    def running(self):
        return bool(self.run and self.run.state == "running" and not self.run.closed)

    # -- choosing folders ---------------------------------------------------------------------
    def browse(self, path):
        folder = Path(path).expanduser().resolve() if path else self.start_dir
        if not folder.is_dir():
            raise ValueError(f"Not a folder: {folder}")
        subs = [e.name for e in sorted(folder.iterdir(), key=lambda e: e.name.lower())
                if e.is_dir() and not e.name.startswith(".")]
        photos = sum(1 for e in folder.iterdir() if e.is_file() and e.suffix.lower() in ib.PHOTO_SUFFIXES)
        return {"path": str(folder), "parent": str(folder.parent) if folder.parent != folder else None,
                "folders": subs, "photos": photos}

    def open_folder(self, folder):
        if not (folder or "").strip():
            raise ValueError("Choose a folder first.")
        path = Path(folder).expanduser()
        if not path.is_dir():
            raise ValueError(f"Not a folder: {path}")
        self.opener(path.resolve())
        return {"ok": True}

    # -- looking at photos ---------------------------------------------------------------------------
    def _find(self, slug):
        album = next((a for a in self.queue if a.slug == slug), None)
        if not album:
            raise ValueError(f"'{slug}' is not in the queue.")
        return album

    def editable(self, album):
        return album.status == "waiting" and not album.locked

    def photos(self, slug=None, folder=None):
        """The photos of a queued album (with what will happen to each) or of any folder (just to look at)."""
        if slug:
            album = self._find(slug)
            new = {t[0] for t in album.todo}
            files = [{"name": n, "size": sz,
                      "state": "excluded" if n in album.exclude else ("new" if n in new else "already")}
                     for n, sz in album.files.items()]
            return {"folder": str(album.folder), "files": files, "editable": self.editable(album), "slug": slug}
        path = Path(folder or "").expanduser()
        if not path.is_dir():
            raise ValueError(f"Not a folder: {path}")
        files = [{"name": e.name, "size": e.stat().st_size, "state": None} for e in sorted(path.iterdir())
                 if e.is_file() and e.suffix.lower() in ib.PHOTO_SUFFIXES]
        return {"folder": str(path), "files": files, "editable": False, "slug": None}

    def thumb(self, folder, name, width):
        """Path of a cached JPEG thumbnail of one photo (made on demand)."""
        from PIL import Image, ImageOps
        src = Path(folder).expanduser() / name
        if src.name != name or src.suffix.lower() not in ib.PHOTO_SUFFIXES or not src.is_file():
            raise ValueError("No such photo.")
        width = max(120, min(int(width), 2400))
        stat = src.stat()
        key = hashlib.sha1(f"{src}|{stat.st_mtime_ns}|{stat.st_size}|{width}".encode()).hexdigest()
        out = THUMB_DIR / f"{key}.jpg"
        if not out.exists():
            THUMB_DIR.mkdir(parents=True, exist_ok=True)
            tmp = out.with_suffix(f".{secrets.token_hex(4)}.tmp")
            with Image.open(src) as im:
                im.draft("RGB", (width, width))  # JPEGs decode at reduced size: far faster for big photos
                im = ImageOps.exif_transpose(im)
                im.thumbnail((width, width))
                im.convert("RGB").save(tmp, "JPEG", quality=82)
            tmp.replace(out)
        return out

    def set_excluded(self, slug, names):
        with self.lock:
            album = self._find(slug)
            if not self.editable(album):
                raise ValueError("That album has already started uploading.")
            if not isinstance(names, list) or not all(n in album.files for n in names):
                raise ValueError("Unknown photo.")
            album.exclude = set(names)
            ib.replan(album)
            return self.describe(album)

    # -- the queue -----------------------------------------------------------------------------
    def describe(self, a):
        return {"slug": a.slug, "title": a.title, "folder": str(a.folder), "photos": a.count, "new": len(a.todo),
                "already": a.skipped, "excluded": len(a.exclude), "bytes": a.todo_bytes,
                "size": ib.fmt_bytes(a.todo_bytes), "exists": bool(a.server.get("exists")), "status": a.status,
                "editable": self.editable(a)}

    def add(self, folder, slug, title):
        """Scan a folder and queue it. Allowed at any time: during a run it joins the run."""
        from app.importer import SLUG_RE
        slug, title = (slug or "").strip(), (title or "").strip()
        if not SLUG_RE.match(slug):
            raise ValueError("The web name can only use lowercase letters, digits and hyphens (e.g. medals-2027).")
        if not title:
            raise ValueError("Give the album a title.")
        with self.lock:
            if any(a.slug == slug and a.status != "done" for a in self.queue):
                raise ValueError(f"'{slug}' is already in the queue.")
        album = ib.Album(slug, title, Path(folder).expanduser())
        ib.scan(album)  # raises ValueError for a missing or empty folder
        ib.fingerprint(album, ib.server_state(slug))  # slow part (hashing): done outside the lock
        with self.lock:
            self.queue = [a for a in self.queue if not (a.slug == slug and a.status == "done")]
            self.queue.append(album)
            if self.running and album.todo:  # a run is going: this album simply joins it
                self.run.albums.append(album)
        return self.describe(album)

    def remove(self, slug):
        with self.lock:
            album = self._find(slug)
            if not self.editable(album):
                raise ValueError("That album has already started uploading.")
            self.queue.remove(album)
            if self.run and album in self.run.albums:
                self.run.albums.remove(album)

    def clear_finished(self):
        with self.lock:
            self.queue = [a for a in self.queue if a.status != "done"]

    # -- running ------------------------------------------------------------------------------------
    def can_start(self):
        return not self.running and any(
            a.status in ("waiting",) + RESTARTABLE and (a.todo or a.status in RESTARTABLE) for a in self.queue)

    def start(self):
        with self.lock:
            if self.running:
                raise RuntimeError("An import is already running.")
            candidates = [a for a in self.queue if a.status in ("waiting",) + RESTARTABLE]
            for a in candidates:
                if a.status in RESTARTABLE:  # part of it may have gone through: ask the server again
                    ib.replan(a, ib.server_state(a.slug))
                    a.status = "waiting"
            albums = [a for a in candidates if a.todo]
            if not albums:
                raise ValueError("Nothing new to import in the queue.")
            cfg = ib.local_storage_config(ib.server_state(albums[0].slug))  # also checks the bucket matches
            now = time.monotonic()
            progress = ib.Progress(albums, now, self.workers)
            progress.work.start(now)
            progress.net.start(now)
            run = Run(albums, progress, WebDisplay())
            self.run = run
        run.thread = threading.Thread(target=self._work, args=(run, cfg), daemon=True)
        run.thread.start()

    def _work(self, run, cfg):
        def take(i):  # the next album to import, or None (which also closes the run to newcomers)
            with self.lock:
                if i < len(run.albums):
                    run.albums[i].locked = True
                    return run.albums[i]
                run.closed = True
                return None

        def peek(i):
            with self.lock:
                if i < len(run.albums):
                    run.albums[i].locked = True  # from here on it can't be edited or removed
                    return run.albums[i]
                return None

        make_pool = (lambda: self.make_pool(self.workers, cfg)) if self.make_pool else None
        try:
            with self.log_path.open("a") as log:
                code, run.stats = ib.execute(run.progress, run.display, log, cfg, make_pool=make_pool,
                                             should_stop=run.stop.is_set, take=take, peek=peek)
            run.state = "done" if code == 0 else ("stopped" if code == 130 else "error")
            run.progress.stage = run.state
        except Exception as e:  # noqa: BLE001 - show any failure on the page rather than dying silently
            run.display.say(f"Import failed: {e}", time.monotonic())
            run.state = "error"
        with self.lock:
            run.closed = True
        run.finished = time.monotonic()

    def stop(self):
        if self.run and self.run.state == "running":
            self.run.stop.set()

    def status(self):
        run = self.run
        with self.lock:
            queue = [self.describe(a) for a in self.queue]
        out = {"state": run.state if run else "idle", "queue": queue, "can_start": self.can_start(),
               "messages": run.display.messages if run else [], "stats": [], "meter": None}
        if run:
            now = run.finished or time.monotonic()
            out["meter"] = run.progress.snapshot(now) if run.albums else None
            out["stats"] = [{"slug": s, "ok": ok, "skipped": sk, "failed": fl, "time": ib.fmt_dur(t)}
                            for s, ok, sk, fl, t in run.stats]
        return out


def create_app(importer, token):
    app = Flask(__name__)

    @app.before_request
    def check_token():
        supplied = request.args.get("t") or request.headers.get("X-Token") or request.cookies.get("t") or ""
        if not secrets.compare_digest(supplied, token):
            abort(403)

    def guarded(fn):
        """Run an Importer call, turning the errors a person can fix into a message for the page."""
        try:
            return jsonify(fn())
        except SystemExit as e:  # fatal config messages such as a bucket mismatch
            return jsonify(error=str(e)), 400
        except (ValueError, RuntimeError, OSError) as e:
            return jsonify(error=str(e)), 400

    @app.get("/")
    def page():
        resp = make_response((HERE / "import_ui.html").read_text())
        resp.set_cookie("t", token, httponly=True, samesite="Strict")
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.get("/api/browse")
    def browse():
        return guarded(lambda: importer.browse(request.args.get("path", "")))

    @app.get("/api/photos")
    def photos():
        return guarded(lambda: importer.photos(request.args.get("slug"), request.args.get("folder")))

    @app.get("/api/thumb")
    def thumb():
        try:
            path = importer.thumb(request.args.get("folder", ""), request.args.get("name", ""),
                                  request.args.get("w", 320, type=int))
        except (ValueError, OSError):
            abort(404)
        return send_file(path, mimetype="image/jpeg", max_age=3600)

    @app.post("/api/open")
    def open_folder():
        return guarded(lambda: importer.open_folder((request.get_json(silent=True) or {}).get("folder")))

    @app.post("/api/add")
    def add():
        data = request.get_json(silent=True) or {}
        return guarded(lambda: importer.add(data.get("folder", ""), data.get("slug"), data.get("title")))

    @app.post("/api/remove")
    def remove():
        return guarded(lambda: importer.remove((request.get_json(silent=True) or {}).get("slug", "")) or {"ok": True})

    @app.post("/api/exclude")
    def exclude():
        data = request.get_json(silent=True) or {}
        return guarded(lambda: importer.set_excluded(data.get("slug", ""), data.get("names")))

    @app.post("/api/clear")
    def clear():
        importer.clear_finished()
        return jsonify(ok=True)

    @app.post("/api/start")
    def start():
        return guarded(lambda: importer.start() or {"ok": True})

    @app.post("/api/stop")
    def stop():
        importer.stop()
        return jsonify(ok=True)

    @app.get("/api/status")
    def status():
        return jsonify(importer.status())

    return app


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--workers", type=int, default=max(1, min(6, (os.cpu_count() or 2) - 2)),
                    help="photos processed in parallel (default: up to 6; each needs ~300 MB RAM)")
    ap.add_argument("--start-dir", default="~/Pictures", help="where the folder picker starts")
    ap.add_argument("--log", default="import-batch.log")
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args(argv)

    token = secrets.token_urlsafe(24)
    port = args.port or free_port()
    start = Path(args.start_dir).expanduser()
    importer = Importer(args.workers, args.log, start if start.is_dir() else Path.home())
    url = f"http://127.0.0.1:{port}/?t={token}"
    print(f"Import page: {url}\nLeave this window open while importing. Ctrl-C to quit.", flush=True)
    if not args.no_browser:
        threading.Timer(1.0, webbrowser.open, args=(url,)).start()
    logging.getLogger("werkzeug").setLevel(logging.ERROR)  # the page polls for progress: don't log every request
    from flask import cli
    cli.show_server_banner = lambda *a, **k: None
    create_app(importer, token).run(host="127.0.0.1", port=port, threaded=True)


if __name__ == "__main__":
    main()
