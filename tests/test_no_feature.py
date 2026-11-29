import re

import pytest
from fakes import FakeClient
from members_helpers import execute, join, query
from test_admin import make_album, post, sign_in

from app.storage import Storage


@pytest.fixture
def adm(app):
    app.extensions["storage"] = Storage(FakeClient(), "b", "https://cdn.example")
    return app


def flags(app):
    return [tuple(r) for r in query(app, "SELECT id, no_feature FROM photos ORDER BY id")]


def featured(app):
    return [tuple(r) for r in query(app, "SELECT album_id, photo_id FROM album_featured ORDER BY album_id, position")]


def test_the_mark_looks_missing_to_everyone_but_admins(adm, client, sent):
    make_album(adm, "a", 2)
    assert client.post("/admin/photos/no-feature", json={"ids": [1], "on": True}).status_code == 404  # a visitor
    join(client, kind="non-student", student_number="")
    assert client.post("/admin/photos/no-feature", json={"ids": [1], "on": True}).status_code == 404  # a plain member
    assert flags(adm) == [(1, 0), (2, 0)]


def test_marking_and_allowing_changes_only_the_photos_named(adm, client):
    make_album(adm, "a", 4)
    sign_in(client)
    r = post(client, "/admin/photos/no-feature", {"ids": [2, 3, 2], "on": True})
    assert r.get_json() == {"ok": True, "count": 2}  # repeats count once
    assert flags(adm) == [(1, 0), (2, 1), (3, 1), (4, 0)]
    post(client, "/admin/photos/no-feature", {"ids": [2], "on": False})
    assert flags(adm) == [(1, 0), (2, 0), (3, 1), (4, 0)]


def test_marking_takes_the_photo_out_of_the_featured_set_and_allowing_does_not_put_it_back(adm, client):
    make_album(adm, "a", 3)
    make_album(adm, "b", 2)
    sign_in(client)
    post(client, "/admin/albums/a/featured", {"add": [1, 2, 3]})
    post(client, "/admin/albums/b/featured", {"add": [4]})
    post(client, "/admin/photos/no-feature", {"ids": [2, 4], "on": True})
    assert featured(adm) == [(1, 1), (1, 3)]  # photos 2 and 4 are gone from their albums' featured sets; 1 and 3 stay
    post(client, "/admin/photos/no-feature", {"ids": [2], "on": False})
    assert featured(adm) == [(1, 1), (1, 3)]  # allowed again, but not featured until the admin features it


@pytest.mark.parametrize("body", [
    {"ids": "1", "on": True}, {"ids": [], "on": True}, {"ids": [True], "on": True}, {"ids": ["1"], "on": True},
    {"ids": [1.5], "on": True}, {"ids": [1], "on": 1}, {"ids": [1], "on": "yes"}, {"ids": [1]}, {"on": True}, {},
    {"ids": list(range(1, 502)), "on": True}, {"ids": [1, 999], "on": True},
])
def test_bad_requests_are_rejected_and_change_nothing(adm, client, body):
    make_album(adm, "a", 2)
    sign_in(client)
    assert post(client, "/admin/photos/no-feature", body).status_code == 400
    assert flags(adm) == [(1, 0), (2, 0)]


def test_featuring_refuses_a_marked_photo_and_changes_nothing_else_in_that_request(adm, client):
    make_album(adm, "a", 3)
    sign_in(client)
    post(client, "/admin/photos/no-feature", {"ids": [2], "on": True})
    r = post(client, "/admin/albums/a/featured", {"add": [1, 2, 3]})
    assert r.status_code == 400 and "Kept out of highlights" in r.get_json()["error"] and "2" in r.get_json()["error"]
    assert featured(adm) == []  # photos 1 and 3 were not added either: the whole request was refused
    assert post(client, "/admin/albums/a/featured", {"add": [1, 3]}).status_code == 200  # the others are fine
    assert featured(adm) == [(1, 1), (1, 3)]


def test_the_error_names_every_marked_photo(adm, client):
    make_album(adm, "a", 3)
    sign_in(client)
    post(client, "/admin/photos/no-feature", {"ids": [1, 3], "on": True})
    error = post(client, "/admin/albums/a/featured", {"add": [1, 2, 3]}).get_json()["error"]
    assert "photos 1, 3" in error


def test_a_marked_photo_that_is_somehow_still_featured_can_still_be_removed(adm, client):
    make_album(adm, "a", 2)
    sign_in(client)
    post(client, "/admin/albums/a/featured", {"add": [1]})
    execute(adm, "UPDATE photos SET no_feature = 1 WHERE id = 1")  # e.g. set directly, bypassing the route
    assert post(client, "/admin/albums/a/featured", {"remove": [1]}).status_code == 200
    assert featured(adm) == []


def test_a_marked_photo_disappears_from_the_card_and_stays_in_its_album(adm, client):
    make_album(adm, "a", 3)
    sign_in(client)
    post(client, "/admin/albums/a/featured", {"add": [1, 2]})
    cards = client.get("/albums/").text
    assert "albums/a/k0/" in cards and "albums/a/k1/" in cards
    post(client, "/admin/photos/no-feature", {"ids": [1], "on": True})
    cards = client.get("/albums/").text
    assert "albums/a/k0/" not in cards and "albums/a/k1/" in cards  # the card shows only the unmarked one
    assert "albums/a/k0/" in client.get("/albums/a").text  # still in the album itself
    assert "/photo/1" in client.get("/albums/a").text and client.get("/photo/1").status_code == 200


