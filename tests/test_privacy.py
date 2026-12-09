import re

from members_helpers import csrf_of, join, query

from app.members import FEATURED_CHOICES, PRIVACY_VERSION


def test_the_join_form_needs_the_privacy_tick_box(app, client, sent):
    page = client.get("/join").text
    assert 'name="privacy"' in page and 'href="/privacy"' in page and "how the site uses my data" in page
    r = join(client, privacy="")
    assert r.status_code == 400 and "Please confirm that you have read how the site uses your data." in r.text
    assert query(app, "SELECT COUNT(*) FROM users")[0][0] == 0
    assert 'name="privacy" value="1" checked' not in r.text  # and the box is still unticked


def test_the_tick_box_stays_ticked_when_something_else_is_wrong(app, client, sent):
    r = join(client, level="not-a-level")
    assert r.status_code == 400 and 'name="privacy" value="1" checked' in r.text


def test_joining_records_that_the_notice_was_accepted_and_which_version(app, client, sent):
    join(client)
    row = query(app, "SELECT privacy_version, privacy_accepted_at FROM users")[0]
    assert row["privacy_version"] == PRIVACY_VERSION and re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d", row["privacy_accepted_at"])


def test_the_privacy_page_is_public_and_short(app, client):
    page = client.get("/privacy")
    assert page.status_code == 200
    body = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", page.text.split("<h1>")[1].split("</div>")[0]))
    assert "We track how albums and photos are viewed, to see what is most popular." in body
    assert "ask a committee member" in body and "@" not in body  # no address on the internet to attract spam
    assert 'href="/privacy"' in client.get("/albums/").text  # linked from the footer


def test_an_address_is_shown_only_if_one_is_set(app, client):
    app.config["PRIVACY_CONTACT"] = "data@example.org"
    assert 'href="mailto:data@example.org"' in client.get("/privacy").text


def test_there_is_no_reminder_banner_and_no_accept_step(app, client, sent):
    join(client)
    execute_null = "UPDATE users SET privacy_version = NULL, privacy_accepted_at = NULL"
    from members_helpers import execute
    execute(app, execute_null)  # a member from before the notice
    for path in ("/albums/", "/me", "/privacy"):
        assert "Read how the site uses your data" not in client.get(path).text, path
    assert client.post("/privacy/accept", data={"csrf": csrf_of(client, "/me")}).status_code in (404, 405)
    assert "OK, I've read it" not in client.get("/privacy").text


# ---- the photos-on-the-home-page choice -----------------------------------------------------------------------------

def test_the_join_form_has_the_photos_dropdown_with_a_placeholder_and_two_answers(app, client):
    page = client.get("/join").text
    select = page.split('<select id="featured_ok"')[1].split("</select>")[0]
    assert "Photos of me on the home page" in page and " required" in page.split('id="featured_ok"')[1].split(">")[0]
    assert '<option value="" selected disabled>Choose&hellip;</option>' in select  # a placeholder that cannot be submitted
    assert [m.group(1) for m in re.finditer(r'<option value="(\w*)"', select)] == ["", "yes", "no"]
    for _, label in FEATURED_CHOICES:
        assert label.replace("'", "&#39;") in select
    assert "Yes, you can use photos of me" in select and "No, please don&#39;t use photos of me. (Group photos may still be used.)" in select


def test_joining_needs_an_answer_either_answer(app, client, sent):
    r = join(client, featured_ok="")
    assert r.status_code == 400 and "Please choose whether we can use photos of you on the home page." in r.text
    assert query(app, "SELECT COUNT(*) FROM users")[0][0] == 0
    assert join(client, featured_ok="maybe").status_code == 400  # not an option
    assert join(client, featured_ok="no").status_code == 302  # a no is a perfectly good answer
    assert query(app, "SELECT featured_ok FROM users")[0][0] == 0


def test_the_choice_is_kept_on_the_form_when_something_else_is_wrong(app, client, sent):
    r = join(client, featured_ok="no", level="not-a-level")
    assert r.status_code == 400 and '<option value="no" selected>' in r.text


def test_the_answer_is_stored_with_the_date_and_recorded(app, client, sent):
    join(client, featured_ok="yes")
    row = query(app, "SELECT featured_ok, featured_ok_at FROM users")[0]
    assert row["featured_ok"] == 1 and re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d", row["featured_ok_at"])
    ev = query(app, "SELECT user_id, detail FROM events WHERE action = 'member.featured_choice'")
    assert [(e["user_id"], e["detail"]) for e in ev] == [(1, '{"answer": "yes", "where": "join"}')]


