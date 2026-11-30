import re

import pytest
from fakes import FakeClient
from members_helpers import csrf_of, execute, join, png, query
from test_admin import make_album

from app import db
from app.storage import Storage


@pytest.fixture
def photos(app):
    """Two albums: photos 1-2 in 'oweek' (O-Week), 3-4 in 'ball' (Ball)."""
    app.extensions["storage"] = Storage(FakeClient(), "b", "https://cdn.example")
    make_album(app, "oweek", 2, "O-Week")
    make_album(app, "ball", 2, "Ball")
    return app


def token(client):
    """The CSRF token members get in the page's meta tag, for the JSON calls."""
    return re.search(r'name="csrf-token" content="([^"]+)"', client.get("/albums/").text).group(1)


def change(client, add=(), remove=()):
    return client.post("/likes", json={"add": list(add), "remove": list(remove)}, headers={"X-CSRF-Token": token(client)})


@pytest.fixture
def member(photos, client, sent):
    join(client, proof=png())
    return client


def rows(app):
    return [tuple(r) for r in query(app, "SELECT user_id, photo_id FROM likes ORDER BY user_id, photo_id")]


def test_liking_and_unliking_in_bulk(photos, member):
    assert change(member, add=[1, 3]).get_json() == {"ok": True, "added": [1, 3], "removed": [], "count": 2}
    assert rows(photos) == [(1, 1), (1, 3)]
    assert change(member, add=[1]).get_json()["count"] == 2  # again: still one row
    r = change(member, add=[2], remove=[1]).get_json()
    assert r["count"] == 2 and rows(photos) == [(1, 2), (1, 3)]
    assert change(member, remove=[2, 3, 99]).get_json()["count"] == 0  # unknown ids in remove do nothing


def test_unknown_photos_are_ignored_when_adding(photos, member):
    assert change(member, add=[1, 999]).get_json()["added"] == [1]
    assert rows(photos) == [(1, 1)]


@pytest.mark.parametrize("body", [{"add": "1"}, {"add": [1.5]}, {"add": [True]}, {"add": ["1"]}, {"remove": {"a": 1}},
                                  {"add": list(range(1, 202))}])
def test_bad_requests_are_rejected(photos, member, body):
    r = member.post("/likes", json=body, headers={"X-CSRF-Token": token(member)})
    assert r.status_code == 400 and rows(photos) == []


def test_visitors_cannot_like(photos, client):
    t = csrf_of(client, "/join")  # a visitor's session has a token once they have seen a form
    r = client.post("/likes", json={"add": [1]}, headers={"X-CSRF-Token": t})
    assert r.status_code == 401 and rows(photos) == []
    assert client.post("/likes", json={"add": [1]}).status_code == 400  # and no token at all is refused first
    assert client.get("/likes").status_code == 302  # the page sends them to log in


def test_members_only_ever_change_their_own_likes(photos, member, app):
    change(member, add=[1, 2])
    other = app.test_client()
    join(other, email="kim@example.com", full_name="Kim Other", student_number="KIMKIM001", proof=png())
    change(other, add=[2], remove=[1])  # tries to remove a photo it never liked
    assert rows(photos) == [(1, 1), (1, 2), (2, 2)]
    page = other.get("/likes").text
    assert "1 photo liked, across 1 album" in page  # only its own
    assert "at=2#photo-2" in page and "at=1#photo-1" not in page  # and not the other member's photo 1


def test_the_page_lists_likes_across_albums_and_is_private(photos, member, app):
    change(member, add=[1, 3, 4])
    html = member.get("/likes").text
    assert "3 photos liked, across 2 albums" in html and "O-Week" in html and "Ball" in html
    assert "/albums/oweek?at=1#photo-1" in html
    other = app.test_client()
    join(other, email="kim@example.com", full_name="Kim Other", student_number="KIMKIM001", proof=png())
    assert "haven't liked any photos yet" in other.get("/likes").text


