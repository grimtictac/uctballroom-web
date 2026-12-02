import re

from members_helpers import csrf_of, execute, join, query

from app.members import PRIVACY_VERSION


def test_the_join_form_needs_the_privacy_tick_box(app, client, sent):
    page = client.get("/join").text
    assert 'name="privacy"' in page and 'href="/privacy"' in page and "how the site uses my data" in page
    r = join(client, privacy="")
    assert r.status_code == 400 and "Please confirm that you have read how the site uses your data." in r.text
    assert query(app, "SELECT COUNT(*) FROM users")[0][0] == 0
    assert 'value="Sam Dancer"' in r.text or "Sam Dancer" in r.text  # what they typed is kept
    assert 'name="privacy" value="1" checked' not in r.text  # and the box is still unticked


def test_the_tick_box_stays_ticked_when_something_else_is_wrong(app, client, sent):
    r = join(client, level="not-a-level")
    assert r.status_code == 400 and 'name="privacy" value="1" checked' in r.text


def test_joining_records_that_the_notice_was_accepted_and_which_version(app, client, sent):
    join(client)
    row = query(app, "SELECT privacy_version, privacy_accepted_at FROM users")[0]
    assert row["privacy_version"] == PRIVACY_VERSION and re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d", row["privacy_accepted_at"])
    assert "Read how the site uses your data" not in client.get("/albums/").text  # no reminder for someone who ticked it


def test_the_privacy_page_is_public_and_says_what_is_recorded(app, client):
    page = client.get("/privacy")
    assert page.status_code == 200
    for must in ("How we use your data", "What we record", "Who can see it", "How long we keep it", "180 days", "90 days"):
        assert must in page.text
    assert "OK, I've read it" not in page.text  # a visitor has nothing to accept
    assert 'href="/privacy"' in client.get("/albums/").text  # linked from the footer


def test_the_contact_comes_from_the_environment(app, client):
    assert "emailing the committee" in client.get("/privacy").text
    app.config["PRIVACY_CONTACT"] = "data@example.org"
    assert 'href="mailto:data@example.org"' in client.get("/privacy").text


def test_a_member_who_has_not_accepted_is_reminded_until_they_do(app, client, sent):
    join(client)
    execute(app, "UPDATE users SET privacy_version = NULL, privacy_accepted_at = NULL")  # a member from before the notice
    banner = client.get("/albums/").text
    assert "Read how the site uses your data" in banner and 'href="/privacy"' in banner
    page = client.get("/privacy").text
    assert "OK, I've read it" in page and "Read how the site uses your data" not in page  # no reminder on the page itself
    client.post("/privacy/accept", data={"csrf": csrf_of(client, "/privacy")})
    assert query(app, "SELECT privacy_version FROM users")[0][0] == PRIVACY_VERSION
    assert "Read how the site uses your data" not in client.get("/albums/").text
    assert "OK, I've read it" not in client.get("/privacy").text
    last = query(app, "SELECT action, detail FROM events WHERE action = 'privacy.accepted' ORDER BY id DESC")[0]
    assert '"where": "page"' in last["detail"]


def test_a_new_version_of_the_notice_asks_everyone_again(app, client, sent, monkeypatch):
    join(client)
    assert "Read how the site uses your data" not in client.get("/albums/").text
    monkeypatch.setattr("app.members.PRIVACY_VERSION", PRIVACY_VERSION + 1)
    assert "Read how the site uses your data" in client.get("/albums/").text


def test_accepting_needs_a_login_and_csrf(app, client, sent):
    r = client.post("/privacy/accept", data={})
    assert r.status_code in (302, 400)
    join(client)
    assert client.post("/privacy/accept", data={"csrf": "wrong"}).status_code == 400
