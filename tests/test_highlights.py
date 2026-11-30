import re

import pytest
from fakes import FakeClient
from members_helpers import execute, join, png, query
from test_admin import make_album, post, sign_in

from app.storage import Storage


@pytest.fixture
def site(app):
    """Albums 'a' (photos 1-4) and 'b' (photos 5-6), and the front page's own 'home' album (photos 7-8)."""
    app.extensions["storage"] = Storage(FakeClient(), "b", "https://cdn.example")
    make_album(app, "a", 4, "Alpha")
    make_album(app, "b", 2, "Beta")
    make_album(app, "home", 2, "Home")
    return app


def member(app, email="sam@example.com", name="Sam Dancer", number="SAMSAM001"):
    c = app.test_client()
    join(c, email=email, full_name=name, student_number=number, proof=png())
    uid = query(app, "SELECT id FROM users WHERE email = ?", email)[0][0]
    return c, uid


def like(app, user_id, photo_id, at="2026-01-01 10:00:00"):
    execute(app, "INSERT OR IGNORE INTO likes (user_id, photo_id, created_at) VALUES (?, ?, ?)", user_id, photo_id, at)


def shown(html):
    """Photo ids in the order the page lists them."""
    return [int(i) for i in re.findall(r'<a class="tile"[^>]*data-photo-id="(\d+)"', html)]


@pytest.fixture
def viewer(site, sent):
    return member(site)


def test_visitors_are_sent_to_log_in(site, client):
    assert client.get("/highlights").status_code == 302 and "/login" in client.get("/highlights").headers["Location"]
    assert client.get("/highlights/photos").status_code == 302


def test_a_photo_nobody_liked_never_appears(site, viewer):
    c, _ = viewer
    html = c.get("/highlights").text
    assert shown(html) == [] and "Nothing here yet" in html


def test_the_empty_state_points_to_the_albums_and_shows_no_grid(site, viewer):
    c, _ = viewer
    html = c.get("/highlights").text
    assert 'href="/albums/"' in html and 'id="grid"' not in html


def test_a_liked_photo_appears_once_however_many_members_liked_it(site, viewer):
    c, sam = viewer
    _, kim = member(site, "kim@example.com", "Kim Other", "KIMKIM001")
    like(site, sam, 1)
    like(site, kim, 1)
    like(site, kim, 2)
    assert sorted(shown(c.get("/highlights").text)) == [1, 2]


def test_the_newest_liked_photo_comes_first_and_a_new_like_moves_a_photo_up(site, viewer):
    c, sam = viewer
    _, kim = member(site, "kim@example.com", "Kim Other", "KIMKIM001")
    like(site, sam, 1, "2026-01-01 10:00:00")
    like(site, sam, 2, "2026-01-03 10:00:00")
    like(site, kim, 3, "2026-01-02 10:00:00")
    assert shown(c.get("/highlights").text) == [2, 3, 1]
    like(site, kim, 1, "2026-01-04 10:00:00")  # photo 1 is liked again, later: it moves to the top
    assert shown(c.get("/highlights").text) == [1, 2, 3]


def test_photos_in_the_same_second_keep_a_stable_order(site, viewer):
    c, sam = viewer
    for pid in (1, 2, 3):
        like(site, sam, pid, "2026-01-01 10:00:00")
    assert shown(c.get("/highlights").text) == [3, 2, 1]


def test_photos_kept_out_of_highlights_never_appear_but_stay_liked(site, viewer):
    c, sam = viewer
    like(site, sam, 1)
    like(site, sam, 2)
    admin = site.test_client()
    sign_in(admin)
    post(admin, "/admin/photos/no-feature", {"ids": [2], "on": True})
    assert shown(c.get("/highlights").text) == [1]
    assert query(site, "SELECT COUNT(*) FROM likes WHERE photo_id = 2")[0][0] == 1  # the member's own list is untouched
    post(admin, "/admin/photos/no-feature", {"ids": [2], "on": False})
    assert sorted(shown(c.get("/highlights").text)) == [1, 2]  # allowed again, and it is back


def test_the_front_pages_own_album_is_left_out(site, viewer):
    c, sam = viewer
    like(site, sam, 1)
    like(site, sam, 7)  # photo 7 is in the 'home' album
    assert shown(c.get("/highlights").text) == [1]


def test_the_page_tells_members_the_home_pages_own_selection_is_not_shown(site, viewer):
    c, _ = viewer
    assert "home page's own selection" in c.get("/highlights").text.replace("&#39;", "'")


