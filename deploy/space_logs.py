#!/usr/bin/env python3
"""Switch on the Space's CDN access logs and read them: which photos are opened, and roughly how far down albums people scroll.

    SPACES_ADMIN_KEY=... SPACES_ADMIN_SECRET=... uv run python deploy/space_logs.py enable --logs-bucket NAME [--expire-days 14]
    SPACES_ADMIN_KEY=... SPACES_ADMIN_SECRET=... uv run python deploy/space_logs.py report --logs-bucket NAME [--days 7]
    ... status | disable

Needs a FULL-ACCESS Spaces key (a limited key cannot configure logs), given as the two environment variables above for this one
command: do not put it in .env. The logs go to a bucket (a separate Space is simplest); the content bucket and region come from .env
(SPACES_BUCKET, SPACES_REGION). DigitalOcean writes the logs about an hour after the requests, in the Amazon CloudFront format for
the CDN. Visitor addresses are in those logs, so `enable --expire-days` sets them to be deleted, and `report` only ever holds them in
memory, masked to the first three parts (IPv4) like Caddy's own log, and prints no address at all.

What the numbers mean (they are rough, which is why the app also counts anonymously itself, see app/stats.py):
- "opens" counts requests for a photo's viewer JPEG. The viewer also loads the next and previous photo ahead of time, and the download
  button fetches the same file, so it runs a little high; a photo the browser already has cached makes no request at all.
- "thumbnails per visit" counts the distinct grid thumbnails a visitor's browser loaded. They load only as photos come near the screen, so
  it follows how far down they scrolled. A visit is one address (masked) and browser with less than 30 minutes between requests.
"""
import argparse
import gzip
import os
import re
import statistics
import sys
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path

VISIT_GAP = timedelta(minutes=30)
PATH = re.compile(r"(?:^|/)albums/([^/]+)/([^/]+)/([^/]+)$")
THUMB = re.compile(r"^(?:320|400)\.webp$")
BOT = re.compile(r"bot|crawl|spider|slurp|preview|monitor|curl|python-requests", re.IGNORECASE)
GOOD = {"200", "206", "304"}


def mask_ip(ip):
    """Keep only the first three parts of an IPv4 address (and the first three groups of an IPv6 one)."""
    if ":" in ip:
        return ":".join(ip.split(":")[:3])
    return ".".join(ip.split(".")[:3])


def parse(text):
    """The requests in one CloudFront-format log file, as dicts, using the file's own `#Fields:` line for the columns. Lines that do
    not fit (a header, a short line) are skipped."""
    fields = None
    for line in text.splitlines():
        if line.startswith("#Fields:"):
            fields = line[len("#Fields:"):].split()
        elif line and not line.startswith("#") and fields:
            parts = line.split("\t")
            if len(parts) >= len(fields):
                yield dict(zip(fields, parts, strict=False))


def summarise(records):
    """(opens, visits): opens = Counter of (album, viewer file) -> requests; visits = {album: [distinct thumbnails per visit]}."""
    opens = Counter()
    seen = defaultdict(list)  # (masked ip, browser) -> [(time, album, thumbnail key)]
    for r in records:
        if r.get("sc-status") not in GOOD or BOT.search(r.get("cs(User-Agent)", "")):
            continue
        m = PATH.search(r.get("cs-uri-stem", ""))
        if not m:
            continue
        album, base, name = m.groups()
        when = datetime.strptime(f"{r['date']} {r['time']}", "%Y-%m-%d %H:%M:%S")
        if name.lower().endswith((".jpg", ".jpeg")) and not name.startswith("original."):
            opens[(album, name)] += 1
        elif THUMB.match(name):
            seen[(mask_ip(r.get("c-ip", "")), r.get("cs(User-Agent)", ""))].append((when, album, base))
    visits = defaultdict(list)
    for hits in seen.values():
        hits.sort()
        visit, last = defaultdict(set), None
        for when, album, base in hits:
            if last and when - last > VISIT_GAP:
                for a, bases in visit.items():
                    visits[a].append(len(bases))
                visit = defaultdict(set)
            visit[album].add(base)
            last = when
        for a, bases in visit.items():
            visits[a].append(len(bases))
    return opens, visits


