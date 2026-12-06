#!/usr/bin/env python3
"""Give photos that are already on the LIVE site their new files: a 320 px WebP (for the zoomed-out grid) and a viewer JPEG
(1600 px, quality 85, made from the ORIGINAL on this machine, named <album>_<photo>.jpg).

    uv run python deploy/reprocess_batch.py albums/all-albums.tsv [--only slug,slug] [--workers N] [--yes] [--dry-run] [--force]

For each album in the list it asks the live server which photos it has, reads the matching files here (matched by content, so
renamed or re-ordered files are fine), and uploads ONLY the new files. The originals and the existing 400/800/1600 WebPs are not
uploaded or changed, and the new files have new names, so nothing is overwritten and the live site works throughout. When an
album's files are up, the server's rows are updated (the album switches over at that moment). Safe to re-run: photos that already
have their viewer JPEG are skipped (--force redoes them). Albums that are not on the site yet are skipped: import those with
deploy/import_batch.py, which makes the new files too.

Needs the same things as deploy/import_batch.py: Spaces settings in .env and SSH to the droplet (UCT_HOST, UCT_KEY).
--dry-run reads and matches the files and reports, and uploads nothing. Run it in a real terminal for the live meter.
If nothing finishes for a few minutes (the network dropped, or the computer went to sleep) it stops with a clear message and
tells you the command to carry on: anything not yet recorded is simply redone.
"""
import argparse
import json
import os
import sys
import time
from collections import deque
from concurrent.futures import (
    FIRST_COMPLETED,
    ProcessPoolExecutor,
    ThreadPoolExecutor,
    as_completed,
    wait,
)
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import import_batch as ib  # (the list parser, folder scan, SSH helper, storage settings and number formatting are shared)

STALL_SECONDS = 240  # no photo finished for this long: stop with a clear message
QUERY_WORKERS = 4  # server questions asked at once
_storage = _known = _slug = _force = None


class Stalled(RuntimeError):
    pass


class Stopped(RuntimeError):
    pass


