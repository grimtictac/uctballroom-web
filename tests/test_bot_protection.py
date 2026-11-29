import re

from members_helpers import DETAILS, join, query


def page(client):
    html = client.get("/join").text
    return (re.search(r'name="csrf" value="([^"]+)"', html).group(1),
            re.search(r'name="form_token" value="([^"]+)"', html).group(1))


def post_join(client, **changes):
    csrf, token = page(client)
    data = {**DETAILS, "email": "sam@example.com", "csrf": csrf, "form_token": token, **changes}
    return client.post("/join", data=data)


def users(app):
    return query(app, "SELECT COUNT(*) FROM users")[0][0]


def test_the_join_form_has_a_hidden_field_and_a_signed_token(client):
    html = client.get("/join").text
    assert 'name="website"' in html and 'aria-hidden="true"' in html and 'tabindex="-1"' in html
    assert re.search(r'name="form_token" value="[^"]{20,}"', html)


def test_a_person_can_still_join(app, client, sent):
    assert post_join(client).status_code == 302
    assert users(app) == 1


def test_a_filled_hidden_field_is_turned_away(app, client, sent):
    r = post_join(client, website="https://spam.example")
    assert r.status_code == 400 and "Something went wrong" in r.text
    assert users(app) == 0 and not sent


def test_a_post_with_no_token_or_a_bad_token_is_turned_away(app, client, sent):
    for token in ("", "garbage", "x.y.z"):
        assert post_join(client, form_token=token).status_code == 400
    assert users(app) == 0 and not sent


def test_a_token_from_another_site_is_turned_away(app, client, sent):
    from itsdangerous import URLSafeTimedSerializer
    forged = URLSafeTimedSerializer("not-our-secret", salt="join-form").dumps("join")
    assert post_join(client, form_token=forged).status_code == 400
    assert users(app) == 0


def test_a_form_posted_faster_than_a_person_can_type_is_turned_away(app, client, sent):
    app.config["JOIN_MIN_SECONDS"] = 3
    r = post_join(client)
    assert r.status_code == 400 and "That was quick" in r.text
    assert users(app) == 0 and not sent


def test_the_retry_after_a_quick_post_keeps_the_same_clock_and_values(app, client, sent):
    app.config["JOIN_MIN_SECONDS"] = 3
    csrf, token = page(client)
    r = client.post("/join", data={**DETAILS, "email": "sam@example.com", "csrf": csrf, "form_token": token})
    assert 'value="Sam Dancer"' in r.text  # what they typed is still there
    assert f'name="form_token" value="{token}"' in r.text  # the clock was not restarted
    app.config["JOIN_MIN_SECONDS"] = 0  # time passes
    r = client.post("/join", data={**DETAILS, "email": "sam@example.com", "csrf": csrf, "form_token": token})
    assert r.status_code == 302 and users(app) == 1


def test_an_old_form_asks_the_person_to_press_next_again(app, client, sent):
    app.config["JOIN_FORM_MAX_AGE"] = -1  # every form is already too old
    r = post_join(client)
    assert r.status_code == 400 and "expired" in r.text
    assert users(app) == 0
    app.config["JOIN_FORM_MAX_AGE"] = 24 * 3600
    csrf = re.search(r'name="csrf" value="([^"]+)"', r.text).group(1)
    fresh = re.search(r'name="form_token" value="([^"]+)"', r.text).group(1)
    r = client.post("/join", data={**DETAILS, "email": "sam@example.com", "csrf": csrf, "form_token": fresh})
    assert r.status_code == 302  # the fresh token on the re-shown form works


def test_validation_errors_keep_the_original_token(app, client, sent):
    csrf, token = page(client)
    r = client.post("/join", data={**DETAILS, "email": "not-an-email", "csrf": csrf, "form_token": token})
    assert r.status_code == 400 and f'name="form_token" value="{token}"' in r.text


def test_the_limit_is_ten_joins_an_hour_from_one_address(app, sent):
    for i in range(10):
        c = app.test_client()
        assert join(c, email=f"u{i}@example.com", kind="non-student", student_number="", ip="9.9.9.9").status_code == 302
    c = app.test_client()
    r = join(c, email="late@example.com", kind="non-student", student_number="", ip="9.9.9.9")
    assert r.status_code == 400 and "Too many registrations" in r.text
    other = app.test_client()  # another address is not affected
    assert join(other, email="other@example.com", kind="non-student", student_number="", ip="8.8.8.8").status_code == 302
