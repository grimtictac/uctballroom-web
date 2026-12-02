import io
from datetime import date

from members_helpers import code_in, csrf_of, execute, join, logged_in, png, query
from PIL import Image

from app.members import LEVELS

YEAR = date.today().year


def test_join_page_lists_levels_in_the_societys_order(client):
    html = client.get("/join").text
    positions = [html.index(f'value="{value}"') for value, _ in LEVELS]
    assert positions == sorted(positions)
    assert [label for _, label in LEVELS] == ["Beginner", "Intermediate", "Advanced", "Pre-bronze", "Bronze",
                                              "Silver", "Gold", "Novice"]
    assert "competitive" not in html.lower()


def test_joining_creates_an_account_and_logs_this_device_in(app, client, sent):
    r = join(client)
    assert r.status_code == 302 and r.headers["Location"].endswith("/welcome")
    user = query(app, "SELECT * FROM users")[0]
    assert (user["email"], user["full_name"], user["student_number"], user["level"], user["role"]) == \
        ("sam@example.com", "Sam Dancer", "DNCSAM001", "beginner", "both")
    assert user["email_verified_at"] is None
    m = query(app, "SELECT * FROM memberships")[0]
    assert (m["user_id"], m["year"], m["kind"], m["approved_at"]) == (user["id"], YEAR, "student", None)
    assert logged_in(client)
    assert [s[0] for s in sent] == ["sam@example.com"]  # the welcome email
    assert "/login" in sent[0][2] and "code" not in sent[0][1]  # explains logging in; nothing that expires
    assert "Sam Dancer" in client.get("/me").text


def test_failed_email_does_not_undo_the_registration(app, client):
    def broken(*_):
        raise OSError("mail is down")
    app.extensions["mailer"] = broken
    assert join(client).status_code == 302
    assert logged_in(client) and len(query(app, "SELECT id FROM users")) == 1


def test_device_stays_logged_in_after_the_browser_session_ends(app, client, sent):
    join(client)
    client.delete_cookie("session")  # browser closed: only the year-long remember cookie is left
    assert logged_in(client)


def test_known_email_on_a_new_device_is_not_logged_in(app, client, sent):
    join(client)
    other = app.test_client()
    r = join(other, email="SAM@example.com", student_number="OTHERS001")
    assert r.status_code == 200 and "already joined" in r.text
    assert not logged_in(other)
    assert len(query(app, "SELECT id FROM users")) == 1
    assert len(sent) == 2 and sent[-1][0] == "sam@example.com"
    # The emailed code logs the new device in.
    page = other.post("/login/code", data={"email": "sam@example.com", "code": code_in(sent),
                                           "csrf": csrf_of(other, "/login")})
    assert page.status_code == 302 and logged_in(other)


def test_student_number_can_only_be_registered_once(app, client, sent):
    join(client)
    r = join(app.test_client(), email="someone@example.com", student_number="DNC SAM 001")
    assert r.status_code == 400 and "already registered" in r.text


def test_non_students_need_no_student_number(app, client, sent):
    assert join(client, kind="non-student", student_number="").status_code == 302
    assert query(app, "SELECT student_number FROM users")[0][0] is None
    assert query(app, "SELECT kind FROM memberships")[0][0] == "non-student"


def test_invalid_choices_are_rejected(app, client, sent):
    for bad in ({"level": "champion"}, {"role": "leader"}, {"kind": "staff"}, {"phone": "12"},
                {"full_name": " "}, {"email": "not-an-email"}, {"kind": "student", "student_number": ""},
                {"student_number": "ABC12345"}, {"student_number": "ABCDEFG01"}):
        r = join(app.test_client(), **bad)
        assert r.status_code == 400, bad
    assert query(app, "SELECT COUNT(*) FROM users")[0][0] == 0


def test_join_needs_csrf(app, client):
    client.get("/join")
    r = client.post("/join", data={"email": "sam@example.com"})
    assert r.status_code == 400


def test_proof_images_are_reencoded_without_metadata(app, client, sent):
    assert join(client, proof=png(exif_gps=True)).status_code == 302
    row = query(app, "SELECT content_type, filename, data FROM proofs")[0]
    assert row["content_type"] == "image/webp" and row["filename"] == "Screenshot_2026-11-25.webp"
    img = Image.open(io.BytesIO(row["data"]))
    assert img.format == "WEBP" and not img.getexif()
    r = client.get("/me/proof")
    assert r.status_code == 200 and r.mimetype == "image/webp" and "no-store" in r.headers["Cache-Control"]


def test_pdf_proofs_are_kept_and_capped(app, client, sent):
    pdf = b"%PDF-1.4\n" + b"x" * 100
    assert join(client, proof=(io.BytesIO(pdf), "eft.pdf")).status_code == 302
    assert query(app, "SELECT data FROM proofs")[0][0] == pdf
    big = b"%PDF-1.4\n" + b"x" * (5 * 1024 * 1024)
    r = join(app.test_client(), email="b@example.com", student_number="BBBBBB001", proof=(io.BytesIO(big), "big.pdf"))
    assert r.status_code == 400 and "5 MB" in r.text


