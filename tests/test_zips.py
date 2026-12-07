import io
import zipfile

from test_importer import setup

from app import db
from app.importer import import_folder
from app.zips import album_files, build_zip, zip_is_current


def album_row(conn, slug="o-week"):
    return conn.execute("SELECT * FROM albums WHERE slug = ?", (slug,)).fetchone()


def make(app, tmp_path, n=3):
    folder, client, storage, conn = setup(app, tmp_path, n=n)
    import_folder(conn, storage, folder, "o-week", "O-Week")
    return client, storage, conn


def test_the_zip_holds_the_viewer_jpegs_in_album_order_under_their_own_names(app, tmp_path):
    client, storage, conn = make(app, tmp_path)
    count, size = build_zip(conn, storage, album_row(conn))
    a = album_row(conn)
    assert count == 3 and size == a["zip_bytes"] and a["zip_photos"] == 3
    assert a["zip_key"].startswith("zips/o-week-") and len(a["zip_key"]) == len("zips/o-week-") + 16 + len(".zip")
    up = client.objects[a["zip_key"]]
    assert up["ACL"] == "public-read" and up["ContentType"] == "application/zip"
    assert up["ContentDisposition"] == 'attachment; filename="o-week.zip"'
    z = zipfile.ZipFile(io.BytesIO(up["Body"]))
    expected = [name for _, name in album_files(conn, a["id"])]
    assert z.namelist() == expected and all(n.startswith("o-week_p") for n in expected)
    assert all(i.compress_type == zipfile.ZIP_STORED for i in z.infolist())  # JPEGs do not shrink: no wasted effort
    first_key = album_files(conn, a["id"])[0][0]
    assert z.read(expected[0]) == client.objects[first_key]["Body"]  # the very bytes the site serves


def test_a_zip_is_current_until_the_album_changes(app, tmp_path):
    _client, storage, conn = make(app, tmp_path)
    assert not zip_is_current(conn, album_row(conn))  # no zip yet
    build_zip(conn, storage, album_row(conn))
    assert zip_is_current(conn, album_row(conn))
    conn.execute("DELETE FROM photos WHERE id = (SELECT MAX(id) FROM photos)")
    conn.commit()
    assert not zip_is_current(conn, album_row(conn))  # a photo went: the old zip no longer matches


def test_rebuilding_replaces_the_zip_and_deletes_the_old_file(app, tmp_path):
    client, storage, conn = make(app, tmp_path)
    build_zip(conn, storage, album_row(conn))
    old = album_row(conn)["zip_key"]
    build_zip(conn, storage, album_row(conn))
    new = album_row(conn)["zip_key"]
    assert new != old and new in client.objects and old not in client.objects


def test_two_photos_with_the_same_file_name_do_not_overwrite_each_other(app, tmp_path):
    _client, _storage, conn = make(app, tmp_path, n=2)
    conn.execute("UPDATE photos SET viewer_name = 'same.jpg'")
    conn.commit()
    names = [n for _, n in album_files(conn, album_row(conn)["id"])]
    assert names == ["same.jpg", "same-2.jpg"]


def test_photos_without_a_viewer_jpeg_are_left_out_and_an_album_with_none_builds_nothing(app, tmp_path):
    _client, storage, conn = make(app, tmp_path, n=2)
    conn.execute("UPDATE photos SET viewer_name = NULL WHERE id = 1")
    conn.commit()
    assert len(album_files(conn, album_row(conn)["id"])) == 1
    conn.execute("UPDATE photos SET viewer_name = NULL")
    conn.commit()
    assert build_zip(conn, storage, album_row(conn)) is None and album_row(conn)["zip_key"] is None


def test_the_command_builds_what_is_missing_and_skips_what_is_current(app, tmp_path):
    from app.storage import Storage
    client, _storage, _conn = make(app, tmp_path, n=2)
    app.extensions["storage"] = Storage(client, "b", "https://cdn.example")
    runner = app.test_cli_runner()
    out = runner.invoke(args=["build-zips", "--all"]).output
    assert "o-week: 2 photos" in out and "built 1, already current 0" in out
    assert "built 0, already current 1" in runner.invoke(args=["build-zips", "--all"]).output
    assert "built 1" in runner.invoke(args=["build-zips", "o-week", "--force"]).output
    assert runner.invoke(args=["build-zips"]).exit_code != 0  # name an album or pass --all
    assert runner.invoke(args=["build-zips", "nope"]).exit_code != 0
    assert db.connect(app.config["DATABASE"]).execute("SELECT zip_photos FROM albums").fetchone()[0] == 2


# ---- the download route and the button -----------------------------------------------------------------------------------------

def site_with_zip(app, tmp_path):
    from app.storage import Storage
    client, storage, conn = make(app, tmp_path)
    app.extensions["storage"] = Storage(client, "b", "https://cdn.example")
    build_zip(conn, storage, album_row(conn))
    return client, conn


def test_the_album_page_offers_the_zip_with_its_size_but_not_its_address(app, tmp_path):
    _client, conn = site_with_zip(app, tmp_path)
    html = app.test_client().get("/albums/o-week").text
    assert "Download all 3 photos (" in html and 'href="/albums/o-week/zip"' in html
    assert album_row(conn)["zip_key"] not in html  # the real address only appears in the redirect


def test_the_zip_route_sends_the_visitor_to_the_file_and_a_visitor_needs_no_account(app, tmp_path):
    _client, conn = site_with_zip(app, tmp_path)
    r = app.test_client().get("/albums/o-week/zip")
    assert r.status_code == 302 and r.headers["Location"] == "https://cdn.example/" + album_row(conn)["zip_key"]


def test_no_button_and_a_plain_404_when_there_is_no_current_zip(app, tmp_path):
    _client, conn = site_with_zip(app, tmp_path)
    conn.execute("DELETE FROM photos WHERE id = 1")  # the album changed since the zip was built
    conn.commit()
    c = app.test_client()
    assert "Download all" not in c.get("/albums/o-week").text
    assert c.get("/albums/o-week/zip").status_code == 404 and c.get("/albums/nope/zip").status_code == 404


def test_an_address_may_fetch_only_a_few_zips_in_a_while(app, tmp_path):
    site_with_zip(app, tmp_path)
    c = app.test_client()
    assert [c.get("/albums/o-week/zip").status_code for _ in range(6)] == [302] * 5 + [429]
    assert c.get("/albums/o-week/zip").headers["Retry-After"] == "600"
    assert "Download all" in c.get("/albums/o-week").text  # the page itself is not limited
