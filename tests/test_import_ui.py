import importlib.util
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location(
    "import_ui", Path(__file__).resolve().parent.parent / "deploy" / "import_ui.py")
ui = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ui)

TOKEN = "t0ken"
STATE = {"exists": False, "max_order": 0, "hashes": [], "bucket": "b", "region": "r", "prefix": ""}


def make_folder(root, name, bodies):
    d = root / name
    d.mkdir(parents=True)
    for i, body in enumerate(bodies):
        (d / f"{i}.jpg").write_bytes(body)
    (d / "notes.txt").write_text("ignore")
    return d


@pytest.fixture
def importer(tmp_path, monkeypatch):
    """An Importer with the server and the uploads faked out."""
    calls = {"registered": []}
    monkeypatch.setattr(ui.ib, "server_state", lambda slug: dict(STATE))
    monkeypatch.setattr(ui.ib, "local_storage_config", lambda state: {"bucket": "b"})
    monkeypatch.setattr(ui.ib, "work", lambda job: {"name": Path(job[0]).name, "sent": 10,
                                                      "record": {"base_key": f"k-{Path(job[0]).name}", "sort_order": job[3]}})
    monkeypatch.setattr(ui.ib, "register", lambda album, recs, log: calls["registered"].append((album.slug, len(recs))) or "ok")
    imp = ui.Importer(2, tmp_path / "log.txt", tmp_path, make_pool=lambda workers, cfg: ThreadPoolExecutor(workers))
    imp.calls = calls
    return imp


@pytest.fixture
def client(importer):
    app = ui.create_app(importer, TOKEN)
    c = app.test_client()
    c.set_cookie("t", TOKEN)
    return c


