"""Re-processing photos that are already on the site: only the new files are made and uploaded, matched by content."""
import hashlib
import importlib.util
import io
import json
from pathlib import Path

from fakes import FakeClient
from PIL import Image
from test_images import make_jpeg
from test_importer import setup

from app.importer import import_folder
from app.reprocess import reprocess_photo
from app.storage import Storage

spec = importlib.util.spec_from_file_location(
    "reprocess_batch", Path(__file__).resolve().parent.parent / "deploy" / "reprocess_batch.py")
rb = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rb)


def old_row(data, base_key="albums/a/p-abc", variants="400,800,1600", viewer_name=None):
    sha = hashlib.sha256(data).hexdigest()
    return sha, {sha: {"sha256": sha, "base_key": base_key, "variants": variants, "viewer_name": viewer_name}}


def fresh():
    client = FakeClient()
    return client, Storage(client, "b", "https://cdn.example")


def test_only_the_320_webp_and_the_viewer_jpeg_are_uploaded_with_the_right_names_and_headers():
    data = make_jpeg((3000, 2000))
    sha, known = old_row(data)
    client, storage = fresh()
    out = reprocess_photo(storage, known, "medals26", "11-20-22_IMG_1.jpg", data)
    assert out["status"] == "ok"
    assert set(client.objects) == {"albums/a/p-abc/320.webp", "albums/a/p-abc/medals26_11-20-22_IMG_1.jpg"}  # nothing else
    jpeg = client.objects["albums/a/p-abc/medals26_11-20-22_IMG_1.jpg"]
    assert jpeg["ContentType"] == "image/jpeg"
    assert jpeg["ContentDisposition"].startswith('attachment; filename="medals26_11-20-22_IMG_1.jpg"')
    assert Image.open(io.BytesIO(jpeg["Body"])).size == (1600, 1067)
    assert Image.open(io.BytesIO(client.objects["albums/a/p-abc/320.webp"]["Body"])).size == (320, 213)
    assert out["record"] == {"sha256": sha, "variants": "320,400,800,1600", "viewer_name": "medals26_11-20-22_IMG_1.jpg"}
    assert out["sent"] == sum(len(o["Body"]) for o in client.objects.values())


def test_a_photo_too_small_for_320_gets_only_the_jpeg():
    data = make_jpeg((300, 200))
    _, known = old_row(data, variants="300")
    client, storage = fresh()
    out = reprocess_photo(storage, known, "a", "tiny.jpg", data)
    assert set(client.objects) == {"albums/a/p-abc/a_tiny.jpg"} and out["record"]["variants"] == "300"


def test_a_photo_that_already_has_its_jpeg_is_skipped_unless_forced():
    data = make_jpeg((3000, 2000))
    _, known = old_row(data, variants="320,400,800,1600", viewer_name="a_p.jpg")
    client, storage = fresh()
    assert reprocess_photo(storage, known, "a", "p.jpg", data)["status"] == "done" and client.objects == {}
    assert reprocess_photo(storage, known, "a", "p.jpg", data, force=True)["status"] == "ok" and client.objects


def test_a_file_that_is_not_on_the_site_is_reported_not_uploaded():
    client, storage = fresh()
    out = reprocess_photo(storage, {}, "a", "p.jpg", make_jpeg((3000, 2000)))
    assert out["status"] == "unmatched" and client.objects == {}


def test_a_renamed_file_still_matches_by_content():
    data = make_jpeg((3000, 2000))
    _, known = old_row(data)
    client, storage = fresh()
    out = reprocess_photo(storage, known, "a", "completely-different-name.jpg", data)
    assert out["status"] == "ok" and "albums/a/p-abc/a_completely-different-name.jpg" in client.objects  # the folder is the old one


