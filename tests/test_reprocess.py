"""Re-processing photos that are already on the site: only the new files are made and uploaded, matched by content."""
import hashlib
import importlib.util
import io
import json
import threading
from concurrent.futures import ThreadPoolExecutor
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


# ---- the meter -------------------------------------------------------------------------------------------------------

class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def quiet_meter(albums=3, files=100, tty=False):
    clock = Clock()
    out = io.StringIO()
    return rb.Meter(albums, files, tty=tty, clock=clock, out=out), clock, out


def test_the_meter_works_out_speed_and_time_left_from_recent_progress():
    meter, clock, _ = quiet_meter(files=100)
    meter.start_album("a", 100)
    for _ in range(20):  # 20 files in 10 seconds: 2 a second
        clock.now += 0.5
        meter.advance("ok", 1000)
    assert abs(meter.rate(clock.now) - 2.0) < 0.01 and abs(meter.average(clock.now) - 2.0) < 0.01
    assert abs(meter.eta(clock.now) - 40.0) < 0.5  # 80 files to go at 2 a second
    clock.now += 100  # then a long quiet spell: "now" falls, the estimate follows it
    meter.advance("ok", 0)
    assert meter.rate(clock.now) < 0.5 and meter.eta(clock.now) > 100


def test_the_meter_shows_albums_files_percent_bytes_and_every_outcome():
    meter, clock, _ = quiet_meter(albums=3, files=200)
    meter.start_album("medals26-beginners", 100)
    for status, size in (("ok", 400_000), ("ok", 500_000), ("done", 0), ("unmatched", 0), ("error", 0)):
        clock.now += 1
        meter.advance(status, size)
    text = "\n".join(meter.lines(clock.now))
    assert "album 1/3" in text and "medals26-beginners" in text and "5/100" in text
    assert "files 5/200" in text and "  2%" in text
    assert "uploaded 900.0 KB" in text and "updated 2" in text and "already done 1" in text
    assert "not on the site 1" in text and "failed 1" in text and "left about" in text


def test_the_meter_has_no_estimate_before_anything_has_happened():
    meter, clock, _ = quiet_meter()
    assert meter.eta(clock.now) is None and "left about …" in meter.lines(clock.now)[2]


def test_without_a_terminal_the_meter_prints_a_status_line_every_thirty_seconds_and_when_an_album_starts():
    meter, clock, out = quiet_meter(tty=False)
    meter.start_album("a", 50)
    first = out.getvalue().count("\n")
    for _ in range(10):
        clock.now += 1
        meter.advance("ok")
    assert out.getvalue().count("\n") == first  # 10 seconds: nothing new
    clock.now += 30
    meter.advance("ok")
    assert out.getvalue().count("\n") == first + 1
    assert "album 1/3 a: files 11/100" in out.getvalue()
    assert "\x1b" not in out.getvalue()  # no terminal codes into a log file


def test_on_a_terminal_messages_scroll_above_a_block_that_is_redrawn():
    meter, _clock, out = quiet_meter(tty=True)
    meter.start_album("a", 50)
    meter.say("album a done")
    text = out.getvalue()
    assert "album a done" in text and "\x1b[4F\x1b[J" in text  # the 4-line block is erased before the message
    assert text.rindex("files 0/100") > text.index("album a done")  # and drawn again below it


# ---- asking the server -----------------------------------------------------------------------------------------------

def albums_named(*slugs):
    return [rb.ib.Album(slug, slug.upper(), Path("/nowhere")) for slug in slugs]


def test_the_server_is_asked_about_several_albums_at_once_and_progress_is_reported(monkeypatch):
    in_flight, peak, lock = [0], [0], threading.Lock()

    def fake_remote(args, stdin=None):
        with lock:
            in_flight[0] += 1
            peak[0] = max(peak[0], in_flight[0])
        threading.Event().wait(0.05)
        with lock:
            in_flight[0] -= 1
        return "warning line\n" + json.dumps({"exists": True, "photos": [], "slug": args[1]})

    monkeypatch.setattr(rb.ib, "remote_flask", fake_remote)
    seen = []
    states, errors = rb.ask_server(albums_named(*"abcdefgh"), workers=4, progress=lambda *a: seen.append(a))
    assert errors == {} and sorted(states) == list("abcdefgh") and all(states[s]["slug"] == s for s in states)
    assert peak[0] > 1  # more than one at a time
    assert [n for n, *_ in seen] == list(range(1, 9)) and seen[-1][1] == 8


def test_a_failed_question_is_retried_then_reported_with_the_others_still_answered(monkeypatch):
    calls = {}

    def fake_remote(args, stdin=None):
        slug = args[1]
        calls[slug] = calls.get(slug, 0) + 1
        if slug == "bad":
            raise RuntimeError("ssh: connection refused")
        if slug == "flaky" and calls[slug] == 1:
            raise RuntimeError("ssh dropped")
        return json.dumps({"exists": True, "photos": []})

    monkeypatch.setattr(rb.ib, "remote_flask", fake_remote)
    monkeypatch.setattr(rb.time, "sleep", lambda s: None)
    states, errors = rb.ask_server(albums_named("good", "flaky", "bad"))
    assert sorted(states) == ["flaky", "good"] and list(errors) == ["bad"] and "connection refused" in errors["bad"]
    assert calls == {"good": 1, "flaky": 2, "bad": 3}


# ---- an album, with the meter ---------------------------------------------------------------------------------------

def inline_pool(workers, initializer, initargs):
    return ThreadPoolExecutor(2)  # threads stand in for the worker processes in tests