def test_an_empty_page_points_to_the_albums(photos, member):
    html = member.get("/likes").text
    assert "haven't liked any photos yet" in html and 'href="/albums/"' in html


def test_the_plain_form_works_without_javascript(photos, member):
    r = member.post("/likes/1", data={"liked": "1", "next": "/photo/1", "csrf": csrf_of(member, "/likes")})
    assert r.status_code == 302 and r.headers["Location"] == "/photo/1" and rows(photos) == [(1, 1)]
    member.post("/likes/1", data={"liked": "0", "csrf": csrf_of(member, "/likes")})
    assert rows(photos) == []
    assert member.post("/likes/999", data={"liked": "1", "csrf": csrf_of(member, "/likes")}).status_code == 404


def test_the_form_only_redirects_within_the_site(photos, member):
    r = member.post("/likes/1", data={"liked": "1", "next": "//evil.example", "csrf": csrf_of(member, "/likes")})
    assert r.headers["Location"] == "/likes"


def test_the_header_and_menu_show_the_count(photos, member):
    change(member, add=[1, 2, 3])
    html = member.get("/albums/").text
    assert html.count('data-like-count>3<') == 3  # the header icon, the menu button's badge and the menu entry
    assert 'href="/likes"' in html


def test_likes_go_when_the_member_or_the_photo_goes(photos, member):
    change(member, add=[1, 2])
    conn = db.connect(photos.config["DATABASE"])
    conn.execute("DELETE FROM photos WHERE id = 1")
    conn.commit()
    assert [r[0] for r in conn.execute("SELECT photo_id FROM likes")] == [2]
    conn.execute("DELETE FROM users WHERE id = 1")
    conn.commit()
    assert conn.execute("SELECT COUNT(*) FROM likes").fetchone()[0] == 0
    conn.close()


def test_a_member_page_has_the_csrf_meta_and_a_visitor_page_does_not(photos, member, app):
    assert 'name="csrf-token"' in member.get("/albums/").text
    assert 'name="csrf-token"' not in app.test_client().get("/albums/").text


# ---- What the page gives the scripts ----
def test_members_get_alpine_and_the_store_script_in_that_order_and_visitors_get_neither(photos, member, app):
    html = member.get("/albums/").text
    assert "vendor/alpinejs/alpine.min.js" in html and "js/likes.js" in html
    assert html.index("js/likes.js") < html.index("vendor/alpinejs/alpine.min.js")  # the store is registered first
    visitor = app.test_client().get("/albums/").text
    assert "alpine" not in visitor.lower() and "likes.js" not in visitor and "like-data" not in visitor
    assert member.get("/static/vendor/alpinejs/alpine.min.js").status_code == 200


def test_the_page_seeds_the_store_with_the_members_likes(photos, member):
    change(member, add=[3, 1])
    html = member.get("/albums/").text
    assert '<script type="application/json" id="like-data">[1, 3]</script>' in html.replace("[1,3]", "[1, 3]")
    change(member, remove=[1, 3])
    assert 'id="like-data">[]</script>' in member.get("/albums/").text


def test_tiles_show_a_badge_only_for_liked_photos_and_only_to_members(photos, member, app):
    change(member, add=[2])
    tiles = member.get("/albums/oweek").text
    marks = re.findall(r'<span class="like-mark"[^>]*>', tiles)
    assert len(marks) == 2  # one per tile; Alpine shows or hides it from the store
    shown = [m for m in marks if "display: none" not in m]
    assert len(shown) == 1 and "has(2)" in shown[0]  # no flicker: only photo 2 starts visible
    assert "like-mark" not in app.test_client().get("/albums/oweek").text


def test_the_header_badge_is_bound_to_the_store_with_the_server_count_as_a_fallback(photos, member):
    change(member, add=[1, 2])
    html = member.get("/albums/").text
    assert 'x-text="$store.likes.count" data-like-count>2<' in html


