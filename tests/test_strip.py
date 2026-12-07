import pytest
from fakes import FakeClient

from app import db
from app.storage import Storage


@pytest.fixture
def storage(app):
    app.extensions["storage"] = Storage(FakeClient(), "b", "https://cdn.example")


def seed(app, albums):
    """albums: {slug: number of featured photos}"""
    conn = db.connect(app.config["DATABASE"])
    for slug, n in albums.items():
        aid = conn.execute("INSERT INTO albums (slug, title) VALUES (?, ?)", (slug, slug.title())).lastrowid
        for i in range(n):
            pid = conn.execute(
                """INSERT INTO photos (album_id, base_key, width, height, placeholder, original_ext, variants)
                   VALUES (?, ?, 1800, 1200, 'data:image/webp;base64,AAAA', 'jpg', '400,800,1600')""",
                (aid, f"albums/{slug}/k{i}")).lastrowid
            conn.execute("INSERT INTO album_featured (album_id, photo_id, position) VALUES (?, ?, ?)", (aid, pid, i))
    conn.commit()
    conn.close()


def test_strip_batch_shape_and_wrap(app, storage, client):
    seed(app, {"home": 3, "big": 20, "small": 2})
    tiles = client.get("/strip?seed=1&offset=0").json["tiles"]
    assert len(tiles) == 14
    assert {"id", "src", "w", "h", "placeholder", "album", "href", "top"} <= set(tiles[0])
    assert all("/400.webp" in t["src"] for t in tiles)
    assert "home" not in {t["top"].rsplit("/", 1)[-1] for t in tiles}  # the front-page album is excluded
    assert len({t["id"] for t in tiles}) == 14
    # the same seed continues the same sequence, and it wraps past the end (22 photos in total)
    again = client.get("/strip?seed=1&offset=0").json["tiles"]
    assert [t["id"] for t in again] == [t["id"] for t in tiles]
    wrapped = client.get("/strip?seed=1&offset=20").json["tiles"]
    assert len(wrapped) == 14


def test_strip_interleaves_albums(app, storage, client):
    seed(app, {"big": 20, "small": 2})
    tiles = client.get("/strip?seed=3&offset=0").json["tiles"]
    assert {t["album"] for t in tiles[:2]} == {"Big", "Small"}


def test_home_renders_strip_only_with_featured_photos(app, storage, client):
    assert 'id="strip"' not in client.get("/").text
    seed(app, {"one": 2})
    html = client.get("/").text
    assert 'id="strip"' in html and "js/strip.js" in html


def test_the_front_page_has_no_strip_while_it_is_switched_off(app, storage, client):
    seed(app, {"one": 2})
    app.config["HOME_STRIP_ENABLED"] = False
    html = client.get("/").text
    assert 'id="strip"' not in html and "js/strip.js" not in html and 'class="hero"' in html
    assert client.get("/strip?seed=1").status_code == 200  # the code stays, ready to come back
    app.config["HOME_STRIP_ENABLED"] = True
    assert 'id="strip"' in client.get("/").text


def test_strip_click_setting_changes_links(app, storage, client):
    seed(app, {"one": 2})
    assert "?at=" not in client.get("/strip?seed=1").text
    conn = db.connect(app.config["DATABASE"])
    conn.execute("INSERT INTO settings (key, value) VALUES ('strip_click', 'photo')")
    conn.commit()
    conn.close()
    t = client.get("/strip?seed=1").json["tiles"][0]
    assert t["href"] == f"{t['top']}?at={t['id']}"