def report(opens, visits, days, files, lines, top=30):
    out = [f"Last {days} days: {files} log files, {lines} requests read."]
    out.append("\nMost opened photos (requests for the viewer JPEG; a little high, see the notes at the top of this script):")
    for (album, name), n in opens.most_common(top):
        out.append(f"  {n:5d}  {album}  {name}")
    if not opens:
        out.append("  none")
    out.append("\nAlbums: visits, and the distinct thumbnails a visit loaded (which follows how far down they scrolled):")
    out.append(f"  {'album':32s} {'visits':>6s} {'median':>7s} {'most':>6s}")
    for album, counts in sorted(visits.items(), key=lambda kv: -len(kv[1])):
        out.append(f"  {album:32s} {len(counts):6d} {statistics.median(counts):7.0f} {max(counts):6d}")
    if not visits:
        out.append("  none")
    return "\n".join(out)


# ---- talking to the Space ------------------------------------------------------------------------------------------------------------

def client():
    import boto3
    key, secret = os.environ.get("SPACES_ADMIN_KEY"), os.environ.get("SPACES_ADMIN_SECRET")
    if not key or not secret:
        sys.exit("Set SPACES_ADMIN_KEY and SPACES_ADMIN_SECRET (a full-access Spaces key) for this command.")
    region = os.environ.get("SPACES_REGION") or sys.exit("SPACES_REGION is not set (it is in .env).")
    return boto3.client("s3", region_name=region, endpoint_url=f"https://{region}.digitaloceanspaces.com",
                        aws_access_key_id=key, aws_secret_access_key=secret)


def read_logs(s3, bucket, prefix, since):
    """The text of every log file under prefix modified since `since`."""
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix):
        for obj in page.get("Contents", []):
            if obj["LastModified"] >= since:
                body = s3.get_object(Bucket=bucket, Key=obj["Key"])["Body"].read()
                yield gzip.decompress(body).decode("utf-8", "replace") if body[:2] == b"\x1f\x8b" else body.decode("utf-8", "replace")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("command", choices=["status", "enable", "disable", "report"])
    ap.add_argument("--logs-bucket", help="the bucket (Space) the logs are written to")
    ap.add_argument("--prefix", default="cdn-logs/", help="folder in that bucket (default cdn-logs/)")
    ap.add_argument("--expire-days", type=int, help="enable: delete log files this many days after they are written")
    ap.add_argument("--days", type=int, default=7, help="report: how many days back (default 7)")
    args = ap.parse_args(argv)
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parent.parent / ".env")
    content = os.environ.get("SPACES_BUCKET") or sys.exit("SPACES_BUCKET is not set (it is in .env).")
    s3 = client()
    if args.command == "status":
        print(s3.get_bucket_logging(Bucket=content).get("LoggingEnabled") or "Logging is OFF for this Space.")
    elif args.command == "disable":
        s3.put_bucket_logging(Bucket=content, BucketLoggingStatus={})
        print("Logging is now off.")
    elif args.command == "enable":
        if not args.logs_bucket:
            sys.exit("--logs-bucket is required.")
        s3.put_bucket_logging(Bucket=content, BucketLoggingStatus={"LoggingEnabled": {
            "TargetBucket": args.logs_bucket, "TargetPrefix": args.prefix}})
        print(f"Logging is on: {content} -> {args.logs_bucket}/{args.prefix} (files appear about an hour after the requests).")
        if args.expire_days:
            s3.put_bucket_lifecycle_configuration(Bucket=args.logs_bucket, LifecycleConfiguration={"Rules": [{
                "ID": "expire-access-logs", "Status": "Enabled", "Filter": {"Prefix": args.prefix},
                "Expiration": {"Days": args.expire_days}}]})
            print(f"Log files will be deleted {args.expire_days} days after they are written.")
        else:
            print("Log files hold visitor addresses and are NOT set to expire: re-run with --expire-days 14, or delete them yourself.")
    else:
        if not args.logs_bucket:
            sys.exit("--logs-bucket is required.")
        since = datetime.now(UTC) - timedelta(days=args.days)
        files = lines = 0
        records = []
        for text in read_logs(s3, args.logs_bucket, args.prefix, since):
            files += 1
            for rec in parse(text):
                lines += 1
                records.append(rec)
        print(report(*summarise(records), args.days, files, lines))


if __name__ == "__main__":
    main()