# ---- The live meter -----------------------------------------------------------------------------------------------------
class Meter:
    """Overall progress: albums, files read, speed, time left, bytes uploaded and how each file ended. On a terminal it keeps a
    block of lines redrawn at the bottom (messages scroll above it); otherwise it prints a status line every 30 seconds."""

    WINDOW = 30.0  # seconds of history behind the "now" speed

    def __init__(self, total_albums, total_files, tty=None, clock=time.monotonic, out=None):
        self.out = out or sys.stdout
        self.tty = self.out.isatty() if tty is None else tty
        self.clock = clock
        self.total_albums, self.total_files = total_albums, total_files
        self.t0 = clock()
        self.samples = deque([(self.t0, 0)])
        self.files = self.sent = 0
        self.counts = {"ok": 0, "done": 0, "unmatched": 0, "error": 0}
        self.album = ""
        self.album_n = self.album_files = self.album_read = 0
        self.height = 0
        self._last_draw = self._last_plain = 0.0

    def start_album(self, slug, files):
        self.album_n += 1
        self.album, self.album_files, self.album_read = slug, files, 0
        self.draw(force=True)

    def advance(self, status, sent=0):
        """One file has been read and dealt with (status: ok, done, unmatched or error)."""
        now = self.clock()
        self.files += 1
        self.album_read += 1
        self.sent += sent
        self.counts[status] += 1
        self.samples.append((now, self.files))
        while len(self.samples) > 2 and now - self.samples[0][0] > self.WINDOW:
            self.samples.popleft()
        self.draw()

    def rate(self, now):
        """Files a second over the last WINDOW seconds (what it is doing now)."""
        t, n = self.samples[0]
        return (self.files - n) / (now - t) if now - t > 0.5 else 0.0

    def average(self, now):
        return self.files / (now - self.t0) if now - self.t0 > 0.5 else 0.0

    def eta(self, now):
        speed = self.rate(now) or self.average(now)
        left = self.total_files - self.files
        return left / speed if speed > 0 else None

    def lines(self, now=None):
        now = self.clock() if now is None else now
        frac = self.files / self.total_files if self.total_files else 1.0
        afrac = self.album_read / self.album_files if self.album_files else 1.0
        eta = self.eta(now)
        c = self.counts
        return [
            f"album {self.album_n}/{self.total_albums}  {self.album:30} {ib.bar(afrac, 20)} {self.album_read}/{self.album_files}",
            f"files {self.files:,}/{self.total_files:,}  {ib.bar(frac, 28)} {100 * frac:3.0f}%",
            (f"speed now {self.rate(now):.1f}/s, average {self.average(now):.1f}/s   elapsed {ib.fmt_dur(now - self.t0)}   "
             f"left about {ib.fmt_dur(eta) if eta is not None else '…'}"),
            (f"uploaded {ib.fmt_bytes(self.sent)}   updated {c['ok']:,}   already done {c['done']:,}   "
             f"not on the site {c['unmatched']}   failed {c['error']}"),
        ]

    def status_line(self, now=None):
        now = self.clock() if now is None else now
        eta = self.eta(now)
        return (f"[{ib.fmt_dur(now - self.t0)}] album {self.album_n}/{self.total_albums} {self.album}: files {self.files:,}/"
                f"{self.total_files:,}, {self.rate(now):.1f}/s, left about {ib.fmt_dur(eta) if eta is not None else '…'}, "
                f"uploaded {ib.fmt_bytes(self.sent)}, failed {self.counts['error']}")

    def _erase(self):
        if self.tty and self.height:
            self.out.write(f"\x1b[{self.height}F\x1b[J")
            self.height = 0

    def draw(self, force=False):
        now = self.clock()
        if self.tty:
            if not force and now - self._last_draw < 0.25:
                return
            self._last_draw = now
            self._erase()
            try:
                width = os.get_terminal_size().columns - 1
            except OSError:
                width = 100
            lines = self.lines(now)
            self.out.write("\n".join(line[:width] for line in lines) + "\n")
            self.height = len(lines)
            self.out.flush()
        elif force or now - self._last_plain >= 30:
            self._last_plain = now
            print(self.status_line(now), file=self.out, flush=True)

    def say(self, message):
        """Print a line above the meter."""
        self._erase()
        print(message, file=self.out, flush=True)
        if self.tty:
            self.draw(force=True)

    def close(self):
        self._erase()


# ---- Asking the server ----------------------------------------------------------------------------------------------------
def query_one(slug, tries=3):
    last = None
    for attempt in range(tries):
        try:
            return json.loads(ib.remote_flask(["album-photos", slug]).splitlines()[-1])
        except (RuntimeError, ValueError, IndexError) as e:
            last = e
            if attempt < tries - 1:
                time.sleep(2)
    raise last


def ask_server(albums, workers=QUERY_WORKERS, progress=None):
    """What the live server holds for each album: ({slug: state}, {slug: error}). Asks several albums at once."""
    states, errors = {}, {}
    with ThreadPoolExecutor(workers) as pool:
        futures = {pool.submit(query_one, a.slug): a for a in albums}
        for n, fut in enumerate(as_completed(futures), 1):
            slug = futures[fut].slug
            try:
                states[slug] = fut.result()
            except Exception as e:  # noqa: BLE001 - collect, then report them all together
                errors[slug] = f"{type(e).__name__}: {e}"
            if progress:
                progress(n, len(albums), slug, len(errors))
    return states, errors


def query_progress(t0, tty):
    last = [0.0]

    def show(n, total, slug, failures):
        now = time.monotonic()
        if not tty and n % 10 and n != total:
            return
        if tty and now - last[0] < 0.1 and n != total:
            return
        last[0] = now
        elapsed = now - t0
        left = ib.fmt_dur(elapsed / n * (total - n)) if n else "…"
        line = (f"asking the server  {ib.bar(n / total, 24)} {n}/{total} albums  last: {slug:28} "
                f"{elapsed:.0f}s, left about {left}" + (f", {failures} failed" if failures else ""))
        print(("\r\x1b[K" + line) if tty else line, end="" if tty else "\n", flush=True)
        if tty and n == total:
            print()
    return show