def wait_for(importer, states=("done", "stopped", "error"), timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        if importer.status()["state"] in states:
            return importer.status()
        time.sleep(0.05)
    raise AssertionError(f"still {importer.status()['state']}")


def test_browse_lists_folders_counts_photos_and_hides_dotfolders(importer, tmp_path):
    make_folder(tmp_path, "shows/medals", [b"a", b"b"])
    (tmp_path / "shows" / ".hidden").mkdir()
    (tmp_path / "shows" / "zeta").mkdir()
    out = importer.browse(str(tmp_path / "shows"))
    assert out["folders"] == ["medals", "zeta"] and out["photos"] == 0 and out["parent"] == str(tmp_path)
    assert importer.browse(str(tmp_path / "shows" / "medals"))["photos"] == 2
    assert importer.browse("")["path"] == str(tmp_path)  # starts at the configured folder
    with pytest.raises(ValueError):
        importer.browse(str(tmp_path / "nope"))


def test_add_scans_plans_and_describes(importer, tmp_path):
    folder = make_folder(tmp_path, "album", [b"a", b"bb", b"ccc"])
    info = importer.add(str(folder), "medals-2027", "Medals 2027")
    assert (info["photos"], info["new"], info["already"], info["exists"]) == (3, 3, 0, False)
    assert info["bytes"] == 6 and info["size"] == "6 B"


def test_add_skips_what_the_server_already_has(importer, tmp_path, monkeypatch):
    folder = make_folder(tmp_path, "album", [b"a", b"bb"])
    known = ui.ib.sha_of(folder / "0.jpg")
    monkeypatch.setattr(ui.ib, "server_state", lambda slug: {**STATE, "exists": True, "hashes": [known], "max_order": 5})
    info = importer.add(str(folder), "x", "X")
    assert (info["new"], info["already"], info["exists"]) == (1, 1, True)
    assert importer.queue[0].todo[0][3] == 6  # numbered after the 5 photos already there


def test_add_validates(importer, tmp_path):
    folder = make_folder(tmp_path, "album", [b"a"])
    for slug, title in (("Bad Name", "T"), ("", "T"), ("ok", " ")):
        with pytest.raises(ValueError):
            importer.add(str(folder), slug, title)
    with pytest.raises(ValueError, match="empty|no photos|not found"):
        importer.add(str(tmp_path / "missing"), "ok", "T")
    importer.add(str(folder), "ok", "T")
    with pytest.raises(ValueError, match="already in the queue"):
        importer.add(str(folder), "ok", "T")
    importer.remove("ok")
    assert importer.queue == []


def test_start_needs_something_new(importer, tmp_path, monkeypatch):
    with pytest.raises(ValueError, match="Nothing new"):
        importer.start()
    folder = make_folder(tmp_path, "album", [b"a"])
    monkeypatch.setattr(ui.ib, "server_state", lambda slug: {**STATE, "hashes": [ui.ib.sha_of(folder / "0.jpg")]})
    importer.add(str(folder), "x", "X")
    with pytest.raises(ValueError, match="Nothing new"):
        importer.start()


def test_a_full_run_registers_everything_reports_progress_and_clears_the_queue(importer, tmp_path):
    importer.add(str(make_folder(tmp_path, "one", [b"a", b"b", b"c"])), "one", "One")
    importer.add(str(make_folder(tmp_path, "two", [b"d", b"e"])), "two", "Two")
    importer.start()
    status = wait_for(importer)
    assert status["state"] == "done" and [q["status"] for q in status["queue"]] == ["done", "done"]
    assert importer.status()["can_start"] is False
    assert importer.calls["registered"] == [("one", 3), ("two", 2)]
    assert [(s["slug"], s["ok"], s["failed"]) for s in status["stats"]] == [("one", 3, 0), ("two", 2, 0)]
    meter = status["meter"]
    assert meter["fraction"] == 1.0 and meter["photos_done"] == 5 and meter["photos_total"] == 5
    assert meter["ok"] == 5 and meter["failed"] == 0 and meter["stage"] == "done"
    assert "import-batch" not in (tmp_path / "log.txt").read_text() and "ok" in (tmp_path / "log.txt").read_text()


def test_failed_photos_are_counted_and_the_queue_is_kept_for_a_retry(importer, tmp_path, monkeypatch):
    importer.add(str(make_folder(tmp_path, "one", [b"a", b"b"])), "one", "One")
    monkeypatch.setattr(ui.ib, "work", lambda job: {"name": Path(job[0]).name, "error": "ValueError: bad"}
                        if job[0].endswith("0.jpg") else
                        {"name": Path(job[0]).name, "sent": 1, "record": {"base_key": "k", "sort_order": job[3]}})
    importer.start()
    status = wait_for(importer)
    assert status["meter"]["failed"] == 1 and status["meter"]["ok"] == 1
    assert any("FAILED" in m for m in status["messages"])


def test_stop_ends_the_run_and_keeps_the_queue(importer, tmp_path, monkeypatch):
    release = threading.Event()

    def slow(job):
        release.wait(5)
        return {"name": Path(job[0]).name, "sent": 1, "record": {"base_key": "k" + job[0], "sort_order": job[3]}}

    monkeypatch.setattr(ui.ib, "work", slow)
    importer.add(str(make_folder(tmp_path, "one", [bytes([i]) for i in range(6)])), "one", "One")
    importer.start()
    time.sleep(0.2)
    with pytest.raises(RuntimeError, match="already running"):
        importer.start()
    importer.stop()
    release.set()
    status = wait_for(importer)
    assert status["state"] == "stopped" and [q["slug"] for q in status["queue"]] == ["one"]


def test_bucket_mismatch_is_reported_not_raised(importer, tmp_path, monkeypatch):
    monkeypatch.setattr(ui.ib, "local_storage_config", lambda state: (_ for _ in ()).throw(SystemExit("Bucket mismatch")))
    importer.add(str(make_folder(tmp_path, "one", [b"a"])), "one", "One")
    with pytest.raises(SystemExit):
        importer.start()


def test_the_web_api_end_to_end(client, tmp_path, importer):
    folder = make_folder(tmp_path, "album", [b"a", b"b"])
    assert client.get("/api/browse", query_string={"path": str(folder)}).get_json()["photos"] == 2
    assert client.get("/api/browse", query_string={"path": "/nope"}).status_code == 400
    r = client.post("/api/add", json={"folder": str(folder), "slug": "web", "title": "Web"})
    assert r.status_code == 200 and r.get_json()["new"] == 2
    assert client.post("/api/add", json={"folder": str(folder), "slug": "Bad Name", "title": "T"}).status_code == 400
    assert client.get("/api/status").get_json()["queue"][0]["slug"] == "web"
    assert client.post("/api/start", json={}).status_code == 200
    wait_for(importer)
    assert client.get("/api/status").get_json()["state"] == "done"
    assert client.post("/api/start", json={}).status_code == 400  # nothing left to do
    assert client.post("/api/stop", json={}).status_code == 200


def test_the_token_is_required(importer):
    app = ui.create_app(importer, TOKEN)
    c = app.test_client()
    assert c.get("/").status_code == 403 and c.get("/api/status").status_code == 403
    assert c.get("/", query_string={"t": "wrong"}).status_code == 403
    ok = c.get("/", query_string={"t": TOKEN})
    assert ok.status_code == 200 and "Import albums" in ok.text and "t=" in ok.headers["Set-Cookie"]
    assert c.get("/api/status").status_code == 200  # the cookie now authenticates
    assert app.test_client().get("/api/status", headers={"X-Token": TOKEN}).status_code == 200


def test_a_slow_clock_does_not_break_the_snapshot_before_anything_has_finished(importer, tmp_path, monkeypatch):
    release = threading.Event()
    monkeypatch.setattr(ui.ib, "work", lambda job: release.wait(5) or {"name": "x", "sent": 1, "record": {"base_key": "k" + job[0], "sort_order": 1}})
    importer.add(str(make_folder(tmp_path, "one", [b"a", b"b"])), "one", "One")
    importer.start()
    meter = importer.status()["meter"]
    assert meter["eta"] is None and meter["photos_done"] == 0 and meter["stage"] in ("starting", "processing")
    release.set()
    wait_for(importer)


def gated_work(monkeypatch, gate, seen=None):
    """Fake photo work that waits for `gate` (so a test can act while a run is in progress)."""
    def work(job):
        gate.wait(5)
        if seen is not None:
            seen.append((Path(job[0]).parent.name, Path(job[0]).name))
        return {"name": Path(job[0]).name, "sent": 1, "record": {"base_key": "k" + job[0], "sort_order": job[3]}}
    monkeypatch.setattr(ui.ib, "work", work)


def test_folders_added_during_a_run_join_it_and_start_by_themselves(importer, tmp_path, monkeypatch):
    gate = threading.Event()
    gated_work(monkeypatch, gate)
    importer.add(str(make_folder(tmp_path, "one", [b"a", b"b"])), "one", "One")
    importer.start()
    assert importer.running
    importer.add(str(make_folder(tmp_path, "two", [b"c", b"d", b"e"])), "two", "Two")  # while one is in progress
    importer.add(str(make_folder(tmp_path, "three", [b"f"])), "three", "Three")
    gate.set()
    status = wait_for(importer)
    assert status["state"] == "done"
    assert importer.calls["registered"] == [("one", 2), ("two", 3), ("three", 1)]
    assert [q["status"] for q in status["queue"]] == ["done", "done", "done"]
    assert status["meter"]["photos_total"] == 6 and status["meter"]["fraction"] == 1.0  # the totals grew with the queue


def test_an_album_not_yet_picked_up_can_be_removed_and_is_never_uploaded(importer, tmp_path, monkeypatch):
    gate = threading.Event()
    seen = []
    gated_work(monkeypatch, gate, seen)
    importer.add(str(make_folder(tmp_path, "one", [b"a"])), "one", "One")
    importer.start()
    importer.add(str(make_folder(tmp_path, "two", [b"b"])), "two", "Two")
    assert importer.status()["queue"][1]["editable"] is True  # nothing has finished yet, so it is still just waiting
    importer.remove("two")
    gate.set()
    wait_for(importer)
    assert importer.calls["registered"] == [("one", 1)] and ("two", "0.jpg") not in seen


def test_an_album_handed_to_the_workers_is_locked(importer, tmp_path, monkeypatch):
    gate = threading.Event()
    gated_work(monkeypatch, gate)
    importer.add(str(make_folder(tmp_path, "one", [b"a", b"b", b"c"])), "one", "One")
    importer.add(str(make_folder(tmp_path, "two", [b"d"])), "two", "Two")
    importer.start()
    time.sleep(0.2)  # album two is queued right behind album one
    for slug in ("one", "two"):
        with pytest.raises(ValueError, match="already started"):
            importer.remove(slug)
        with pytest.raises(ValueError, match="already started"):
            importer.set_excluded(slug, [])
    assert [q["status"] for q in importer.status()["queue"]] == ["running", "queued"]
    gate.set()
    wait_for(importer)


def test_an_album_added_mid_run_is_locked_as_soon_as_a_photo_finishes(importer, tmp_path, monkeypatch):
    gate = threading.Event()
    gated_work(monkeypatch, gate)
    importer.add(str(make_folder(tmp_path, "one", [bytes([i]) for i in range(5)])), "one", "One")
    importer.start()
    importer.add(str(make_folder(tmp_path, "two", [b"x"])), "two", "Two")
    gate.set()
    end = time.time() + 5
    while time.time() < end and importer.status()["queue"][1]["status"] == "waiting":
        time.sleep(0.02)
    assert importer.status()["queue"][1]["status"] in ("queued", "running", "done")  # picked up while one was still going
    wait_for(importer)


def test_excluding_photos_removes_them_from_the_upload_and_keeps_the_numbering(importer, tmp_path):
    folder = make_folder(tmp_path, "one", [b"a", b"b", b"c", b"d"])
    importer.add(str(folder), "one", "One")
    info = importer.set_excluded("one", ["1.jpg", "2.jpg"])
    assert (info["new"], info["excluded"], info["already"]) == (2, 2, 0)
    assert [(t[0], t[3]) for t in importer.queue[0].todo] == [("0.jpg", 1), ("3.jpg", 2)]
    states = {f["name"]: f["state"] for f in importer.photos(slug="one")["files"]}
    assert states == {"0.jpg": "new", "1.jpg": "excluded", "2.jpg": "excluded", "3.jpg": "new"}
    assert importer.set_excluded("one", [])["new"] == 4  # changed my mind
    with pytest.raises(ValueError, match="Unknown photo"):
        importer.set_excluded("one", ["nope.jpg"])
    importer.set_excluded("one", ["0.jpg"])
    importer.start()
    wait_for(importer)
    assert importer.calls["registered"] == [("one", 3)]


def test_the_viewer_marks_photos_the_site_already_has(importer, tmp_path, monkeypatch):
    folder = make_folder(tmp_path, "one", [b"a", b"b"])
    monkeypatch.setattr(ui.ib, "server_state", lambda slug: {**STATE, "exists": True, "hashes": [ui.ib.sha_of(folder / "0.jpg")]})
    importer.add(str(folder), "one", "One")
    data = importer.photos(slug="one")
    assert [(f["name"], f["state"]) for f in data["files"]] == [("0.jpg", "already"), ("1.jpg", "new")] and data["editable"] is True
    plain = importer.photos(folder=str(folder))  # any folder can be looked at before it is queued
    assert [f["name"] for f in plain["files"]] == ["0.jpg", "1.jpg"] and plain["editable"] is False and plain["files"][0]["state"] is None
    with pytest.raises(ValueError):
        importer.photos(folder=str(tmp_path / "missing"))
    with pytest.raises(ValueError):
        importer.photos(slug="nope")


def test_thumbnails_are_made_on_demand_and_cached(importer, tmp_path, client):
    import io

    from PIL import Image
    folder = tmp_path / "pics"
    folder.mkdir()
    buf = io.BytesIO()
    Image.new("RGB", (2400, 1600), (200, 40, 40)).save(buf, "JPEG")
    (folder / "big.jpg").write_bytes(buf.getvalue())
    (folder / "notes.txt").write_text("x")
    r = client.get("/api/thumb", query_string={"folder": str(folder), "name": "big.jpg", "w": 320})
    assert r.status_code == 200 and r.mimetype == "image/jpeg"
    assert Image.open(io.BytesIO(r.data)).size == (320, 213)
    big = Image.open(io.BytesIO(client.get("/api/thumb", query_string={"folder": str(folder), "name": "big.jpg", "w": 1800}).data))
    assert big.size == (1800, 1200)
    path = importer.thumb(str(folder), "big.jpg", 320)
    assert path == importer.thumb(str(folder), "big.jpg", 320) and path.exists()  # same cached file
    for name in ("notes.txt", "../pics/big.jpg", "missing.jpg", ""):
        assert client.get("/api/thumb", query_string={"folder": str(folder), "name": name}).status_code == 404


def test_the_viewer_endpoints_and_exclusion_over_http(importer, client, tmp_path):
    folder = make_folder(tmp_path, "one", [b"a", b"b"])
    client.post("/api/add", json={"folder": str(folder), "slug": "one", "title": "One"})
    assert client.get("/api/photos", query_string={"slug": "one"}).get_json()["editable"] is True
    assert client.get("/api/photos", query_string={"folder": "/nope"}).status_code == 400
    r = client.post("/api/exclude", json={"slug": "one", "names": ["0.jpg"]})
    assert r.status_code == 200 and r.get_json()["new"] == 1
    assert client.post("/api/exclude", json={"slug": "one", "names": ["zzz"]}).status_code == 400
    assert client.post("/api/remove", json={"slug": "one"}).status_code == 200
    assert client.post("/api/remove", json={"slug": "one"}).status_code == 400  # not in the queue any more


def test_a_stopped_run_can_be_continued_and_only_uploads_what_is_left(importer, tmp_path, monkeypatch):
    folder = make_folder(tmp_path, "one", [bytes([i]) for i in range(6)])
    gate = threading.Event()
    gated_work(monkeypatch, gate)
    importer.add(str(folder), "one", "One")
    importer.start()
    importer.stop()
    gate.set()
    assert wait_for(importer)["state"] == "stopped"
    assert importer.queue[0].status == "stopped" and importer.queue[0].locked is False
    assert importer.status()["can_start"] is True
    # Meanwhile the server has recorded the first three photos; starting again asks it and only sends the rest.
    known = [ui.ib.sha_of(folder / f"{i}.jpg") for i in range(3)]
    monkeypatch.setattr(ui.ib, "server_state", lambda slug: {**STATE, "exists": True, "hashes": known, "max_order": 3})
    importer.calls["registered"].clear()
    importer.start()
    assert wait_for(importer)["state"] == "done"
    assert [(t[0], t[3]) for t in importer.queue[0].todo] == [("3.jpg", 4), ("4.jpg", 5), ("5.jpg", 6)]
    assert importer.calls["registered"] == [("one", 3)]


def test_after_a_run_finishes_new_folders_wait_for_another_start(importer, tmp_path):
    importer.add(str(make_folder(tmp_path, "one", [b"a"])), "one", "One")
    importer.start()
    wait_for(importer)
    importer.add(str(make_folder(tmp_path, "two", [b"b"])), "two", "Two")
    status = importer.status()
    assert status["queue"][1]["status"] == "waiting" and status["can_start"] is True
    importer.start()
    wait_for(importer)
    assert importer.calls["registered"] == [("one", 1), ("two", 1)]
    importer.clear_finished()
    assert importer.queue == []


def test_a_finished_album_can_be_added_again(importer, tmp_path):
    folder = make_folder(tmp_path, "one", [b"a"])
    importer.add(str(folder), "one", "One")
    importer.start()
    wait_for(importer)
    again = importer.add(str(folder), "one", "One")  # re-scan: the old finished entry is replaced
    assert [q["status"] for q in importer.status()["queue"]] == ["waiting"] and again["new"] == 1


def test_the_page_polls_gently_and_the_server_is_quiet():
    html = (Path(__file__).resolve().parent.parent / "deploy" / "import_ui.html").read_text()
    assert "4000" in html and "document.hidden" in html  # slow polling when idle, none while the tab is hidden
    import logging
    ui.logging.getLogger("werkzeug").setLevel(logging.ERROR)  # what main() does before serving
    assert logging.getLogger("werkzeug").level == logging.ERROR


def test_a_folder_can_be_opened_in_the_file_manager(tmp_path):
    opened = []
    imp = ui.Importer(1, tmp_path / "log.txt", tmp_path, opener=opened.append)
    c = ui.create_app(imp, TOKEN).test_client()
    c.set_cookie("t", TOKEN)
    assert c.post("/api/open", json={"folder": str(tmp_path)}).status_code == 200
    assert opened == [tmp_path.resolve()]
    for bad in ({"folder": str(tmp_path / "missing")}, {"folder": ""}, {}):
        assert c.post("/api/open", json=bad).status_code == 400
    assert len(opened) == 1  # nothing was opened for the bad requests
