import re

from members_helpers import join, png, query
from test_admin import sign_in
from werkzeug.security import generate_password_hash

PASSWORD = "correct horse battery"


def admin_client(app):
    app.config["ADMIN_PASSWORD_HASH"] = generate_password_hash(PASSWORD)
    c = app.test_client()
    sign_in(c, PASSWORD)
    return c


def form_csrf(client, path):
    return re.search(r'name="csrf" value="([^"]+)"', client.get(path).text).group(1)


def test_member_pages_look_missing_without_the_admin_password(app, client, sent):
    join(client, proof=png())
    uid = query(app, "SELECT id FROM users")[0][0]
    app.config["ADMIN_PASSWORD_HASH"] = generate_password_hash(PASSWORD)
    for path in ("/admin/members", f"/admin/members/{uid}", f"/admin/members/{uid}/proof"):
        assert client.get(path).status_code == 404  # a logged-in member is not an admin
    assert client.post(f"/admin/members/{uid}/approve", data={"approve": "1"}).status_code == 404


def test_tablet_list_shows_names_only(app, client, sent):
    join(client, proof=png())
    adm = admin_client(app)
    html = adm.get("/admin/members").text
    assert "Sam Dancer" in html
    for private in ("sam@example.com", "DNCSAM001", "082 123 4567"):
        assert private not in html


def test_approving_shows_proof(app, client, sent):
    join(client, proof=png())
    uid = query(app, "SELECT id FROM users")[0][0]
    adm = admin_client(app)
    page = adm.get(f"/admin/members/{uid}").text
    assert "DNCSAM001" in page and f"/admin/members/{uid}/proof" in page
    assert adm.get(f"/admin/members/{uid}/proof").mimetype == "image/webp"
    csrf = form_csrf(adm, f"/admin/members/{uid}")
    assert adm.post(f"/admin/members/{uid}/approve", data={"approve": "1", "csrf": csrf}).status_code == 302
    assert query(app, "SELECT approved_by FROM memberships")[0][0] == "admin"
    adm.post(f"/admin/members/{uid}/approve", data={"approve": "0", "csrf": csrf})
    assert query(app, "SELECT approved_at FROM memberships")[0][0] is None


def test_competitive_flag_and_email_correction(app, client, sent):
    join(client)
    uid = query(app, "SELECT id FROM users")[0][0]
    adm = admin_client(app)
    csrf = form_csrf(adm, f"/admin/members/{uid}")
    adm.post(f"/admin/members/{uid}/competitive", data={"competitive": "1", "csrf": csrf})
    adm.post(f"/admin/members/{uid}/email", data={"email": "Sam.Real@Example.com", "csrf": csrf})
    row = query(app, "SELECT competitive, email FROM users")[0]
    assert tuple(row) == (1, "sam.real@example.com")


def test_log_out_everywhere(app, client, sent):
    join(client)
    uid = query(app, "SELECT id FROM users")[0][0]
    adm = admin_client(app)
    adm.post(f"/admin/members/{uid}/logout-all", data={"csrf": form_csrf(adm, f"/admin/members/{uid}")})
    assert client.get("/me").status_code == 302


def test_admin_sign_in_keeps_a_member_login_on_the_same_device(app, client, sent):
    join(client)
    app.config["ADMIN_PASSWORD_HASH"] = generate_password_hash(PASSWORD)
    sign_in(client, PASSWORD)
    assert client.get("/me").status_code == 200 and client.get("/admin/members").status_code == 200


def test_admin_actions_are_logged(app, client, sent, caplog):
    caplog.set_level("INFO", logger="app")
    join(client, proof=png())
    uid = query(app, "SELECT id FROM users")[0][0]
    adm = admin_client(app)
    csrf = form_csrf(adm, f"/admin/members/{uid}")
    adm.get(f"/admin/members/{uid}/proof")
    adm.post(f"/admin/members/{uid}/approve", data={"approve": "1", "csrf": csrf})
    for line in ("Admin signed in from", "Admin viewed the", f"proof of user {uid}",
                 "Admin approved the", f"membership of user {uid}"):
        assert line in caplog.text, line


def test_set_super_admin_command(app, client, sent):
    join(client)
    join(app.test_client(), email="b@example.com", student_number="BBBBBB001")
    runner = app.test_cli_runner()
    assert "No member" in runner.invoke(args=["set-super-admin", "nobody@example.com"]).output
    assert runner.invoke(args=["set-super-admin", "SAM@example.com"]).exit_code == 0
    assert query(app, "SELECT email FROM users WHERE admin = 'super'")[0][0] == "sam@example.com"
    runner.invoke(args=["set-super-admin", "b@example.com"])  # replaces, never two
    assert [r[0] for r in query(app, "SELECT email FROM users WHERE admin = 'super'")] == ["b@example.com"]
    assert query(app, "SELECT admin FROM users WHERE email = 'sam@example.com'")[0][0] is None
