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
--dry-run reads and matches the files and reports, and uploads nothing. Run it in a real terminal.
"""
import argparse
import json
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import import_batch as ib  # (the list parser, folder scan, SSH helper and storage settings are shared)

_storage = _known = _slug = _force = None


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


def do_album(album, state, cfg, workers, force, dry_run):
    known = {p["sha256"]: p for p in state["photos"]}
    paths = [str(album.folder / n) for n in sorted(album.files)]
    t0 = time.monotonic()
    counts = {"ok": 0, "done": 0, "unmatched": 0, "error": 0}
    records, sent, errors = [], 0, []
    if dry_run:  # just read and match
        import hashlib
        for path in paths:
            counts["ok" if hashlib.sha256(Path(path).read_bytes()).hexdigest() in known else "unmatched"] += 1
    else:
        with ProcessPoolExecutor(workers, initializer=init_worker, initargs=(cfg, known, album.slug, force)) as pool:
            futures = [pool.submit(work, p) for p in paths]
            try:
                for n, fut in enumerate(as_completed(futures), 1):
                    r = fut.result()
                    counts[r["status"]] += 1
                    if r["status"] == "ok":
                        records.append(r["record"])
                        sent += r["sent"]
                    elif r["status"] == "error":
                        errors.append(f"{r['name']}: {r['error']}")
                    if n % 25 == 0 or n == len(paths):
                        print(f"  {album.slug}: {n}/{len(paths)} read, {counts['ok']} done", flush=True)
            except KeyboardInterrupt:
                for f in futures:
                    f.cancel()
                print("\nStopping: recording what is already uploaded…", flush=True)
        if records:
            send_updates(album.slug, records)
    on_site_only = len(known) - counts["ok"] - counts["done"]
    print(f"{album.slug:34} {len(paths):>5} files  {counts['ok']:>5} updated  {counts['done']:>5} already done  "
          f"{counts['unmatched']:>4} not on the site  {on_site_only:>4} on the site but not in the folder  "
          f"{sent / 1e6:>7.1f} MB  {time.monotonic() - t0:>5.0f}s", flush=True)
    for line in errors:
        print(f"    FAILED {line}", flush=True)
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
    print("Asking the live server which photos it has…", flush=True)
    states = {a.slug: ib.remote_flask(["album-photos", a.slug]) for a in albums}
    states = {slug: json.loads(out.splitlines()[-1]) for slug, out in states.items()}
    todo = [a for a in albums if states[a.slug]["exists"]]
    for a in albums:
        if not states[a.slug]["exists"]:
            print(f"  skipping {a.slug}: not on the site yet (import it with deploy/import_batch.py)")
    if not todo:
        sys.exit("Nothing to re-process.")
    cfg = ib.local_storage_config(states[todo[0].slug])
    total = sum(len(a.files) for a in todo)
    print(f"\n{len(todo)} albums, {total} photos. Into the LIVE site: bucket {cfg['bucket']} ({cfg['region']}), key prefix "
          f"{cfg['prefix'] or '(none)'}, database on {ib.HOST}. {args.workers} workers."
          + ("  DRY RUN: nothing is uploaded." if args.dry_run else ""))
    if not args.yes and not args.dry_run and input("Continue? [y/N] ").strip().lower() != "y":
        sys.exit("Cancelled.")
    t0 = time.monotonic()
    failed = 0
    sent = 0
    for a in todo:
        counts, s, _errors = do_album(a, states[a.slug], cfg, args.workers, args.force, args.dry_run)
        failed += counts["error"]
        sent += s
    print(f"\nAll done in {time.monotonic() - t0:.0f}s, {sent / 1e6:.1f} MB uploaded, {failed} failed.")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
