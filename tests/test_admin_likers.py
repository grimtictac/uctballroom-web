from fakes import FakeClient
import pytest
from members_helpers import execute, join, png, query
from test_admin import make_album, sign_in

from app.storage import Storage


@pytest.fixture
def site(app):
    app.extensions["storage"] = Storage(FakeClient(), "b", "https://cdn.example")
    make_album(app, "a", 3, "Alpha")
    return app


def member(app, email, name, number):
    c = app.test_client()
    join(c, email=email, full_name=name, student_number=number, proof=png())
    return c, query(app, "SELECT id FROM users WHERE email = ?", email)[0][0]


def like(app, uid, pid):
    execute(app, "INSERT INTO likes (user_id, photo_id) VALUES (?, ?)", uid, pid)


def two_likers(site, sent):
    _, u1 = member(site, "zed@example.com", "Zed Zulu", "ZEDZED001")
    _, u2 = member(site, "amy@example.com", "Amy Adams", "AMYAMY001")
    like(site, u1, 1)
    like(site, u2, 1)
    like(site, u1, 2)


def test_admin_sees_the_count_and_the_names_of_who_liked(site, client, sent):
    two_likers(site, sent)
    sign_in(client)
    html = client.get("/admin/albums/a").text
    assert html.count('class="atile-likes"') == 2  # photos 1 and 2, not 3
    assert "♥ 2" in html and "♥ 1" in html
    assert "Amy Adams" in html and "amy@example.com" in html and "Zed Zulu" in html
    assert html.index("Amy Adams") < html.index("Zed Zulu")  # ordered by name


def test_non_admins_are_refused_the_admin_page_that_holds_likers(site, client, sent):
    two_likers(site, sent)
    assert client.get("/admin/albums/a").status_code == 404
    c, _ = member(site, "pat@example.com", "Pat Plain", "PATPAT001")
    assert c.get("/admin/albums/a").status_code == 404


def test_members_pages_never_show_who_liked(site, client, sent):
    two_likers(site, sent)
    c, uid = member(site, "pat@example.com", "Pat Plain", "PATPAT001")
    like(site, uid, 1)
    for path in ("/albums/a", "/albums/a/photos", "/photo/1", "/photo/2", "/likes", "/likes/strip", "/highlights"):
        for who in (client, c):
            r = who.get(path)
            if who is c:
                assert r.status_code == 200, path
            for secret in ("Zed Zulu", "Amy Adams", "zed@example.com", "amy@example.com", "atile-likes", "likers"):
                assert secret not in r.text, (path, secret)
