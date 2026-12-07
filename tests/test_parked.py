"""Sign-up is parked: no sign-up or login buttons, no /join, only admins can log in, and no likes (MEMBERS_ENABLED and
LIKES_ENABLED off, which is how production runs). Everything is built with the switches on, then they are turned off."""
import pytest
from fakes import FakeClient
from members_helpers import code_in, csrf_of, execute, join, query
from test_admin import make_album, sign_in

from app.storage import Storage


@pytest.fixture
def site(app):
    app.extensions["storage"] = Storage(FakeClient(), "b", "https://cdn.example")
    make_album(app, "oweek", 4, "O-Week")
    return app


def park(app, members=False, likes=False):
    app.config["MEMBERS_ENABLED"] = members
    app.config["LIKES_ENABLED"] = likes


PUBLIC_PAGES = ("/", "/albums/", "/albums/oweek", "/photo/1")
LOGIN_SIGNUP_MARKERS = ("Sign Up", ">Log in<", "visitor-actions", 'href="/join"', 'href="/login"', "/privacy", "How we use your data")


def test_a_visitor_sees_no_login_or_sign_up_buttons_anywhere(site, client):
    park(site)
    for path in PUBLIC_PAGES:
        html = client.get(path).text
        assert client.get(path).status_code == 200
        for marker in LOGIN_SIGNUP_MARKERS:
            assert marker not in html, (path, marker)


def test_with_members_switched_on_the_buttons_and_the_privacy_link_are_back(site, client):
    park(site, members=True)
    html = client.get("/albums/").text
    assert "Sign Up" in html and ">Log in<" in html and 'href="/privacy"' in html


def test_the_join_welcome_and_privacy_routes_do_not_exist(site, client):
    park(site)
    assert client.get("/join").status_code == 404
    assert client.post("/join", data={"email": "a@example.com"}).status_code == 404  # not even a CSRF complaint
    assert client.get("/welcome").status_code == 404 and client.get("/privacy").status_code == 404
    park(site, members=True)
    assert client.get("/join").status_code == 200 and client.get("/privacy").status_code == 200


def test_the_login_page_still_exists_so_an_admin_can_reach_it_by_its_address(site, client):
    park(site)
    assert client.get("/login").status_code == 200


# ---- who can log in -------------------------------------------------------------------------------------------------

def test_a_member_who_is_logged_in_is_logged_out_when_sign_up_is_parked_but_an_admin_stays(site, client, sent):
    member = site.test_client()
    join(member, email="pat@example.com", full_name="Pat Plain", student_number="PATPAT001")
    sign_in(client, level="admin")
    assert member.get("/me").status_code == 200 and client.get("/me").status_code == 200
    park(site)
    assert member.get("/me").status_code == 302 and "/login" in member.get("/me").headers["Location"]
    assert "account--avatar" not in member.get("/albums/").text
    assert client.get("/me").status_code == 200 and client.get("/admin/members").status_code == 200
    park(site, members=True)
    assert member.get("/me").status_code == 200  # switch it back on and their session works again: nothing was lost


def collect_mail(app, sent):
    """sign_in() replaces the test mailer with a do-nothing one: put the collecting one back."""
    app.extensions["mailer"] = lambda to, subject, text: sent.append((to, subject, text))


def request_login(client, email):
    return client.post("/login", data={"email": email, "csrf": csrf_of(client, "/login")})


def test_a_login_email_is_sent_only_to_admins_while_sign_up_is_parked(site, client, sent):
    join(site.test_client(), email="pat@example.com", full_name="Pat Plain", student_number="PATPAT001")
    sign_in(client, email="boss@example.com", level="admin")
    collect_mail(site, sent)
    park(site)
    before = len(sent)
    other = site.test_client()
    page = request_login(other, "pat@example.com")
    assert page.status_code == 200 and len(sent) == before  # the same neutral answer, but nothing is sent
    assert request_login(other, "nobody@example.com").text.replace("nobody@example.com", "X") == page.text.replace("pat@example.com", "X")
    request_login(other, "boss@example.com")
    assert len(sent) == before + 1 and sent[-1][0] == "boss@example.com"


