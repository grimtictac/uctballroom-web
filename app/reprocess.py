"""Re-process a photo that is already on the site: make only the NEW files from the original on disk (the 320 px WebP and the
viewer JPEG) and say what the photo's database row should become. Nothing is overwritten (the new files have new names) and
the original and the existing sizes are not touched. Used by deploy/reprocess_batch.py; kept here so it can be tested.
"""
import hashlib

from .images import process
from .importer import upload_viewer, viewer_name


def reprocess_photo(storage, known, slug, filename, data, force=False):
    """`known` maps a content fingerprint (sha256) to the photo's database row ({base_key, variants, viewer_name}).

    Returns {"status": "unmatched"}: the file is not on the site; {"status": "done"}: it already has its viewer JPEG; or
    {"status": "ok", "record": {sha256, variants, viewer_name}, "sent": bytes uploaded}."""
    sha = hashlib.sha256(data).hexdigest()
    row = known.get(sha)
    if row is None:
        return {"status": "unmatched", "sha256": sha}
    if row["viewer_name"] and not force:
        return {"status": "done", "sha256": sha}
    p = process(data, sizes=(320,), viewer=True)
    base_key = row["base_key"]
    sent = 0
    for width, blob in p.variants.items():
        storage.upload(f"{base_key}/{width}.webp", blob, "image/webp")
        sent += len(blob)
    name = viewer_name(slug, filename, sha)
    sent += upload_viewer(storage, base_key, name, p.viewer)
    sizes = sorted({int(w) for w in str(row["variants"]).split(",") if w} | set(p.variants))
    return {"status": "ok", "sent": sent,
            "record": {"sha256": sha, "variants": ",".join(map(str, sizes)), "viewer_name": name}}