# ---- Worker processes -----------------------------------------------------------------------------------------------------
def init_worker(cfg, known, slug, force):
    global _storage, _known, _slug, _force
    import signal
    ib.init_worker(cfg)  # a storage client for this process; also leaves Ctrl-C to the main process
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    _storage, _known, _slug, _force = ib._storage, known, slug, force


def work(path):
    """Read one file here, match it to the site's row, and upload its new files. Never raises."""
    from app.reprocess import reprocess_photo
    name = Path(path).name
    try:
        out = reprocess_photo(_storage, _known, _slug, name, Path(path).read_bytes(), _force)
    except Exception as e:  # noqa: BLE001 - report this photo and carry on
        return {"name": name, "status": "error", "error": f"{type(e).__name__}: {e}"}
    return {"name": name, **out}


def make_process_pool(workers, initializer, initargs):
    return ProcessPoolExecutor(workers, initializer=initializer, initargs=initargs)


def send_updates(slug, records):
    """Tell the server about finished photos, in small batches, retrying a few times."""
    for i in range(0, len(records), ib.BATCH):
        payload = "".join(json.dumps(r) + "\n" for r in records[i:i + ib.BATCH])
        for attempt in range(3):
            try:
                ib.remote_flask(["update-photos", "--album", slug], payload)
                break
            except RuntimeError as e:
                if attempt == 2:
                    raise
                print(f"  could not update the server ({e}); trying again", flush=True)
                time.sleep(3)


def rerun_command(slugs):
    return ("UCT_KEY=<your key> uv run python deploy/reprocess_batch.py albums/all-albums.tsv --only " + ",".join(slugs))


