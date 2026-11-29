import re

import pytest
from fakes import FakeClient
from members_helpers import join
from test_admin import make_album, post, sign_in
from test_groups import names, start_group

from app.storage import Storage


@pytest.fixture
def adm(app):
    app.extensions["storage"] = Storage(FakeClient(), "b", "https://cdn.example")
    return app


def test_the_album_pages_look_missing_to_everyone_but_admins(adm, client):
    make_album(adm, "a", 2)
    for path in ("/admin/albums", "/admin/albums/a"):
        assert client.get(path).status_code == 404  # a visitor
    client.application.extensions["mailer"] = lambda *_: None
    join(client, kind="non-student", student_number="")
    for path in ("/admin/albums", "/admin/albums/a"):
        assert client.get(path).status_code == 404  # a plain member


def test_albums_list_has_every_album_and_follows_the_saved_order(adm, client):
    make_album(adm, "a", 2, "Alpha")
    make_album(adm, "b", 1, "Beta")
    sign_in(client)
    html = client.get("/admin/albums").text
    assert 'data-slug="a"' in html and 'data-slug="b"' in html and "/admin/albums/b" in html
    assert html.index('data-slug="a"') < html.index('data-slug="b"')  # alphabetical until ordered
    post(client, "/admin/albums/order", {"slugs": ["b", "a"]})
    html = client.get("/admin/albums").text
    assert html.index('data-slug="b"') < html.index('data-slug="a"')


def test_the_home_album_is_listed_for_admins_too(adm, client):
    make_album(adm, "home", 1, "Home")
    sign_in(client)
    assert 'data-slug="home"' in client.get("/admin/albums").text


def test_edit_page_shows_every_photo_with_groups_names_and_featured_photos(adm, client):
    adm.config["GALLERY_PAGE_SIZE"] = 3  # the public page pages; this one must not
    make_album(adm, "a", 7)
    sign_in(client)
    start_group(client, "a", 1, ["Alice Smith", "Bob Jones"])
    start_group(client, "a", 5)
    post(client, "/admin/albums/a/featured", {"add": [2]})
    html = client.get("/admin/albums/a").text
    assert len(re.findall(r'class="atile[ "]', html)) == 7 and "hx-get" not in html
    assert names(html) == ["Alice Smith &amp; Bob Jones", "Unnamed group"]
    assert html.count("is-featured") == 1 and 'id="featured-data"' in html
    assert 'id="people-list"' in html and "Alice Smith" in html
    for control in ("sel-all", "sel-none", "sel-star", "sel-unstar", "sel-group", "sel-delete", "cover-edit"):
        assert f'id="{control}"' in html, control


def test_edit_page_loads_only_its_own_script(adm, client):
    make_album(adm, "a", 1)
    sign_in(client)
    html = client.get("/admin/albums/a").text
    assert "js/admin-album.js" in html and "js/admin.js" not in html
    assert 'class="drawer-label">Admin<' in html and 'href="/admin/albums"' in html  # the menu keeps the admin links
    assert "js/admin-albums.js" in client.get("/admin/albums").text


def test_unknown_album_is_404_for_an_admin(adm, client):
    sign_in(client)
    assert client.get("/admin/albums/nope").status_code == 404


def test_the_admin_nav_links_to_the_albums_page(adm, client):
    sign_in(client)
    assert 'href="/admin/albums"' in client.get("/admin/members").text
