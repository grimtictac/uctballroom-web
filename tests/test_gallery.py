import pytest
from fakes import FakeClient

from app import db
from app.storage import Storage


@pytest.fixture
def gallery(app):
    app.config["GALLERY_PAGE_SIZE"] = 3
    app.extensions["storage"] = Storage(FakeClient(), "b", "https://cdn.example")
    conn = db.connect(app.config["DATABASE"])
    conn.execute("INSERT INTO albums (slug, title, event_date) VALUES ('oweek', 'O-Week', '2027-02-20')")
    conn.execute("INSERT INTO albums (slug, title) VALUES ('empty', 'Empty')")
    for i in range(7):
        conn.execute(
            """INSERT INTO photos (album_id, base_key, width, height, taken_at, caption, credit,
                                   placeholder, original_ext, variants)
               VALUES (1, ?, 1200, 800, ?, ?, 'Sam', 'data:image/webp;base64,AAAA', 'jpg', '400,800')""",
            (f"albums/oweek/k{i}", f"2027-02-20T20:0{i}:00", f"Caption {i}"),
        )
    conn.execute("UPDATE albums SET cover_photo_id = 1 WHERE id = 1")
    conn.commit()
    conn.close()
    return app


def test_album_page_first_page_and_sentinel(gallery, client):
    html = client.get("/albums/oweek").text
    assert html.count('class="tile"') == 3
    assert 'hx-get="/albums/oweek/photos?offset=3"' in html
    assert 'sizes="360px"' in html and "--ar: 1.5000" in html
    assert "k0/400.webp" in html  # smallest variant as src


def test_the_albums_pill_on_an_album_page_is_the_one_that_floats(gallery, client):
    html = client.get("/albums/oweek").text
    assert 'class="eyebrow eyebrow--float rise"' in html and 'href="/albums/" aria-label="Back to the albums"' in html
    assert "eyebrow--float" not in client.get("/photo/1").text  # a photo page is short: its back link stays where it is


def test_fragment_paging_to_the_end_for_a_big_album(gallery, client):
    gallery.config["GALLERY_ALL_MAX"] = 0  # an album too big to send in one go keeps paging
    html = client.get("/albums/oweek/photos?offset=3").text
    assert html.count('class="tile"') == 3
    assert 'hx-swap-oob="true"' in html and "offset=6" in html
    last = client.get("/albums/oweek/photos?offset=6").text
    assert last.count('class="tile"') == 1
    assert "hx-get" not in last  # no more pages


def test_bad_offset_is_clamped(gallery, client):
    gallery.config["GALLERY_ALL_MAX"] = 0
    assert client.get("/albums/oweek/photos?offset=-5").text.count('class="tile"') == 3
    assert client.get("/albums/oweek/photos?offset=abc").status_code == 200


def test_a_small_album_sends_its_first_page_then_the_rest_in_one_request(gallery, client):
    first = client.get("/albums/oweek").text
    assert first.count('class="tile"') == 3  # the first request stays small, so the top is quick
    assert 'hx-trigger="album-ready from:document, revealed"' in first and 'hx-sync="this:drop"' in first
    rest = client.get("/albums/oweek/photos?offset=3").text
    assert rest.count('class="tile"') == 4  # everything that is left, at once
    assert "hx-get" not in rest  # nothing further to fetch: the album is complete


def test_the_end_of_an_album_says_how_many_photos_there_are(gallery, client):
    first = client.get("/albums/oweek").text
    assert "album-end" not in first  # more is on its way
    rest = client.get("/albums/oweek/photos?offset=3").text
    assert "That&#39;s all 7 photos" in rest and 'hx-swap-oob="true"' in rest
    gallery.config["GALLERY_PAGE_SIZE"] = 10  # a short album fits on its first page
    assert "That&#39;s all 7 photos" in client.get("/albums/oweek").text
    assert "album-end" not in client.get("/albums/oweek/photos?offset=0").text.split('id="more"')[0]


def test_a_one_photo_album_says_so(gallery, client):
    conn = db.connect(gallery.config["DATABASE"])
    aid = conn.execute("INSERT INTO albums (slug, title) VALUES ('one', 'One')").lastrowid
    conn.execute("""INSERT INTO photos (album_id, base_key, width, height, placeholder, original_ext, variants)
                    VALUES (?, 'albums/one/k0', 1200, 800, 'data:image/webp;base64,AAAA', 'jpg', '400,800')""", (aid,))
    conn.commit()
    conn.close()
    assert "That&#39;s the only photo" in client.get("/albums/one").text


def test_the_footer_only_belongs_to_albums(gallery, client):
    assert "album-end" not in client.get("/").text


def test_a_big_album_keeps_paging_on_scroll(gallery, client):
    gallery.config["GALLERY_ALL_MAX"] = 5  # the album has 7 photos
    rest = client.get("/albums/oweek/photos?offset=3").text
    assert rest.count('class="tile"') == 3 and 'hx-get="/albums/oweek/photos?offset=6"' in rest
    assert "album-ready" not in rest  # later pages load as you scroll, as before


