import re
from datetime import date

from members_helpers import execute, join, png, query
from test_admin import sign_in

YEAR = date.today().year


def admin_client(app):
    c = app.test_client()
    sign_in(c)
    return c


def form_csrf(client, path):
    return re.search(r'name="csrf" value="([^"]+)"', client.get(path).text).group(1)


def test_member_pages_look_missing_to_a_plain_member(app, client, sent):
    join(client, proof=png())
    uid = query(app, "SELECT id FROM users")[0][0]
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


def test_list_groups_members_by_what_needs_doing(app, client, sent):
    join(client, email="old@example.com", full_name="Old Proof", student_number="OLDOLD001", proof=png())
    join(app.test_client(), email="new@example.com", full_name="New Proof", student_number="NEWNEW001", proof=png())
    join(app.test_client(), email="none@example.com", full_name="Aaron NoProof", student_number="NONONO001")
    join(app.test_client(), email="done@example.com", full_name="Done Deal", student_number="DONDON001", proof=png())
    execute(app, "UPDATE proofs SET uploaded_at = '2026-01-01 10:00:00' WHERE membership_id = 1")
    execute(app, "UPDATE proofs SET uploaded_at = '2026-01-01 09:00:00' WHERE membership_id = 2")  # earlier
    execute(app, "UPDATE memberships SET approved_at = datetime('now') WHERE user_id = 4")
    html = admin_client(app).get("/admin/members").text
    # (the admin who is looking is a member too, with no proof: hence 2 under "No proof yet")
    assert "Waiting for approval (2)" in html and "No proof yet (2)" in html and "Approved (1)" in html
    order = [html.index(n) for n in ("New Proof", "Old Proof", "Aaron NoProof", "Done Deal")]
    assert order == sorted(order)  # oldest proof first; then no proof; then approved
    assert "Proof uploaded" in html and "Student" in html
    for private in ("old@example.com", "OLDOLD001", "082 123 4567"):
        assert private not in html


def test_approving_moves_on_to_the_next_person_waiting(app, client, sent):
    join(client, email="a@example.com", full_name="First", student_number="AAAAAA001", proof=png())
    join(app.test_client(), email="b@example.com", full_name="Second", student_number="BBBBBB001", proof=png())
    join(app.test_client(), email="c@example.com", full_name="NoProof", student_number="CCCCCC001")
    execute(app, "UPDATE proofs SET uploaded_at = '2026-01-01 09:00:00' WHERE membership_id = 2")  # Second is older
    adm = admin_client(app)
    csrf = form_csrf(adm, "/admin/members")

    def approve(uid, flag="1"):
        return adm.post(f"/admin/members/{uid}/approve", data={"approve": flag, "csrf": csrf}).headers["Location"]

    assert approve(1) == f"/admin/members/2?year={YEAR}"  # the other person with a proof, not "NoProof"
    assert approve(2) == f"/admin/members?year={YEAR}"  # no one left waiting: back to the list
    assert approve(2, "0") == f"/admin/members/2?year={YEAR}"  # undoing stays on that member
    assert approve(3) == f"/admin/members/2?year={YEAR}"  # approving without a proof still moves on to who's waiting


def test_approving_shows_proof(app, client, sent):
    join(client, proof=png())
    uid = query(app, "SELECT id FROM users")[0][0]
    adm = admin_client(app)
    page = adm.get(f"/admin/members/{uid}").text
    assert "DNCSAM001" in page and f"/admin/members/{uid}/proof" in page
    assert adm.get(f"/admin/members/{uid}/proof").mimetype == "image/webp"
    csrf = form_csrf(adm, f"/admin/members/{uid}")
    assert adm.post(f"/admin/members/{uid}/approve", data={"approve": "1", "csrf": csrf}).status_code == 302
    assert query(app, "SELECT approved_by FROM memberships")[0][0] == str(query(app, "SELECT id FROM users WHERE admin IS NOT NULL")[0][0])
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


def test_admin_actions_are_logged(app, client, sent, caplog):
    caplog.set_level("INFO", logger="app")
    join(client, proof=png())
    uid = query(app, "SELECT id FROM users")[0][0]
    adm = admin_client(app)
    csrf = form_csrf(adm, f"/admin/members/{uid}")
    adm.get(f"/admin/members/{uid}/proof")
    adm.post(f"/admin/members/{uid}/approve", data={"approve": "1", "csrf": csrf})
    admin_id = query(app, "SELECT id FROM users WHERE admin IS NOT NULL")[0][0]
    for line in (f"Admin {admin_id} viewed the", f"proof of user {uid}",
                 f"Admin {admin_id} approved the", f"membership of user {uid}"):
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


def test_only_the_super_admin_sees_the_admins_page(app, client, sent):
    join(client)
    plain = admin_client(app)  # an ordinary admin
    for c in (client, plain):
        assert c.get("/admin/admins").status_code == 404
        assert c.post("/admin/admins", data={"email": "sam@example.com"}).status_code in (400, 404)
    assert "/admin/admins" not in plain.get("/albums/").text
    boss = app.test_client()
    sign_in(boss, email="boss@example.com", level="super")
    assert boss.get("/admin/admins").status_code == 200 and "/admin/admins" in boss.get("/albums/").text


def test_super_admin_appoints_and_removes_admins(app, client, sent, caplog):
    caplog.set_level("INFO", logger="app")
    join(client)
    boss = app.test_client()
    sign_in(boss, email="boss@example.com", level="super")
    page = boss.get("/admin/admins")
    assert 'value="sam@example.com"' in page.text and "Super admin" in page.text
    csrf = form_csrf(boss, "/admin/admins")
    assert "No member has that email" in boss.get(boss.post("/admin/admins", data={
        "email": "nobody@example.com", "csrf": csrf}).headers["Location"]).text
    boss.post("/admin/admins", data={"email": "SAM@example.com", "csrf": csrf})
    assert query(app, "SELECT admin FROM users WHERE email = 'sam@example.com'")[0][0] == "admin"
    assert client.get("/admin/members").status_code == 200  # in effect at once
    assert "made user 1 an admin" in caplog.text
    boss.post("/admin/admins", data={"email": "boss@example.com", "csrf": csrf})  # never touches 'super'
    assert query(app, "SELECT admin FROM users WHERE email = 'boss@example.com'")[0][0] == "super"
    boss_id = query(app, "SELECT id FROM users WHERE email = 'boss@example.com'")[0][0]
    boss.post(f"/admin/admins/{boss_id}/remove", data={"csrf": csrf})  # nor can it be removed here
    assert query(app, "SELECT admin FROM users WHERE id = ?", boss_id)[0][0] == "super"
    boss.post("/admin/admins/1/remove", data={"csrf": csrf})
    assert query(app, "SELECT admin FROM users WHERE id = 1")[0][0] is None
    assert client.get("/admin/members").status_code == 404
    assert "removed user 1 as an admin" in caplog.text