def test_other_files_are_rejected_as_proof(app, client, sent):
    r = join(client, proof=(io.BytesIO(b"hello"), "notes.txt"))
    assert r.status_code == 400 and query(app, "SELECT COUNT(*) FROM proofs")[0][0] == 0
    assert 'value="yes" checked' in r.text  # the upload stays open to try again


def test_welcome_step_asks_whether_they_have_paid(app, client, sent):
    join(client, full_name="Thandi van der Merwe")
    page = client.get("/welcome").text
    assert "Welcome, Thandi" in page
    assert "sam@example.com" in page and "Have you paid on PeopleSoft?" in page
    assert 'class="reminders"' not in page  # one thing at a time
    r = client.post("/welcome", data={"paid": "no", "csrf": csrf_of(client, "/welcome")})
    assert r.headers["Location"] == "/"
    assert ">Add your proof of payment<" in client.get("/").text  # the banner takes over


def test_welcome_step_for_non_students_asks_about_eft(app, client, sent):
    join(client, kind="non-student", student_number="")
    assert "Have you paid by EFT?" in client.get("/welcome").text


def test_welcome_step_upload_goes_home_and_is_not_shown_again(app, client, sent):
    r = join(client, proof=png())
    assert r.headers["Location"] == "/"
    assert query(app, "SELECT COUNT(*) FROM proofs")[0][0] == 1
    assert client.get("/welcome").headers["Location"] == "/"


def test_welcome_step_needs_a_file_for_yes(app, client, sent):
    join(client)
    r = client.post("/welcome", data={"paid": "yes", "csrf": csrf_of(client, "/welcome")})
    assert r.status_code == 400 and "Choose your screenshot or PDF" in r.text


def test_join_form_has_no_proof_field(client):
    assert 'name="proof"' not in client.get("/join").text


def test_me_needs_a_login(client):
    r = client.get("/me")
    assert r.status_code == 302 and "/login" in r.headers["Location"]


def test_member_can_edit_details_and_replace_proof(app, client, sent):
    join(client)
    data = {"full_name": "Sam D", "kind": "student", "student_number": "DNCSAM001", "phone": "+27 82 000 0000",
            "level": "bronze", "role": "lead", "csrf": csrf_of(client, "/me"), "proof": png()}
    r = client.post("/me", data=data, content_type="multipart/form-data")
    assert r.status_code == 302
    user = query(app, "SELECT full_name, level, role, phone FROM users")[0]
    assert tuple(user) == ("Sam D", "bronze", "lead", "+27 82 000 0000")
    assert query(app, "SELECT COUNT(*) FROM proofs")[0][0] == 1


def test_returning_member_registers_for_the_new_year(app, client, sent):
    join(client)
    execute(app, "UPDATE memberships SET year = year - 1, approved_at = datetime('now')")
    assert "Not registered for" in client.get("/me").text
    data = {"full_name": "Sam", "kind": "student", "student_number": "DNCSAM001", "phone": "0821234567",
            "level": "silver", "role": "both", "csrf": csrf_of(client, "/me")}
    client.post("/me", data=data)
    assert [tuple(r) for r in query(app, "SELECT year, approved_at IS NULL FROM memberships ORDER BY year")] == \
        [(YEAR - 1, 0), (YEAR, 1)]


def test_no_approval_status_or_whatsapp_on_the_member_page(app, client, sent):
    app.config["WHATSAPP_INVITE_URL"] = "https://chat.whatsapp.com/example"
    join(client)
    execute(app, "UPDATE memberships SET approved_at = datetime('now')")
    html = client.get("/me").text
    assert "chat.whatsapp.com" not in html and "approv" not in html.lower()


def test_a_visitor_sees_log_in_and_sign_up_in_the_header(client):
    html = client.get("/").text
    assert 'class="visitor-login" href="/login">Log in</a>' in html
    assert 'class="btn btn-primary btn-sm" href="/join">Sign Up</a>' in html
    assert "Your profile" not in html


def test_the_header_does_not_repeat_the_page_you_are_on(client):
    join_page = client.get("/join").text
    assert ">Log in</a>" in join_page and ">Sign Up</a>" not in join_page
    login_page = client.get("/login").text
    assert ">Sign Up</a>" in login_page and ">Log in</a>" not in login_page


def test_header_shows_the_profile_circle_instead_once_logged_in(app, client, sent):
    join(client, full_name="Thandi van der Merwe")
    html = client.get("/").text
    assert 'href="/me" aria-label="Your profile">TM</a>' in html
    assert ">Log in<" not in html and ">Sign Up<" not in html


def test_reminders_banner(app, client, sent):
    assert 'class="reminders"' not in client.get("/").text  # logged out: nothing
    join(client)
    home = client.get("/albums/").text
    assert ">Add your proof of payment<" in home and "Confirm your email" not in home
    assert ">Add your proof of payment<" not in client.get("/me").text
    client.post("/reminders/dismiss", data={"csrf": csrf_of(client, "/me"), "next": "/albums/"})
    assert 'class="reminders"' not in client.get("/albums/").text  # dismissed for this browser session