def test_a_marked_photo_leaves_the_front_page_strip(adm, client):
    from app import db
    from app.gallery import queries

    make_album(adm, "a", 2)
    make_album(adm, "b", 2)
    sign_in(client)
    post(client, "/admin/albums/a/featured", {"add": [1, 2]})
    post(client, "/admin/albums/b/featured", {"add": [3]})

    def strip():
        conn = db.connect(adm.config["DATABASE"])
        try:
            return sorted(p["id"] for p in queries.strip_photos(conn, seed=1, offset=0, limit=10))
        finally:
            conn.close()

    assert {1, 2, 3} <= set(strip())
    post(client, "/admin/photos/no-feature", {"ids": [2], "on": True})
    assert 2 not in strip() and {1, 3} <= set(strip())


# ---- The admin edit page ----
def test_the_edit_page_has_the_two_buttons_and_the_script_calls_the_route(adm, client):
    make_album(adm, "a", 2)
    sign_in(client)
    html = client.get("/admin/albums/a").text
    assert 'id="sel-block"' in html and "Keep out of highlights" in html
    assert 'id="sel-allow"' in html and "Allow in highlights" in html
    js = client.get("/static/js/admin-album.js").text
    assert "/admin/photos/no-feature" in js and 'noFeature(block, true)' in js and "noFeature(allow, false)" in js


def test_marked_photos_show_a_badge_and_unmarked_ones_do_not(adm, client):
    make_album(adm, "a", 3)
    sign_in(client)
    post(client, "/admin/photos/no-feature", {"ids": [2], "on": True})
    html = client.get("/admin/albums/a").text
    assert html.count("atile-blocked") == 1 and html.count("is-blocked") == 1
    tile2 = html[html.index('data-photo-id="2"') - 80: html.index('data-photo-id="3"')]
    assert "is-blocked" in tile2 and "Opted out" in tile2 and "Kept out of the highlights" in tile2


def test_a_photo_can_be_both_featured_by_history_and_marked_and_the_page_still_renders(adm, client):
    make_album(adm, "a", 2)
    sign_in(client)
    post(client, "/admin/albums/a/featured", {"add": [1]})
    execute(adm, "UPDATE photos SET no_feature = 1 WHERE id = 1")  # bypassing the route: both marks at once
    html = client.get("/admin/albums/a").text
    assert "is-featured" in html and "is-blocked" in html


def test_the_public_album_page_shows_no_mark_to_anyone(adm, client):
    make_album(adm, "a", 2)
    sign_in(client)
    post(client, "/admin/photos/no-feature", {"ids": [1], "on": True})
    for viewer in (adm.test_client(), client):  # a visitor, and the admin on the public page
        html = viewer.get("/albums/a").text
        lowered = html.lower()
        assert "no_feature" not in html and "atile-blocked" not in html
        assert "opted out" not in lowered and "kept out of" not in lowered and "keep out of highlights" not in lowered


def test_the_edit_page_splits_its_tools_between_a_top_row_and_a_bottom_bar(adm, client):
    make_album(adm, "a", 2)
    sign_in(client)
    html = client.get("/admin/albums/a").text
    top = re.search(r'<div class="admin-toolbar".*?</div>', html, re.DOTALL).group(0)
    bar = re.search(r'<div class="admin-actions" id="sel-bar"[^>]*>.*?</div>', html, re.DOTALL).group(0)
    for control in ("sel-all", "cover-edit"):  # not about the selection: top row
        assert f'id="{control}"' in top and f'id="{control}"' not in bar
    for control in ("sel-count", "sel-star", "sel-unstar", "sel-group", "sel-block", "sel-allow", "sel-delete", "sel-none"):
        assert f'id="{control}"' in bar and f'id="{control}"' not in top, control  # about the selection: bottom bar
    assert re.match(r"<div[^>]*\shidden>", bar)  # served hidden: it only appears once something is selected
    assert 'role="region"' in bar and 'aria-label="Selected photos"' in bar


def test_the_toolbar_no_longer_sticks_to_the_top_and_the_header_keeps_its_own_place(adm, client):
    css = client.get("/static/css/site.css").text
    toolbar = re.search(r"\.admin-toolbar \{[^}]*\}", css).group(0)
    assert "sticky" not in toolbar  # nothing competes with the sticky site header any more
    assert ".site-header { position: sticky; top: 0;" in css
    actions = re.search(r"\.admin-actions \{[^}]*\}", css).group(0)
    assert "position: fixed" in actions and "bottom:" in actions and "env(safe-area-inset-bottom)" in actions
    assert ".admin-actions[hidden] { display: none; }" in css  # the display rule must not override the hidden attribute
    assert ".admin-grid { padding-bottom: 7rem; }" in css  # so the last row can scroll clear of the bar


def test_the_script_shows_and_hides_the_bar_and_the_right_opt_out_button(adm, client):
    js = client.get("/static/js/admin-album.js").text
    assert 'const bar = $("sel-bar");' in js and "bar.hidden = n === 0;" in js
    assert 'block.hidden = !picked.some((t) => !t.classList.contains("is-blocked"));' in js
    assert 'allow.hidden = !picked.some((t) => t.classList.contains("is-blocked"));' in js