def test_an_admin_can_log_in_on_a_new_device_with_the_emailed_code_while_parked(site, client, sent):
    sign_in(client, email="boss@example.com", level="admin")
    collect_mail(site, sent)
    park(site)
    device = site.test_client()
    request_login(device, "boss@example.com")
    r = device.post("/login/code", data={"email": "boss@example.com", "code": code_in(sent), "csrf": csrf_of(device, "/login")})
    assert r.status_code == 302 and device.get("/admin/members").status_code == 200


def test_a_member_cannot_log_in_even_with_a_code_sent_before_the_switch_went_off(site, client, sent):
    join(site.test_client(), email="pat@example.com", full_name="Pat Plain", student_number="PATPAT001")
    device = site.test_client()
    request_login(device, "pat@example.com")  # a real code, emailed while members could log in
    code = code_in(sent)
    park(site)
    r = device.post("/login/code", data={"email": "pat@example.com", "code": code, "csrf": csrf_of(device, "/login")})
    assert r.status_code == 400 and device.get("/me").status_code == 302


def test_a_member_cannot_log_in_with_an_emailed_link_while_parked(site, client, sent):
    from members_helpers import link_in
    join(site.test_client(), email="pat@example.com", full_name="Pat Plain", student_number="PATPAT001")
    device = site.test_client()
    request_login(device, "pat@example.com")
    token = link_in(sent)
    park(site)
    r = device.post(f"/login/{token}", data={"csrf": csrf_of(device, "/login")})
    assert r.status_code == 400 and device.get("/me").status_code == 302


# ---- likes ----------------------------------------------------------------------------------------------------------

LIKE_ROUTES = (("get", "/likes"), ("get", "/likes/strip"), ("post", "/likes"), ("post", "/likes/1"), ("get", "/highlights"),
               ("get", "/highlights/photos"))


def test_the_likes_routes_and_the_highlights_feed_do_not_exist_for_anyone(site, client, sent):
    sign_in(client, level="admin")
    park(site)
    for who in (client, site.test_client()):  # an admin, and a visitor (who used to be sent to the login page)
        for method, path in LIKE_ROUTES:
            r = getattr(who, method)(path, **({"json": {"add": [1]}} if (method, path) == ("post", "/likes") else {}))
            assert r.status_code == 404, (method, path, r.status_code)
    park(site, likes=True)
    assert client.get("/highlights").status_code == 200 and client.get("/likes").status_code == 200


LIKE_UI_MARKERS = ("likes-link", "like-sheet", "like-data", "js/likes.js", "alpine", "select-button", "like-mark", "tile-more",
                   "tile-menu", "gridTools", "menu-badge", 'href="/highlights"', "Liked", "Like this photo")


def test_an_admin_sees_no_like_interface_anywhere_while_likes_are_off(site, client, sent):
    sign_in(client, level="admin")
    execute(site, "INSERT INTO likes (user_id, photo_id) VALUES (1, 1)")
    park(site)
    for path in ("/", "/albums/", "/albums/oweek", "/photo/1"):
        html = client.get(path).text
        assert client.get(path).status_code == 200
        for marker in LIKE_UI_MARKERS:
            assert marker not in html, (path, marker)
    html = client.get("/albums/oweek").text
    assert 'popovertarget="drawer"' in html and 'href="/admin/albums"' in html and "account--avatar" in html  # the admin menu is there


def test_the_like_interface_returns_when_likes_are_switched_on(site, client, sent):
    sign_in(client, level="admin")
    park(site, likes=True)
    html = client.get("/albums/oweek").text
    for marker in ("likes-link", "like-sheet", "js/likes.js", "select-button", "like-mark", "gridTools"):
        assert marker in html, marker


def test_the_admin_screens_that_read_likes_still_work(site, client, sent):
    sign_in(client, level="admin")
    execute(site, "INSERT INTO likes (user_id, photo_id) VALUES (1, 1)")
    park(site)
    assert client.get("/admin/highlights").status_code == 200
    html = client.get("/admin/albums/oweek").text
    assert "atile-likes" in html and "admin.example" not in html
    assert query(site, "SELECT COUNT(*) FROM likes")[0][0] == 1  # nothing was deleted: the likes are kept for later


def test_downloads_work_for_a_visitor_without_logging_in(site, client):
    park(site)
    html = client.get("/albums/oweek").text
    assert 'data-download="' in html and "Download photo" in client.get("/photo/1").text