def test_the_script_announces_when_the_top_has_loaded(gallery, client):
    js = client.get("/static/js/gallery.js").text
    assert 'new Event("album-ready")' in js and 'addEventListener("load"' in js


def test_the_top_photos_load_straight_away_and_the_rest_lazily(gallery, client):
    first = client.get("/albums/oweek").text
    assert first.count('loading="eager"') == 3 and 'loading="lazy"' not in first  # all 3 shown are at the top
    assert first.count('fetchpriority="high"') == 3
    rest = client.get("/albums/oweek/photos?offset=3").text
    assert 'loading="eager"' not in rest and "fetchpriority" not in rest and rest.count('loading="lazy"') == 4


def test_only_the_first_twelve_are_eager_on_a_page(gallery, client):
    gallery.config["GALLERY_PAGE_SIZE"] = 20
    conn = db.connect(gallery.config["DATABASE"])
    for i in range(7, 20):
        conn.execute(
            """INSERT INTO photos (album_id, base_key, width, height, taken_at, placeholder, original_ext, variants)
               VALUES (1, ?, 1200, 800, ?, 'data:image/webp;base64,AAAA', 'jpg', '400,800')""",
            (f"albums/oweek/k{i}", f"2027-02-20T21:{i:02d}:00"))
    conn.commit()
    conn.close()
    html = client.get("/albums/oweek").text
    assert html.count('class="tile"') == 20
    assert html.count('loading="eager"') == 12 and html.count('loading="lazy"') == 8
    assert html.count('fetchpriority="high"') == 4


def test_the_front_page_grid_does_not_prefetch(gallery, client):
    assert "album-ready" not in client.get("/").text


def test_ordering_pinned_first_then_date(gallery, client):
    conn = db.connect(gallery.config["DATABASE"])
    conn.execute("UPDATE photos SET sort_order = 1 WHERE id = 7")
    conn.commit()
    html = client.get("/albums/oweek").text.split("</head>", 1)[1]  # the page itself: the head names the cover for link previews
    assert html.index("k6/") < html.index("k0/") < html.index("k1/")


def test_empty_and_missing_album(gallery, client):
    assert client.get("/albums/empty").status_code == 200
    assert client.get("/albums/nope").status_code == 404
    assert client.get("/albums/nope/photos").status_code == 404


def test_photo_page(gallery, client):
    html = client.get("/photo/3").text
    assert "Caption 2" in html and "Photo: Sam" in html and "2027-02-20" in html
    assert 'property="og:image" content="https://cdn.example/albums/oweek/k2/800.webp"' in html
    assert 'href="/photo/2"' in html and 'href="/photo/4"' in html
    assert 'href="https://cdn.example/albums/oweek/k2/800.webp" download>Download photo</a>' in html  # no JPEG yet: the largest webp
    assert "original.jpg" not in html  # the original is no longer linked from any page
    assert client.get("/photo/999").status_code == 404


def test_photo_page_ends_have_no_prev_next(gallery, client):
    assert "Previous" not in client.get("/photo/1").text
    assert "Next" not in client.get("/photo/7").text


def test_captions_are_escaped(gallery, client):
    conn = db.connect(gallery.config["DATABASE"])
    conn.execute("UPDATE photos SET caption = '<script>x</script>' WHERE id = 1")
    conn.commit()
    assert "<script>x</script>" not in client.get("/photo/1").text


def test_album_page_wires_lightbox(gallery, client):
    html = client.get("/albums/oweek").text
    assert "vendor/photoswipe/photoswipe.css" in html and "js/gallery.js" in html
    assert 'data-photo-id="1"' in html and 'data-page="/photo/1"' in html
    assert 'data-caption="Caption 0"' in html and 'data-credit="Sam"' in html
    # no JPEG yet for these photos: the viewer and the download use the largest WebP, and no page links an original
    assert 'data-download="https://cdn.example/albums/oweek/k0/800.webp"' in html
    assert 'data-pswp-src="https://cdn.example/albums/oweek/k0/800.webp"' in html
    assert 'data-pswp-width="800"' in html and 'data-pswp-height="533"' in html
    assert "original.jpg" not in html and "data-original" not in html


def test_an_album_page_has_the_position_rail_with_the_total(gallery, client):
    html = client.get("/albums/oweek").text
    assert 'id="rail"' in html and 'data-total="7"' in html and "js/rail.js" in html
    assert 'class="rail-count"' in html and 'aria-hidden="true"' in html.split('id="rail"')[1].split(">")[0]


def test_the_rail_belongs_to_albums_only(gallery, client):
    assert 'id="rail"' not in client.get("/").text and "rail.js" not in client.get("/").text