def test_the_photo_page_has_a_like_button_that_reflects_the_state(photos, member, app):
    html = member.get("/photo/1").text
    assert "Like this photo" in html and 'name="liked" value="1"' in html and 'aria-pressed="false"' in html
    change(member, add=[1])
    html = member.get("/photo/1").text
    assert "Liked · remove" in html and 'name="liked" value="0"' in html and 'aria-pressed="true"' in html
    assert "like-form" not in app.test_client().get("/photo/1").text  # a visitor sees no button


def test_members_get_one_page_toast_and_visitors_none(photos, member, app):
    html = member.get("/albums/oweek").text
    assert html.count('id="toast"') == 1 and 'popover="manual"' in html and 'role="status"' in html
    assert 'id="toast"' not in app.test_client().get("/albums/oweek").text


def test_the_lightbox_no_longer_has_its_own_toast(photos, member):
    assert "like-toast" not in member.get("/static/js/gallery.js").text
    assert "pswp__like-toast" not in member.get("/static/css/site.css").text


# ---- The likes sheet ----
def strip(client):
    return client.get("/likes/strip")


def test_the_strip_lists_likes_newest_first_across_albums(photos, member):
    change(member, add=[1, 2, 3])
    execute(photos, "UPDATE likes SET created_at = '2026-01-01 10:00:00' WHERE photo_id = 3")
    execute(photos, "UPDATE likes SET created_at = '2026-01-03 10:00:00' WHERE photo_id = 1")
    execute(photos, "UPDATE likes SET created_at = '2026-01-02 10:00:00' WHERE photo_id = 2")
    html = strip(member).text
    order = [int(i) for i in re.findall(r"at=(\d+)#photo-", html)]
    assert order == [1, 2, 3]  # 1 is newest; photo 3 is in another album
    assert "/albums/oweek?at=1#photo-1" in html and "/albums/ball?at=3#photo-3" in html
    assert html.count('class="sheet-remove"') == 3 and "sheet-empty" not in html


def test_the_strip_is_the_members_own_and_says_so_when_empty(photos, member, app):
    change(member, add=[1])
    other = app.test_client()
    join(other, email="kim@example.com", full_name="Kim Other", student_number="KIMKIM001", proof=png())
    html = strip(other).text
    assert "Nothing liked yet" in html and "photo-1" not in html
    assert "photo-1" in strip(member).text


def test_visitors_cannot_read_a_strip(photos, client):
    r = strip(client)
    assert r.status_code == 302 and "/login" in r.headers["Location"]


def test_the_sheet_and_its_openers_exist_for_members_only(photos, member, app):
    html = member.get("/albums/").text
    assert 'id="like-sheet"' in html and "popover" in html and "/likes/strip" in html
    assert html.count('popovertarget="like-sheet"') == 2 + 1  # header icon, menu entry, and the sheet's own close button
    assert 'class="likes-link" type="button"' in html  # no longer a link: it opens the sheet
    assert 'href="/likes"' in html  # the sheet's "See all" still reaches the full page
    visitor = app.test_client().get("/albums/").text
    assert "like-sheet" not in visitor and "sheet-strip" not in visitor


# ---- Selection mode ----
def test_members_get_a_select_button_an_action_bar_and_a_grid_that_handles_selection(photos, member):
    html = member.get("/albums/oweek").text
    assert 'class="select-button"' in html and 'x-text="$store.selection.active ? \'Done\' : \'Select\'"' in html
    assert 'class="select-bar"' in html and "$store.selection.apply(true)" in html and "$store.selection.apply(false)" in html
    grid = re.search(r'<div id="grid"[^>]*>', html, re.DOTALL).group(0)
    assert 'x-data="gridTools"' in grid and '@click.capture="onClick($event)"' in grid
    assert len(re.findall(r"'is-picked': \$store\.selection\.has\(\d+\)", html)) == 2  # every tile reflects the selection


def test_visitors_see_none_of_it(photos, app):
    html = app.test_client().get("/albums/oweek").text
    assert "select-button" not in html and "select-bar" not in html and "gridTools" not in html and "is-picked" not in html


