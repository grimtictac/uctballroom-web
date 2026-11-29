import pytest
from fakes import FakeClient
from members_helpers import join
from test_admin import make_album, sign_in

from app.storage import Storage


@pytest.fixture
def site(app):
    app.extensions["storage"] = Storage(FakeClient(), "b", "https://cdn.example")
    make_album(app, "a", 1)
    return app


def drawer(client, path="/albums/"):
    html = client.get(path).text
    start = html.index('<nav id="drawer"')
    return html[start:html.index("</nav>", start)]


def test_a_visitor_sees_no_menu_at_all(site, client):
    for path in ("/", "/albums/", "/albums/a"):
        html = client.get(path).text
        assert "menu-button" not in html and 'id="drawer"' not in html  # no menu: just the two header buttons
        assert 'href="/join">Sign Up' in html and 'href="/login">Log in' in html


def test_the_header_has_a_menu_button_that_opens_the_drawer(site, client):
    client.application.extensions["mailer"] = lambda *_: None
    join(client, kind="non-student", student_number="")
    html = client.get("/albums/").text
    assert 'popovertarget="drawer"' in html and 'id="drawer"' in html and " popover " in html


def test_a_member_sees_their_details_and_log_out_but_no_admin_links(site, client):
    client.application.extensions["mailer"] = lambda *_: None
    join(client, kind="non-student", student_number="")
    menu = drawer(client)
    assert 'href="/albums/"' in menu and 'href="/me"' in menu and 'action="/logout"' in menu
    assert "/admin" not in menu and "drawer-label" not in menu


def test_an_admin_also_gets_the_admin_links(site, client):
    sign_in(client)
    menu = drawer(client)
    for href in ("/admin/albums", "/admin/panel", "/admin/members"):
        assert f'href="{href}"' in menu, href
    assert "/admin/admins" not in menu  # only the super admin appoints admins


def test_only_the_super_admin_gets_the_admins_link(site, client):
    sign_in(client, level="super")
    assert 'href="/admin/admins"' in drawer(client)


def test_the_drawer_is_on_admin_pages_too_and_the_floating_bar_is_gone(site, client):
    sign_in(client)
    html = client.get("/admin/members").text
    assert 'href="/admin/albums"' in drawer(client, "/admin/members")
    assert "admin-bar" not in html


def test_members_get_a_highlights_entry_between_albums_and_likes_and_visitors_have_no_menu(site, client):
    for path in ("/", "/albums/"):
        assert "/highlights" not in client.get(path).text  # a visitor sees no hint of it
    client.application.extensions["mailer"] = lambda *_: None
    join(client, kind="non-student", student_number="")
    menu = drawer(client)
    assert 'href="/highlights">Highlights</a>' in menu
    assert menu.index('href="/albums/"') < menu.index('href="/highlights"') < menu.index('popovertarget="like-sheet"')


def test_the_decision_record_explains_likes_highlights_featured_and_the_opt_out():
    from pathlib import Path

    log = Path("docs/decisions.md").read_text()
    entry = log[log.index("## 2026-11-30 · Likes, highlights and featured photos"):]
    for must in ("Likes (♥)", "Highlights", "Featured photos (★)", "Opting out", "kept out of highlights", "Supersedes"):
        assert must in entry, must
