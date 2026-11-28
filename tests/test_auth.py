from members_helpers import code_in, csrf_of, execute, join, link_in, logged_in, query

from app.accounts import hash_secret


def request_login(client, email="sam@example.com"):
    return client.post("/login", data={"email": email, "csrf": csrf_of(client, "/login")})


def new_device(app):
    return app.test_client()


def test_known_and_unknown_emails_get_the_same_answer(app, client, sent):
    join(client)
    other = new_device(app)
    a = request_login(other, "sam@example.com").text.replace("sam@example.com", "X")
    b = request_login(other, "nobody@example.com").text.replace("nobody@example.com", "X")
    assert a == b
    assert [m[0] for m in sent] == ["sam@example.com", "sam@example.com"]


def test_only_hashes_are_stored(app, client, sent):
    join(client)
    request_login(new_device(app))
    token = link_in(sent)
    rows = query(app, "SELECT token_hash, code_hash FROM login_tokens")
    assert rows[0]["token_hash"] == hash_secret(token)
    assert code_in(sent) not in rows[0]["code_hash"]
    session_hashes = [r[0] for r in query(app, "SELECT token_hash FROM sessions")]
    assert len(session_hashes) == 1 and all(len(h) == 64 for h in session_hashes)


def test_link_get_does_not_consume_and_post_logs_in_once(app, client, sent):
    join(client)
    other = new_device(app)
    request_login(other)
    token = link_in(sent)
    page = other.get(f"/login/{token}")
    assert page.status_code == 200 and other.get(f"/login/{token}").status_code == 200  # scanners are harmless
    assert not logged_in(other)
    r = other.post(f"/login/{token}", data={"csrf": csrf_of(other, f"/login/{token}")})
    assert r.status_code == 302 and logged_in(other)
    third = new_device(app)
    assert third.post(f"/login/{token}", data={"csrf": csrf_of(third, "/login")}).status_code == 400


def test_logging_in_elsewhere_confirms_the_email(app, client, sent):
    join(client)
    assert query(app, "SELECT email_verified_at FROM users")[0][0] is None
    other = new_device(app)
    request_login(other)
    r = other.post(f"/login/{link_in(sent)}", data={"csrf": csrf_of(other, "/login")})
    assert r.headers["Location"] == "/"  # logged in: to the home page
    assert query(app, "SELECT email_verified_at FROM users")[0][0] is not None


def test_expired_link_and_code_are_rejected(app, client, sent):
    join(client)
    other = new_device(app)
    request_login(other)
    execute(app, "UPDATE login_tokens SET expires_at = datetime('now', '-1 minute')")
    r = other.post("/login/code", data={"email": "sam@example.com", "code": code_in(sent),
                                        "csrf": csrf_of(other, "/login")})
    assert r.status_code == 400 and not logged_in(other)
    token = link_in(sent)
    assert other.post(f"/login/{token}", data={"csrf": csrf_of(other, "/login")}).status_code == 400


def test_wrong_codes_lock_that_code_after_a_few_tries(app, client, sent):
    join(client)
    other = new_device(app)
    request_login(other)
    right = code_in(sent)
    wrong = "000000" if right != "000000" else "111111"
    for _ in range(5):
        r = other.post("/login/code", data={"email": "sam@example.com", "code": wrong,
                                            "csrf": csrf_of(other, "/login")})
        assert r.status_code == 400
    r = other.post("/login/code", data={"email": "sam@example.com", "code": right,
                                        "csrf": csrf_of(other, "/login")})
    assert r.status_code == 400 and not logged_in(other)


def test_login_emails_are_capped_per_hour(app, client, sent):
    join(client)  # the welcome email doesn't count
    other = new_device(app)
    for _ in range(6):
        request_login(other)
    assert len(sent) == 1 + 5


def test_logout_ends_only_this_device(app, client, sent):
    join(client)
    other = new_device(app)
    request_login(other)
    other.post("/login/code", data={"email": "sam@example.com", "code": code_in(sent),
                                    "csrf": csrf_of(other, "/login")})
    assert logged_in(client) and logged_in(other)
    client.post("/logout", data={"csrf": csrf_of(client, "/me")})
    assert not logged_in(client) and logged_in(other)


def test_links_use_the_configured_address_not_the_host_header(app, client, sent):
    app.config["BASE_URL"] = "https://www.uctballroom.co.za"
    client.get("/join", headers={"Host": "evil.example"})
    join(client)
    assert "https://www.uctballroom.co.za/login" in sent[-1][2]  # the welcome email
    request_login(new_device(app))
    assert "https://www.uctballroom.co.za/login/" in sent[-1][2]


def test_login_actions_are_logged(app, client, sent, caplog):
    caplog.set_level("INFO", logger="app")
    join(client)
    other = new_device(app)
    request_login(other, "nobody@example.com")
    request_login(other, "sam@example.com")
    other.post("/login/code", data={"email": "sam@example.com", "code": "000000" if code_in(sent) != "000000"
                                    else "111111", "csrf": csrf_of(other, "/login")})
    other.post("/login/code", data={"email": "sam@example.com", "code": code_in(sent),
                                    "csrf": csrf_of(other, "/login")})
    text = caplog.text
    for line in ("unknown email (nobody@example.com)", "Login asked for user 1 (sam@example.com)",
                 "Sent login email to user 1", "Wrong code for user 1 (try 1 of 5)",
                 "User 1 entered a correct code", "User 1 confirmed their email", "User 1 logged in on a new device"):
        assert line in text, line