def test_the_selection_marks_exist_in_the_stylesheet(photos, member):
    css = member.get("/static/css/site.css").text
    assert ".tile.is-picked" in css and ".select-bar" in css


# ---- Long-press menu ----
def test_members_get_the_photo_menu_and_the_grid_listens_for_a_hold(photos, member):
    html = member.get("/albums/oweek").text
    menu = re.search(r'<div id="tile-menu".*?</div>', html, re.DOTALL).group(0)
    assert "popover" in menu and "$store.menu.toggleLike()" in menu and "$store.menu.select()" in menu
    assert "Download original" in menu and ":href=\"$store.menu.original\"" in menu
    grid = re.search(r'<div id="grid"[^>]*>', html, re.DOTALL).group(0)
    for handler in ('@pointerdown="pressStart($event)"', '@pointermove="pressMove($event); hover($event)"', '@pointerup="cancel()"',
                    '@pointercancel="cancel()"', '@contextmenu="onContextMenu($event)"'):
        assert handler in grid, handler


def test_visitors_get_no_menu_and_keep_the_browsers_own(photos, app):
    html = app.test_client().get("/albums/oweek").text
    assert "tile-menu" not in html and "pressStart" not in html and "x-data" not in html


def test_tiles_stop_the_browsers_image_menu_only_for_members(photos, member, app):
    assert "-webkit-touch-callout: none" in member.get("/static/css/site.css").text
    assert "x-data" in member.get("/albums/oweek").text  # the rule is scoped to .tile[x-data], which only members' tiles have
    assert "x-data" not in app.test_client().get("/albums/oweek").text


# ---- The desktop "..." button and the long-press tip ----
def test_the_grid_has_one_floating_options_button_for_members(photos, member):
    html = member.get("/albums/oweek").text
    assert html.count('class="tile-more"') == 1  # one button that moves, not one per photo
    grid_start = html.index('<div id="grid"')
    assert grid_start < html.index('class="tile-more"') < html.index('class="tile"')
    button = re.search(r'<button class="tile-more".*?</button>', html, re.DOTALL).group(0)
    assert 'aria-haspopup="menu"' in button and 'x-show="more.visible"' in button and '@click="openMore()"' in button
    grid = re.search(r'<div id="grid"[^>]*>', html, re.DOTALL).group(0)
    assert '@pointerleave="leave()"' in grid and '@scroll.window="leave()"' in grid


def test_the_tip_and_the_button_are_hidden_by_css_on_the_wrong_kind_of_device(photos, member):
    css = member.get("/static/css/site.css").text
    assert "@media (hover: none) { .tile-more { display: none !important; } }" in css  # no hover button on touch
    assert "@media (hover: hover) { .press-tip { display: none !important; } }" in css  # no tip where there is a mouse


def test_members_get_the_press_and_hold_tip_and_visitors_do_not(photos, member, app):
    html = member.get("/albums/oweek").text
    assert 'x-data="pressTip"' in html and "press and hold a photo" in html and '@click="dismiss()"' in html
    visitor = app.test_client().get("/albums/oweek").text
    assert "press-tip" not in visitor and "tile-more" not in visitor


def test_no_alpine_attribute_starts_with_a_statement_keyword(photos, member):
    # Alpine turns an attribute into `result = <expression>`, so `try {` or `const x` would be a syntax error.
    html = member.get("/albums/oweek").text + member.get("/albums/").text + member.get("/likes/strip").text
    exprs = re.findall(r'(?:x-[a-z-]+|[@:][a-z.:-]+)="([^"]*)"', html)
    assert exprs
    bad = [e for e in exprs if re.match(r"\s*(try|let|const|var|for|while|switch|return|function)\b", e)]
    assert bad == []


# ---- Wording, icons and the featuring note ----
NOTE = "Photos you like may be featured on the front page of the site and at our stand during Oweek."