def do_album(album, state, cfg, workers, force, dry_run, meter, make_pool=make_process_pool):
    known = {p["sha256"]: p for p in state["photos"]}
    paths = [str(album.folder / n) for n in sorted(album.files)]
    t0 = time.monotonic()
    counts = {"ok": 0, "done": 0, "unmatched": 0, "error": 0}
    records, sent, errors = [], 0, []
    meter.start_album(album.slug, len(paths))

    def count(status, size=0):
        counts[status] += 1
        meter.advance(status, size)

    interrupted = stalled = None
    if dry_run:  # just read and match
        import hashlib
        for path in paths:
            row = known.get(hashlib.sha256(Path(path).read_bytes()).hexdigest())
            count("unmatched" if row is None else "done" if row["viewer_name"] and not force else "ok")
    else:
        pool = make_pool(workers, init_worker, (cfg, known, album.slug, force))
        pending = {pool.submit(work, p) for p in paths}
        try:
            while pending:
                finished, pending = wait(pending, timeout=STALL_SECONDS, return_when=FIRST_COMPLETED)
                if not finished:
                    stalled = f"no photo finished for {STALL_SECONDS / 60:g} minutes"
                    break
                for fut in finished:
                    r = fut.result()
                    if r["status"] == "ok":
                        records.append(r["record"])
                        sent += r["sent"]
                    elif r["status"] == "error":
                        errors.append(f"{r['name']}: {r['error']}")
                    count(r["status"], r.get("sent", 0))
        except KeyboardInterrupt:
            interrupted = True
        finally:
            for f in pending:
                f.cancel()
            pool.shutdown(wait=not stalled, cancel_futures=True)
        if records:
            meter.say(f"  recording {len(records)} photos of {album.slug} on the server…")
            send_updates(album.slug, records)
    on_site_only = len(known) - counts["ok"] - counts["done"] - counts["error"]  # failed photos are not "missing"
    verb = "to update" if dry_run else "updated"
    meter.say(f"{album.slug:34} {len(paths):>5} files  {counts['ok']:>5} {verb}  {counts['done']:>5} already done  "
              f"{counts['unmatched']:>4} not on the site  {on_site_only:>4} on the site but not in the folder  "
              f"{counts['error']:>4} failed  {sent / 1e6:>7.1f} MB  {time.monotonic() - t0:>5.0f}s")
    for line in errors:
        meter.say(f"    FAILED {line}")
    if interrupted:
        raise Stopped("stopped by you")
    if stalled:
        raise Stalled(stalled)
    return counts, sent, errors


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("list", type=Path)
    ap.add_argument("--only", help="comma-separated slugs (default: all in the list)")
    ap.add_argument("--workers", type=int, default=max(1, min(6, (os.cpu_count() or 2) - 2)))
    ap.add_argument("--yes", action="store_true", help="don't ask for confirmation")
    ap.add_argument("--dry-run", action="store_true", help="read and match the files, upload nothing")
    ap.add_argument("--force", action="store_true", help="redo photos that already have their viewer JPEG")
    args = ap.parse_args(argv)

    albums = ib.parse_list(args.list.read_text())
    if args.only:
        wanted = set(args.only.split(","))
        albums = [a for a in albums if a.slug in wanted]
    if not albums:
        sys.exit("No albums to re-process.")
    for a in albums:
        ib.scan(a)
    tty = sys.stdout.isatty()
    t_ask = time.monotonic()
    print(f"Asking the live server which photos it has ({len(albums)} albums, {QUERY_WORKERS} at a time)…", flush=True)
    states, query_errors = ask_server(albums, progress=query_progress(t_ask, tty))
    if query_errors:
        print("\nCould not ask the server about:", file=sys.stderr)
        for slug, err in query_errors.items():
            print(f"  {slug}: {err[:200]}", file=sys.stderr)
        sys.exit("Check your connection and your SSH key (UCT_KEY), then run it again. Nothing was changed.")
    todo = [a for a in albums if states[a.slug]["exists"]]
    for a in albums:
        if not states[a.slug]["exists"]:
            print(f"  skipping {a.slug}: not on the site yet (import it with deploy/import_batch.py)")
    if not todo:
        sys.exit("Nothing to re-process.")

    print(f"\n{'album':34} {'files here':>10} {'on the site':>12} {'have the JPEG':>14} {'still to do':>12}")
    for a in todo:
        photos = states[a.slug]["photos"]
        have = sum(1 for p in photos if p["viewer_name"])
        print(f"{a.slug:34} {len(a.files):>10} {len(photos):>12} {have:>14} {len(photos) - have:>12}")
    total_files = sum(len(a.files) for a in todo)
    cfg = ib.local_storage_config(states[todo[0].slug])
    print(f"\n{len(todo)} albums, {total_files} files to read. Into the LIVE site: bucket {cfg['bucket']} ({cfg['region']}), key "
          f"prefix {cfg['prefix'] or '(none)'}, database on {ib.HOST}. {args.workers} workers."
          + ("  DRY RUN: nothing is uploaded." if args.dry_run else ""))
    if not args.yes and not args.dry_run and input("Continue? [y/N] ").strip().lower() != "y":
        sys.exit("Cancelled.")

    meter = Meter(len(todo), total_files)
    failed_albums, failed, sent = [], 0, 0
    try:
        for a in todo:
            counts, s, _errors = do_album(a, states[a.slug], cfg, args.workers, args.force, args.dry_run, meter)
            sent += s
            failed += counts["error"]
            if counts["error"]:
                failed_albums.append(a.slug)
    except Stopped:
        meter.close()
        sys.exit("\nStopped. What was already uploaded and recorded stays; run the same command again to carry on.")
    except Stalled as e:
        meter.close()
        print(f"\nSTOPPED: {e}. The network may have dropped or the computer slept. Photos already recorded are kept; "
              f"carry on with the remaining albums by running the same command again (finished photos are skipped).", flush=True)
        os._exit(1)  # workers may be stuck on a dead connection: don't wait for them
    meter.close()
    print(f"\nAll done in {ib.fmt_dur(time.monotonic() - meter.t0)}, {sent / 1e6:.1f} MB uploaded, {failed} failed.")
    if failed_albums:
        print("Some photos failed. Run those albums again (finished photos are skipped):\n  " + rerun_command(failed_albums))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