def test_existing_members_are_not_asked_and_count_as_unknown_not_yes(app, client, sent):
    from members_helpers import execute
    join(client)
    execute(app, "UPDATE users SET featured_ok = NULL, featured_ok_at = NULL")  # a member from before the question
    row = query(app, "SELECT featured_ok FROM users")[0]
    assert row["featured_ok"] is None
    page = client.get("/me").text
    select = page.split('<select id="featured_ok"')[1].split("</select>")[0]
    assert '<option value="" selected>Choose&hellip;</option>' in select and "disabled" not in select  # may be left for later


def details(client, **changes):
    data = {"csrf": csrf_of(client, "/me"), "full_name": "Sam Dancer", "kind": "student", "student_number": "dncsam001",
            "phone": "082 123 4567", "level": "beginner", "role": "both", "featured_ok": "", **changes}
    return client.post("/me", data=data)


def test_a_member_can_answer_or_change_it_on_their_details_page(app, client, sent):
    from members_helpers import execute
    join(client)
    execute(app, "UPDATE users SET featured_ok = NULL, featured_ok_at = NULL")
    assert details(client).status_code == 302 and query(app, "SELECT featured_ok FROM users")[0][0] is None  # left blank: unchanged
    details(client, featured_ok="no")
    assert query(app, "SELECT featured_ok FROM users")[0][0] == 0
    assert '<option value="no" selected>' in client.get("/me").text
    details(client, featured_ok="yes")
    assert query(app, "SELECT featured_ok FROM users")[0][0] == 1
    details(client, featured_ok="yes")  # no change: not recorded again
    answers = [e["detail"] for e in query(app, "SELECT detail FROM events WHERE action = 'member.featured_choice' ORDER BY id")]
    assert answers == ['{"answer": "yes", "where": "join"}', '{"answer": "no", "where": "details"}', '{"answer": "yes", "where": "details"}']
    assert details(client, featured_ok="maybe").status_code == 400 and query(app, "SELECT featured_ok FROM users")[0][0] == 1


def test_the_answer_shows_on_the_members_admin_page(app, client, sent):
    from members_helpers import execute
    from test_admin import sign_in
    pat = app.test_client()
    join(pat, email="pat@example.com", full_name="Pat Plain", student_number="PATPAT001", featured_ok="no")
    join(app.test_client(), email="yes@example.com", full_name="Yes Person", student_number="YESYES001", featured_ok="yes", ip="5.5.5.5")
    join(app.test_client(), email="old@example.com", full_name="Old Member", student_number="OLDOLD001", ip="6.6.6.6")
    execute(app, "UPDATE users SET featured_ok = NULL, featured_ok_at = NULL WHERE email = 'old@example.com'")
    sign_in(client, level="super")
    ids = {r["email"]: r["id"] for r in query(app, "SELECT id, email FROM users")}
    no = client.get(f"/admin/members/{ids['pat@example.com']}").text
    assert "Photos on the home page" in no and "<strong>No</strong>" in no and "group photos may still be used" in no
    assert ">Yes<" in client.get(f"/admin/members/{ids['yes@example.com']}").text.replace(" ", "") or "Yes" in client.get(f"/admin/members/{ids['yes@example.com']}").text
    assert "Not asked" in client.get(f"/admin/members/{ids['old@example.com']}").text


def test_the_join_page_has_no_payment_step_while_proof_uploads_are_off(app, client):
    app.config["PROOF_UPLOAD_ENABLED"] = False
    page = client.get("/join").text
    assert 'class="steps"' not in page and "Payment" not in page
    app.config["PROOF_UPLOAD_ENABLED"] = True  # it is there again when the proof upload comes back
    page = client.get("/join").text
    assert 'class="steps"' in page and "Payment" in page and "Your details" in page


def test_the_privacy_tick_box_label_is_one_piece_and_the_box_keeps_its_size(app, client):
    page = client.get("/join").text
    box = page.split('name="privacy"')[1].split("</label>")[0]
    assert "<span>I've read <a " in box and "how the site uses my data</a></span>" in box  # one flex item, so the text flows
    css = client.get("/static/css/site.css").text
    assert ':not([type="checkbox"])' in css  # the text-field style must not stretch a tick box across the form