def test_the_likes_page_and_the_sheet_both_say_photos_may_be_featured(photos, member):
    assert NOTE in member.get("/likes").text  # also when there is nothing liked yet
    change(member, add=[1])
    assert NOTE in member.get("/likes").text
    sheet = re.search(r'<aside id="like-sheet".*?</aside>', member.get("/albums/").text, re.DOTALL).group(0)
    assert NOTE in sheet and "Let us know if you'd rather not." in sheet


def test_visitors_never_see_the_note(photos, app):
    assert NOTE not in app.test_client().get("/albums/oweek").text


def test_every_icon_is_a_heart_and_none_is_a_bookmark_flag(photos, member):
    heart = "M12 21.35l-1.45-1.32"
    pages = [member.get(p).text for p in ("/albums/", "/albums/oweek", "/photo/1")]
    assert all(heart in html for html in pages)  # header, tile badge, photo page button
    assert heart in member.get("/static/js/gallery.js").text  # the lightbox button
    old_flag = "M6 3h12v18l-6-4.5L6 21z"
    assert not any(old_flag in html for html in pages) and old_flag not in member.get("/static/js/gallery.js").text


def test_the_words_say_like_not_bookmark(photos, member):
    change(member, add=[1])
    for path in ("/albums/", "/albums/oweek", "/photo/1", "/likes", "/likes/strip"):
        assert "ookmark" not in member.get(path).text, path
    js = member.get("/static/js/likes.js").text
    assert '"Liked"' in js and '"Unliked"' in js and "unliked" in js and "ookmark" not in js


def test_the_empty_states_point_at_the_heart(photos, member):
    assert "tap the heart to like it" in member.get("/likes").text
    assert "tap the heart on a photo" in member.get("/likes/strip").text


def test_double_tap_in_the_lightbox_likes_and_never_unlikes(photos, member):
    js = member.get("/static/js/gallery.js").text
    assert "doubleTapAction" in js  # PhotoSwipe's double-tap now likes instead of zooming
    start = js.index("const doubleTap = ")
    body = js[start:js.index("const HASH_RE", start)]
    assert "store.set([id], true)" in body and "toggle(" not in body.replace("toggleZoom", "")  # likes only
    assert "toggleZoom" in body  # visitors without a likes store keep the old zoom
    assert ".like-pulse" in member.get("/static/css/site.css").text


def test_double_tap_in_the_grid_likes_and_never_unlikes(photos, member):
    js = member.get("/static/js/likes.js").text
    assert "DOUBLE_TAP_MS = 200" in js and "dataset.doubleTap" in js and "likeByDoubleTap" in js
    start = js.index("likeByDoubleTap(tile, e) {")
    body = js[start:js.index("\n    },", start)]
    assert "likes.set([id], true)" in body and "false" not in body and "toggle(" not in body  # likes only
    assert "e.detail === 0" in js and 'this.lastType !== "touch"' in js  # mouse and keyboard still open at once
    page = member.get("/albums/oweek").text
    assert 'x-data="gridTools"' in page and "likePulse" in js and ".tile { touch-action: manipulation; }" in member.get("/static/css/site.css").text


def test_visitors_get_a_grid_with_no_double_tap_code(photos, app):
    page = app.test_client().get("/albums/oweek").text
    assert "gridTools" not in page and "likes.js" not in page  # nothing to wait for: taps open at once


def test_a_tap_on_the_dark_area_closes_the_lightbox_but_a_tap_on_the_photo_does_not(photos, member):
    js = member.get("/static/js/gallery.js").text
    start = js.index("tapAction:")
    body = js[start:js.index("},", js.index("pswp.close()", start))]
    assert 'closest(".pswp__img")' in body and "pswp--ui-visible" in body and "pswp.close()" in body


def test_the_grid_carries_the_double_tap_wait_for_members_only(photos, member, app):
    assert 'data-double-tap="200"' in member.get("/albums/oweek").text
    execute(app, "INSERT INTO settings (key, value) VALUES ('double_tap_ms', '320')")
    assert 'data-double-tap="320"' in member.get("/albums/oweek").text
    assert "data-double-tap" not in app.test_client().get("/albums/oweek").text  # a visitor's grid has no double-tap code