def test_the_rail_script_only_lets_a_mouse_drag_and_jumps_instantly(gallery, client):
    js = client.get("/static/js/rail.js").text
    assert 'e.pointerType !== "mouse"' in js  # a finger only watches
    assert 'behavior: "instant"' in js  # the page scrolls smoothly; a drag must not trail the mouse
    assert "htmx:afterSettle" in js  # the rest of the album arriving makes the page longer


PHONE = {"User-Agent": "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 Chrome/130 Mobile Safari/537.36"}


def test_photo_size_defaults_to_medium_on_a_phone_and_large_elsewhere(gallery, client):
    assert 'data-zoom="large"' in client.get("/albums/oweek").text
    phone = client.get("/albums/oweek", headers=PHONE).text
    assert 'data-zoom="medium"' in phone and "--zoom: 0.42" in phone


def test_the_chosen_photo_size_comes_from_the_cookie_and_a_bad_value_is_ignored(gallery, client):
    client.set_cookie("zoom", "small")
    html = client.get("/albums/oweek", headers=PHONE).text
    assert 'data-zoom="small"' in html and "--zoom: 0.275" in html
    assert 'data-level="small" data-factor="0.275" aria-label="Smaller photos" title="Smaller photos" aria-pressed="true"' in html
    client.set_cookie("zoom", "huge")
    assert 'data-zoom="large"' in client.get("/albums/oweek").text


def test_the_image_size_hint_follows_the_photo_size(gallery, client):
    assert 'sizes="360px"' in client.get("/albums/oweek").text  # 3:2 photos at 240 px
    client.set_cookie("zoom", "small")
    assert 'sizes="99px"' in client.get("/albums/oweek").text  # 1.5 x 240 x 0.275
    assert 'sizes="99px"' in client.get("/albums/oweek/photos?offset=3").text  # later pages too


def test_the_size_pill_is_on_albums_and_highlights_but_not_the_front_page(gallery, client):
    album = client.get("/albums/oweek").text
    assert 'class="zoom-pill"' in album and "js/zoom.js" in album and album.count("data-level=") == 3
    assert 'class="zoom-pill"' not in client.get("/").text and "zoom.js" not in client.get("/").text
    conn = db.connect(gallery.config["DATABASE"])
    aid = conn.execute("INSERT INTO albums (slug, title) VALUES ('home', 'Home')").lastrowid
    conn.execute("""INSERT INTO photos (album_id, base_key, width, height, placeholder, original_ext, variants)
                    VALUES (?, 'albums/home/k0', 1200, 800, 'data:image/webp;base64,AAAA', 'jpg', '400,800')""", (aid,))
    conn.commit()
    conn.close()
    home = client.get("/").text
    assert 'class="tile"' in home and "data-zoom=" not in home and 'sizes="360px"' in home  # the front page never zooms
    client.set_cookie("zoom", "small")
    assert 'sizes="360px"' in client.get("/").text


def test_the_size_script_keeps_your_place_and_saves_the_choice(gallery, client):
    js = client.get("/static/js/zoom.js").text
    assert "document.cookie = `zoom=" in js and 'behavior: "instant"' in js and "zoom-changed" in js
    assert 'img.sizes =' in js


def give_viewer_jpegs(gallery, width=1200):
    conn = db.connect(gallery.config["DATABASE"])
    conn.execute("UPDATE photos SET viewer_name = 'oweek_Shot_' || id || '.jpg', variants = '320,400,800,1600', width = ?, height = ?",
                 (width, width * 2 // 3))
    conn.commit()
    conn.close()


def test_the_viewer_and_every_download_use_the_jpeg_once_a_photo_has_one(gallery, client):
    give_viewer_jpegs(gallery, width=3000)
    html = client.get("/albums/oweek").text
    assert 'data-pswp-src="https://cdn.example/albums/oweek/k0/oweek_Shot_1.jpg"' in html
    assert 'data-download="https://cdn.example/albums/oweek/k0/oweek_Shot_1.jpg"' in html
    assert 'data-pswp-width="1600"' in html and 'data-pswp-height="1067"' in html  # a JPEG is never wider than 1600
    assert "original.jpg" not in html
    photo = client.get("/photo/1").text
    assert 'href="https://cdn.example/albums/oweek/k0/oweek_Shot_1.jpg" download>Download photo</a>' in photo
    assert "original.jpg" not in photo and "Download original" not in photo


def test_a_narrow_photo_has_a_jpeg_as_wide_as_itself(gallery, client):
    give_viewer_jpegs(gallery, width=900)
    html = client.get("/albums/oweek").text
    assert 'data-pswp-width="900"' in html and 'data-pswp-height="600"' in html


def test_the_320_px_file_is_offered_to_the_grid(gallery, client):
    give_viewer_jpegs(gallery, width=3000)
    html = client.get("/albums/oweek").text
    assert "k0/320.webp 320w" in html and "k0/1600.webp 1600w" in html
    client.set_cookie("zoom", "small")
    assert 'sizes="99px"' in client.get("/albums/oweek").text  # at that size the browser picks the 320 px file