def test_reminders_go_once_done(app, client, sent):
    join(client, proof=png())
    assert 'class="reminders"' not in client.get("/albums/").text


def test_dismiss_only_redirects_within_the_site(app, client, sent):
    join(client)
    r = client.post("/reminders/dismiss", data={"csrf": csrf_of(client, "/me"), "next": "//evil.example/"})
    assert r.headers["Location"] == "/"


def test_join_and_profile_actions_are_logged(app, client, sent, caplog):
    caplog.set_level("INFO", logger="app")
    join(app.test_client(), phone="12")
    join(client, proof=png())
    data = {"full_name": "Sam D", "kind": "student", "student_number": "DNCSAM001", "phone": "0821234567",
            "level": "bronze", "role": "both", "csrf": csrf_of(client, "/me")}
    client.post("/me", data=data)
    text = caplog.text
    for line in ("Join rejected (sam@example.com): phone: Enter a phone number.",
                 "User 1 joined (sam@example.com): student, level beginner, role both",
                 "Sent welcome email to user 1 (sam@example.com)",
                 "User 1 added their proof after joining: proof image/webp",
                 "User 1 saved their profile: changed full_name, phone, level; no proof"):
        assert line in text, line
    assert "082 123 4567" not in text  # phone numbers stay out of the logs


def test_logout_everywhere_command(app, client, sent):
    join(client)
    other = app.test_client()
    join(other, email="b@example.com", student_number="BBBBBB001")
    runner = app.test_cli_runner()
    assert "No member" in runner.invoke(args=["logout-everywhere", "nobody@example.com"]).output
    assert "Give an email" in runner.invoke(args=["logout-everywhere"]).output
    r = runner.invoke(args=["logout-everywhere", "SAM@example.com"])
    assert r.exit_code == 0 and "1 sessions" in r.output
    assert not logged_in(client) and logged_in(other)  # only that member
    assert runner.invoke(args=["logout-everywhere", "--all"]).exit_code == 0
    assert not logged_in(other)


# ---- Proof of payment is switched off for now (#87) ----------------------------------------------------------------

def test_the_proof_upload_is_off_unless_the_environment_turns_it_on(monkeypatch, tmp_path):
    from app import create_app
    monkeypatch.delenv("PROOF_UPLOAD_ENABLED", raising=False)
    assert create_app({"TESTING": True, "DATABASE": str(tmp_path / "a.db")}).config["PROOF_UPLOAD_ENABLED"] is False
    monkeypatch.setenv("PROOF_UPLOAD_ENABLED", "1")
    assert create_app({"TESTING": True, "DATABASE": str(tmp_path / "b.db")}).config["PROOF_UPLOAD_ENABLED"] is True


def test_joining_without_the_proof_upload_goes_straight_home(app, client, sent):
    app.config["PROOF_UPLOAD_ENABLED"] = False
    r = join(client)
    assert r.status_code == 302 and r.headers["Location"] == "/"  # no welcome step asking about payment
    assert query(app, "SELECT COUNT(*) FROM users")[0][0] == 1 and logged_in(client)
    assert client.get("/welcome").status_code == 302 and client.get("/welcome").headers["Location"] == "/"


def test_nobody_is_asked_for_a_proof_when_it_is_off(app, client, sent):
    app.config["PROOF_UPLOAD_ENABLED"] = False
    join(client)
    for path in ("/", "/me", "/albums/"):
        html = client.get(path).text
        assert "proof of payment" not in html.lower() and "PeopleSoft" not in html and 'type="file"' not in html, path
    assert "Add your proof" not in client.get("/").text  # not even in the reminder banner


def test_a_proof_posted_to_your_details_is_ignored_when_it_is_off(app, client, sent):
    app.config["PROOF_UPLOAD_ENABLED"] = False
    join(client)
    page = client.get("/me").text
    data = {"csrf": csrf_of(client, "/me"), "full_name": "Sam Dancer", "kind": "student", "student_number": "dncsam001",
            "phone": "082 123 4567", "level": "beginner", "role": "both", "proof": png()}
    r = client.post("/me", data=data, content_type="multipart/form-data")
    assert r.status_code == 302 and "Your details" in page
    assert query(app, "SELECT COUNT(*) FROM proofs")[0][0] == 0


def test_an_existing_proof_is_kept_and_admins_can_still_see_it_when_the_upload_is_off(app, client, sent):
    join(client, proof=png())  # uploaded while the switch was on
    app.config["PROOF_UPLOAD_ENABLED"] = False
    assert query(app, "SELECT COUNT(*) FROM proofs")[0][0] == 1
    execute(app, "UPDATE users SET admin = 'admin'")
    assert client.get("/admin/members").status_code == 200  # the no-proof list is as it was
    assert client.get("/admin/members/1").status_code == 200