def test_photos_from_every_album_mix_and_each_names_its_own_album_in_its_alt_text(site, viewer):
    c, sam = viewer
    like(site, sam, 1)
    like(site, sam, 5)
    html = c.get("/highlights").text
    assert sorted(shown(html)) == [1, 5]
    assert "Photo from Alpha" in html and "Photo from Beta" in html


def test_the_page_never_says_how_many_likes_or_who_liked_what(site, viewer):
    c, sam = viewer
    _, kim = member(site, "kim@example.com", "Kim Other", "KIMKIM001")
    for uid in (sam, kim):
        like(site, uid, 1)
    like(site, kim, 2)
    html = c.get("/highlights").text
    for private in ("Sam Dancer", "Kim Other", "sam@example.com", "kim@example.com", "SAMSAM001", "KIMKIM001"):
        assert private not in html, private
    lowered = html.lower()
    assert not re.search(r"\d+\s+(likes?|hearts?)\b", lowered) and "liked by" not in lowered
    assert "like-count" not in html.replace("data-like-count", "")  # the only count anywhere is the viewer's own, in the menu


def test_nothing_in_the_fragment_identifies_anyone_either(site, viewer):
    c, sam = viewer
    like(site, sam, 1)
    html = c.get("/highlights/photos").text
    assert "Sam Dancer" not in html and "sam@example.com" not in html


def test_paging_uses_the_page_size_and_the_fragment_continues_it(site, viewer):
    c, sam = viewer
    site.config["GALLERY_PAGE_SIZE"] = 2
    for i, pid in enumerate((1, 2, 3, 4, 5)):
        like(site, sam, pid, f"2026-01-0{i + 1} 10:00:00")  # newest first: 5, 4, 3, 2, 1
    first = c.get("/highlights").text
    assert shown(first) == [5, 4]
    assert 'hx-get="/highlights/photos?offset=2"' in first
    assert "album-ready" not in first and 'loading="eager"' not in first  # the feed pages on scroll, as before
    second = c.get("/highlights/photos?offset=2").text
    assert shown(second) == [3, 2] and 'hx-swap-oob="true"' in second and "offset=4" in second
    last = c.get("/highlights/photos?offset=4").text
    assert shown(last) == [1] and "hx-get" not in last  # no more pages


def test_a_page_that_fits_exactly_has_no_marker_and_a_bad_offset_is_clamped(site, viewer):
    c, sam = viewer
    site.config["GALLERY_PAGE_SIZE"] = 2
    like(site, sam, 1)
    like(site, sam, 2)
    assert "hx-get" not in c.get("/highlights").text
    assert shown(c.get("/highlights/photos?offset=-5").text) == [2, 1]
    assert c.get("/highlights/photos?offset=abc").status_code == 200
    assert shown(c.get("/highlights/photos?offset=50").text) == []


def test_the_feed_has_the_same_grid_tools_as_an_album_so_liking_selecting_and_the_menu_work(site, viewer):
    c, sam = viewer
    like(site, sam, 1)
    html = c.get("/highlights").text
    grid = re.search(r'<div id="grid"[^>]*>', html, re.DOTALL).group(0)
    assert 'x-data="gridTools"' in grid and '@pointerdown="pressStart($event)"' in grid
    for part in ('class="select-button"', 'class="select-bar"', 'id="tile-menu"', 'class="tile-more"', 'x-data="pressTip"'):
        assert part in html, part
    assert "$store.likes.has(1)" in html  # the heart on a tile
    assert "js/gallery.js" in html and "photoswipe.css" in html  # the lightbox


def test_the_albums_paging_marker_is_unchanged(site, viewer):
    c, _ = viewer
    site.config["GALLERY_PAGE_SIZE"] = 2
    assert 'hx-get="/albums/a/photos?offset=2"' in c.get("/albums/a").text


def test_the_title_and_heading_say_highlights(site, viewer):
    c, _ = viewer
    html = c.get("/highlights").text
    assert "<title>Highlights · UCT Ballroom</title>" in html and "<h1" in html and ">Highlights</h1>" in html


def test_the_highlights_grid_has_the_size_pill(site, viewer):
    c, uid = viewer
    like(site, uid, 1)  # an empty feed has no grid, so no pill
    html = c.get("/highlights").text
    assert 'class="zoom-pill"' in html and "js/zoom.js" in html and 'data-zoom="large"' in html