def test_the_whole_flow_on_a_photo_imported_before_the_viewer_jpeg_existed(app, tmp_path):
    folder, client, storage, conn = setup(app, tmp_path)
    import_folder(conn, storage, folder, "o-week", "O-Week")
    # make the album look like it did before: no viewer JPEG, no 320 px file
    conn.execute("UPDATE photos SET viewer_name = NULL, variants = '400,800'")
    conn.commit()
    for key in [k for k in client.objects if k.endswith(("320.webp", ".jpg")) and "original" not in k]:
        del client.objects[key]
    before = set(client.objects)
    state = json.loads(app.test_cli_runner().invoke(args=["album-photos", "o-week"]).output)
    known = {p["sha256"]: p for p in state["photos"]}
    records = []
    for path in sorted(folder.glob("p*.jpg")):
        out = reprocess_photo(storage, known, "o-week", path.name, path.read_bytes())
        assert out["status"] == "ok"
        records.append(out["record"])
    new = set(client.objects) - before
    assert len(new) == 4 and sum(k.endswith("320.webp") for k in new) == 2 and sum(k.endswith(".jpg") for k in new) == 2
    result = app.test_cli_runner().invoke(args=["update-photos", "--album", "o-week"], input="\n".join(map(json.dumps, records)))
    assert "updated 2, not found 0" in result.output
    rows = conn.execute("SELECT variants, viewer_name FROM photos ORDER BY id").fetchall()
    assert [r["variants"] for r in rows] == ["320,400,800", "320,400,800"]
    assert [r["viewer_name"] for r in rows] == ["o-week_p0.jpg", "o-week_p1.jpg"]
    assert before <= set(client.objects)  # every old file, the originals included, is still there
    # and running it again does nothing
    state = json.loads(app.test_cli_runner().invoke(args=["album-photos", "o-week"]).output)
    known = {p["sha256"]: p for p in state["photos"]}
    assert [reprocess_photo(storage, known, "o-week", p.name, p.read_bytes())["status"]
            for p in sorted(folder.glob("p*.jpg"))] == ["done", "done"]


# ---- the batch script's own pieces ----------------------------------------------------------------------------------

def test_work_reports_a_bad_file_instead_of_raising(tmp_path):
    _client, storage = fresh()
    rb._storage, rb._known, rb._slug, rb._force = storage, {}, "a", False
    bad = tmp_path / "bad.jpg"
    bad.write_bytes(b"not an image")
    assert rb.work(str(bad))["status"] == "unmatched"  # not on the site: never even decoded
    data = make_jpeg((1000, 800))
    sha, known = old_row(data)
    rb._known = known
    bad.write_bytes(data)
    assert rb.work(str(bad))["status"] == "ok"
    # a photo that matches but cannot be decoded
    known[sha]["viewer_name"] = None
    rb._known = {hashlib.sha256(b"corrupt").hexdigest(): known[sha]}
    bad.write_bytes(b"corrupt")
    out = rb.work(str(bad))
    assert out["status"] == "error" and "cannot read image" in out["error"]


def test_updates_are_sent_in_batches_with_retries(monkeypatch):
    calls = []

    def fake_remote(args, stdin=None):
        calls.append((args, stdin))
        if len(calls) == 1:
            raise RuntimeError("ssh dropped")

    monkeypatch.setattr(rb.ib, "remote_flask", fake_remote)
    monkeypatch.setattr(rb.time, "sleep", lambda s: None)
    records = [{"sha256": str(i), "variants": "320", "viewer_name": f"a_{i}.jpg"} for i in range(rb.ib.BATCH + 5)]
    rb.send_updates("a", records)
    assert len(calls) == 3  # the first try failed and was repeated, then the second batch
    assert calls[1][0] == ["update-photos", "--album", "a"]
    assert len(calls[1][1].splitlines()) == rb.ib.BATCH and len(calls[2][1].splitlines()) == 5


def test_a_dry_run_reads_and_matches_but_uploads_nothing(tmp_path, capsys, monkeypatch):
    folder = tmp_path / "f"
    folder.mkdir()
    data = make_jpeg((1000, 800))
    (folder / "one.jpg").write_bytes(data)
    (folder / "two.jpg").write_bytes(make_jpeg((900, 700)))
    album = rb.ib.Album("a", "A", folder)
    rb.ib.scan(album)
    _, known = old_row(data)
    sha = next(iter(known))
    state = {"photos": [{"sha256": sha, "base_key": "k", "variants": "400", "viewer_name": None},
                        {"sha256": "f" * 64, "base_key": "k2", "variants": "400", "viewer_name": None}]}
    monkeypatch.setattr(rb.ib, "remote_flask", lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not talk to the server")))
    counts, sent, errors = rb.do_album(album, state, {}, 2, False, dry_run=True)
    assert counts["ok"] == 1 and counts["unmatched"] == 1 and sent == 0 and not errors
    assert "1 not on the site" in capsys.readouterr().out