def fake_album(tmp_path, n=4):
    folder = tmp_path / "f"
    folder.mkdir()
    for i in range(n):
        (folder / f"p{i}.jpg").write_bytes(make_jpeg((1000 + i, 800)))
    album = rb.ib.Album("a", "A", folder)
    rb.ib.scan(album)
    return album


def test_an_album_updates_the_server_and_the_meter_and_does_not_call_failures_missing(tmp_path, monkeypatch):
    album = fake_album(tmp_path)
    sha = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in album.folder.iterdir()}
    state = {"photos": [{"sha256": sha[n], "base_key": f"k/{n}", "variants": "400", "viewer_name": None} for n in sha if n != "p3.jpg"]  # p3 is not on the site
             + [{"sha256": "e" * 64, "base_key": "k/gone", "variants": "400", "viewer_name": None}]}  # one only on the site
    results = {
        "p0.jpg": {"status": "ok", "record": {"sha256": sha["p0.jpg"], "variants": "320,400", "viewer_name": "a_p0.jpg"}, "sent": 5000},
        "p1.jpg": {"status": "done"}, "p2.jpg": {"status": "error", "error": "EndpointConnectionError: dropped"},
        "p3.jpg": {"status": "unmatched"}}
    monkeypatch.setattr(rb, "work", lambda path: {"name": Path(path).name, **results[Path(path).name]})
    sent_to_server = []
    monkeypatch.setattr(rb, "send_updates", lambda slug, records: sent_to_server.append((slug, records)))
    meter, _, out = quiet_meter(albums=1, files=4)
    counts, sent, errors = rb.do_album(album, state, {}, 2, False, False, meter, make_pool=inline_pool)
    assert counts == {"ok": 1, "done": 1, "unmatched": 1, "error": 1} and sent == 5000
    assert errors == ["p2.jpg: EndpointConnectionError: dropped"]
    assert sent_to_server == [("a", [results["p0.jpg"]["record"]])]  # only the finished photo is recorded
    assert meter.files == 4 and meter.counts["error"] == 1 and meter.sent == 5000
    text = out.getvalue()
    line = next(line for line in text.splitlines() if line.startswith("a "))
    assert "1 updated" in line and "1 already done" in line and "1 not on the site" in line and "1 failed" in line
    assert "1 on the site but not in the folder" in line  # the photo that really is only on the site: not the failed one
    assert "FAILED p2.jpg: EndpointConnectionError: dropped" in text


def test_if_nothing_finishes_for_a_while_it_stops_with_a_clear_error_and_keeps_what_was_done(tmp_path, monkeypatch):
    album = fake_album(tmp_path, n=2)
    release = threading.Event()
    done_one = {"status": "ok", "record": {"sha256": "x", "variants": "320", "viewer_name": "a_p0.jpg"}, "sent": 10}

    def slow_work(path):
        if path.endswith("p0.jpg"):
            return {"name": "p0.jpg", **done_one}
        release.wait(5)  # a connection that never comes back
        return {"name": "p1.jpg", "status": "done"}

    monkeypatch.setattr(rb, "work", slow_work)
    monkeypatch.setattr(rb, "STALL_SECONDS", 0.3)
    recorded = []
    monkeypatch.setattr(rb, "send_updates", lambda slug, records: recorded.append(records))
    meter, _, _ = quiet_meter(albums=1, files=2)
    try:
        rb.do_album(album, {"photos": []}, {}, 2, False, False, meter, make_pool=inline_pool)
        raise AssertionError("it should have stopped")
    except rb.Stalled as e:
        assert "no photo finished" in str(e)
    finally:
        release.set()
    assert recorded == [[done_one["record"]]]  # the photo that finished is still recorded


def test_a_dry_run_reads_and_matches_but_uploads_nothing(tmp_path, monkeypatch):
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
    meter, _, out = quiet_meter(albums=1, files=2)
    counts, sent, errors = rb.do_album(album, state, {}, 2, False, True, meter)
    assert counts["ok"] == 1 and counts["unmatched"] == 1 and sent == 0 and not errors
    assert "1 not on the site" in out.getvalue() and meter.files == 2  # the meter followed the dry run too


def test_a_dry_run_says_what_it_would_do_and_counts_photos_that_already_have_their_jpeg_as_done(tmp_path):
    album = fake_album(tmp_path, n=2)
    sha = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in album.folder.iterdir()}
    state = {"photos": [{"sha256": sha["p0.jpg"], "base_key": "k0", "variants": "320,400", "viewer_name": "a_p0.jpg"},
                        {"sha256": sha["p1.jpg"], "base_key": "k1", "variants": "400", "viewer_name": None}]}
    meter, _, out = quiet_meter(albums=1, files=2)
    counts, _, _ = rb.do_album(album, state, {}, 2, False, True, meter)
    assert counts["done"] == 1 and counts["ok"] == 1
    assert "1 to update" in out.getvalue() and "1 already done" in out.getvalue() and "updated" not in out.getvalue().split("files")[1]


def test_without_a_terminal_a_log_gets_one_status_line_per_album_not_one_per_message():
    meter, _clock, out = quiet_meter(tty=False)
    meter.start_album("a", 5)
    before = out.getvalue().count("[")
    meter.say("a  5 files  5 updated")
    assert out.getvalue().count("[") == before  # the message is printed, no extra status line after it


def test_the_rerun_command_names_the_albums_that_need_it():
    assert rb.rerun_command(["medals-2024-senior", "neon-social"]).endswith("--only medals-2024-senior,neon-social")
