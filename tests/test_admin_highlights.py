import pytest
from fakes import FakeClient
from members_helpers import execute, join, png, query
from test_admin import make_album, sign_in

from app.storage import Storage


@pytest.fixture
def site(app):
    """Albums 'a' (photos 1-3) and 'b' (photos 4-5), and the front page's own 'home' album (photo 6)."""
    app.extensions["storage"] = Storage(FakeClient(), "b", "https://cdn.example")
    make_album(app, "a", 3, "Alpha")
    make_album(app, "b", 2, "Bravo")
    make_album(app, "home", 1, "Home")
    return app


def member(app, email, name, number):
    c = app.test_client()
    join(c, email=email, full_name=name, student_number=number, proof=png())
    return c, query(app, "SELECT id FROM users WHERE email = ?", email)[0][0]


def like(app, uid, pid):
    execute(app, "INSERT INTO likes (user_id, photo_id) VALUES (?, ?)", uid, pid)


def likes(site):
    """Photo 5 has two likes, photo 1 has one, photo 6 (the home album) has one, photo 2 is opted out with one."""
    _, zed = member(site, "zed@example.com", "Zed Zulu", "ZEDZED001")
    _, amy = member(site, "amy@example.com", "Amy Adams", "AMYAMY001")
    for uid, pid in ((zed, 5), (amy, 5), (zed, 1), (amy, 6), (amy, 2)):
        like(site, uid, pid)
    execute(site, "UPDATE photos SET no_feature = 1 WHERE id = 2")


def test_admin_highlights_lists_every_liked_photo_most_liked_first(site, client):
    likes(site)
    sign_in(client)
    html = client.get("/admin/highlights").text
    assert html.count("data-photo-id=") == 4  # 5, 1, 2, 6; photos nobody liked are not there
    for pid in (1, 2, 5, 6):
        assert f'data-photo-id="{pid}"' in html
    assert 'data-photo-id="3"' not in html and 'data-photo-id="4"' not in html
    assert html.index('data-photo-id="5"') < html.index('data-photo-id="1"')  # two likes before one
    assert "♥ 2" in html and "Bravo" in html


def test_it_keeps_opted_out_photos_and_the_home_album_which_the_members_feed_leaves_out(site, client):
    likes(site)
    sign_in(client)
    html = client.get("/admin/highlights").text
    assert 'data-photo-id="2"' in html and "Opted out" in html
    assert 'data-photo-id="6"' in html and "Home" in html
    members = client.get("/highlights").text
    assert 'data-photo-id="2"' not in members and "/photo/2" not in members  # the members' feed still hides it
    assert "/photo/6" not in members


def test_it_shows_who_liked_each_photo(site, client):
    likes(site)
    sign_in(client)
    html = client.get("/admin/highlights").text
    assert "Amy Adams" in html and "amy@example.com" in html and "Zed Zulu" in html
    photo5 = html[html.index('"5":'):]  # two likers on photo 5: ordered by name
    assert photo5.index("Amy Adams") < photo5.index("Zed Zulu")


def test_non_admins_get_a_404(site, client):
    likes(site)
    assert client.get("/admin/highlights").status_code == 404
    c, _ = member(site, "pat@example.com", "Pat Plain", "PATPAT001")
    assert c.get("/admin/highlights").status_code == 404


def test_the_two_pages_link_to_each_other_only_for_admins(site, client):
    likes(site)
    c, _ = member(site, "pat@example.com", "Pat Plain", "PATPAT001")
    page = c.get("/highlights")
    assert page.status_code == 200 and "/admin/highlights" not in page.text
    sign_in(client)
    assert 'href="/admin/highlights"' in client.get("/highlights").text
    assert 'href="/highlights"' in client.get("/admin/highlights").text
    assert 'href="/admin/highlights"' in client.get("/admin/albums").text  # and the admin menu


def test_an_empty_pool_says_so(site, client):
    sign_in(client)
    assert "Nothing here yet" in client.get("/admin/highlights").text


def test_keeping_a_photo_out_from_here_uses_the_existing_endpoint(site, client):
    likes(site)
    sign_in(client)
    html = client.get("/admin/highlights").text
    assert 'id="sel-block"' in html and 'id="sel-allow"' in html
    token = client.get("/admin/highlights").text.split('name="csrf-token" content="')[1].split('"')[0]
    r = client.post("/admin/photos/no-feature", json={"ids": [1], "on": True}, headers={"X-CSRF-Token": token})
    assert r.status_code == 200
    assert query(site, "SELECT no_feature FROM photos WHERE id = 1")[0][0] == 1


def test_the_page_uses_the_whole_width_of_the_screen(site, client):
    likes(site)
    sign_in(client)
    assert "page--wide" in client.get("/admin/highlights").text
    assert "page--wide" not in client.get("/admin/albums").text


def test_both_admin_photo_pages_have_the_whole_or_cropped_toggle_and_each_photos_proportions(site, client):
    likes(site)
    sign_in(client)
    for path in ("/admin/highlights", "/admin/albums/a"):
        html = client.get(path).text
        assert 'data-pref="shape" data-value="whole"' in html and 'data-pref="shape" data-value="crop"' in html, path
        assert 'data-shape="whole"' in html and "--ar:" in html and "admin-view.js" in html, path


def test_list_view_shows_the_names_under_each_photo_with_the_email_on_hover(site, client):
    likes(site)
    sign_in(client)
    html = client.get("/admin/highlights").text
    assert 'data-view="list"' in html and 'data-pref="view" data-value="list"' in html and 'data-pref="view" data-value="grid"' in html
    assert html.count('class="acap"') == 4  # one caption per liked photo
    assert '<span title="amy@example.com">Amy Adams</span>, <span title="zed@example.com">Zed Zulu</span>' in html  # photo 5, by name
    caption = html[html.index('class="acap"'):]
    assert "♥ 2" in caption and "Bravo" in caption
