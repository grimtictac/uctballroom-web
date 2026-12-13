"""Joining the society: register (this device is logged in at once), then add a proof of payment
now or later. See docs/membership.md."""
import io
import logging
import re
import sqlite3
import time
from datetime import date
from pathlib import Path

from flask import (
    Blueprint,
    Response,
    abort,
    current_app,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from flask_login import current_user, login_required
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from PIL import Image, ImageOps, UnidentifiedImageError

from . import accounts
from .audit import record_action
from .db import get_db
from .security import RateLimit

bp = Blueprint("members", __name__)
log = logging.getLogger(__name__)

# In the order members see them. The stored value is the left-hand side.
LEVELS = [("beginner", "Beginner"), ("intermediate", "Intermediate"), ("advanced", "Advanced"),
          ("pre-bronze", "Pre-bronze"), ("bronze", "Bronze"), ("silver", "Silver"), ("gold", "Gold"),
          ("novice", "Novice")]
ROLES = [("lead", "Lead"), ("follow", "Follow"), ("both", "Both")]
KINDS = [("student", "Student"), ("non-student", "Non-student")]

MAX_NAME = 100
MAX_PDF = 5 * 1024 * 1024
PROOF_MAX_SIDE = 2000
PRIVACY_VERSION = 1  # the version of the "How we use your data" notice a new member accepts by ticking the box when joining
# Are photos of the member OK on the home page (the featured photos)? Group photos may still be used either way.
FEATURED_CHOICES = (("yes", "Yes, you can use photos of me"),
                    ("no", "No, please don't use photos of me. (Group photos may still be used.)"))
FEATURED_VALUE = {"yes": 1, "no": 0}
FEATURED_WORD = {1: "yes", 0: "no", None: ""}
STUDENT_NUMBER_RE = re.compile(r"^[A-Z]{6}[0-9]{3}$")  # UCT: 6 letters, 3 digits

ip_joins = RateLimit("joins", limit=10, window=3600)  # registrations per address per hour (a stall shares one address)

# Two invisible checks against form-filling bots, no outside service: a field only a bot fills in (people never
# see it), and a signed timestamp in the form, so a post that arrives faster than a person can type, or from a
# form older than a day, is turned away.
HONEYPOT = "website"


def _form_clock():
    return URLSafeTimedSerializer(current_app.config["SECRET_KEY"], salt="join-form")


def new_form_token():
    return _form_clock().dumps("join")


def form_problem(form):
    """Why this join post looks automated, or None. Returns (reason, message_for_a_person)."""
    if form.get(HONEYPOT):
        return "honeypot field filled", "Something went wrong. Please try again."
    try:
        _, issued = _form_clock().loads(form.get("form_token", ""), max_age=current_app.config["JOIN_FORM_MAX_AGE"],
                                        return_timestamp=True)
    except SignatureExpired:
        return "form expired", "This form has expired. Check your details and press Next again."
    except BadSignature:
        return "no valid form token", "Something went wrong. Please try again."
    if time.time() - issued.timestamp() < current_app.config["JOIN_MIN_SECONDS"]:
        return "submitted too fast", "That was quick! Please check your details and press Next again."
    return None


def form_token_for(form):
    """The token to put in the form again after an error: keep the original so the clock isn't restarted."""
    try:
        _form_clock().loads(form.get("form_token", ""), max_age=current_app.config["JOIN_FORM_MAX_AGE"])
        return form["form_token"]
    except (BadSignature, KeyError):
        return new_form_token()


# Routes that do not exist while sign-up is parked (MEMBERS_ENABLED off): the answer is the same "not found" as any unknown address.
PARKED_ROUTES = ("members.join", "members.welcome", "members.privacy")


@bp.before_app_request
def sign_up_is_parked():
    if request.endpoint in PARKED_ROUTES and not current_app.config["MEMBERS_ENABLED"]:
        abort(404)


@bp.app_context_processor
def reminders():
    """What a logged-in member still has to do, for the banner under the header. Each item is left
    out on the page where it's done, and the banner can be dismissed for the browser session."""
    if (not current_user.is_authenticated or session.get("reminders_dismissed")
            or request.endpoint in ("members.me", "members.welcome")):  # pages that ask for it already
        return {"reminders": []}
    items = []
    membership = current_membership(get_db(), current_user.id)
    if current_app.config["PROOF_UPLOAD_ENABLED"] and membership and not membership["proof_type"]:
        items.append(("Add your proof of payment", url_for("members.me") + "#proof"))
    return {"reminders": items}


@bp.post("/reminders/dismiss")
def dismiss_reminders():
    session["reminders_dismissed"] = True
    record_action(get_db(), "reminders.dismissed")
    get_db().commit()
    log.info("User %s dismissed the reminders banner",
             current_user.id if current_user.is_authenticated else "(logged out)")
    back = request.form.get("next") or "/"
    return redirect(back if back.startswith("/") and not back.startswith("//") else "/")


@bp.app_template_filter("initials")
def initials(name):
    """'Thandi Nkosi' -> 'TN', 'Sam' -> 'S'. Shown in the header's profile circle."""
    words = (name or "").split()
    return ((words[0][0] + (words[-1][0] if len(words) > 1 else "")) if words else "?").upper()


def this_year():
    return date.today().year


class BadProof(ValueError):
    pass


def process_proof(data, filename):
    """Returns (content_type, filename, bytes). Images are re-encoded: smaller, and any hidden
    metadata (such as location) is dropped. PDFs are kept as they are."""
    stem = re.sub(r"[^\w.-]+", "_", Path(filename or "").stem, flags=re.ASCII).strip("._")[:80] or "proof"
    if data.startswith(b"%PDF-"):
        if len(data) > MAX_PDF:
            raise BadProof("PDFs can be at most 5 MB.")
        return "application/pdf", f"{stem}.pdf", data
    try:
        img = Image.open(io.BytesIO(data))
        img.load()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError):
        raise BadProof("Upload a screenshot, photo or PDF.") from None
    img = ImageOps.exif_transpose(img).convert("RGB")
    img.thumbnail((PROOF_MAX_SIDE, PROOF_MAX_SIDE))
    out = io.BytesIO()
    img.save(out, "WEBP", quality=80)
    return "image/webp", f"{stem}.webp", out.getvalue()


def read_details(form, with_email):
    """Validate the registration fields. Returns (values, errors)."""
    v = {
        "full_name": " ".join((form.get("full_name") or "").split())[:MAX_NAME + 1],
        "kind": form.get("kind") or "",
        "student_number": re.sub(r"\s", "", form.get("student_number") or "").upper(),
        "phone": " ".join((form.get("phone") or "").split()),
        "level": form.get("level") or "",
        "role": form.get("role") or "",
        "featured_ok": form.get("featured_ok") or "",
    }
    errors = {}
    if with_email:
        v["email"] = (form.get("email") or "").strip()
        if not accounts.normalise_email(v["email"]):
            errors["email"] = "Enter a valid email address."
    if not v["full_name"]:
        errors["full_name"] = "Enter your name."
    elif len(v["full_name"]) > MAX_NAME:
        errors["full_name"] = "That name is too long."
    if v["kind"] not in dict(KINDS):
        errors["kind"] = "Choose student or non-student."
    if v["kind"] == "student":
        if not STUDENT_NUMBER_RE.match(v["student_number"]):
            errors["student_number"] = "Student numbers are 6 letters and 3 digits."
    else:
        v["student_number"] = ""
    digits = re.sub(r"\D", "", v["phone"])
    if not 9 <= len(digits) <= 15 or not re.fullmatch(r"[+\d\s()-]+", v["phone"]):
        errors["phone"] = "Enter a phone number."
    if v["level"] not in dict(LEVELS):
        errors["level"] = "Choose your level."
    if v["role"] not in dict(ROLES):
        errors["role"] = "Choose lead, follow or both."
    if v["featured_ok"] and v["featured_ok"] not in FEATURED_VALUE:
        errors["featured_ok"] = "Choose yes or no."
    return v, errors


def read_proof(errors):
    upload = request.files.get("proof")
    if not current_app.config["PROOF_UPLOAD_ENABLED"] or not upload or not upload.filename:
        return None
    try:
        return process_proof(upload.read(), upload.filename)
    except BadProof as e:
        errors["proof"] = str(e)
        return None


def save_proof(conn, membership_id, proof):
    content_type, filename, data = proof
    conn.execute(
        "INSERT INTO proofs (membership_id, content_type, filename, data) VALUES (?, ?, ?, ?) "
        "ON CONFLICT(membership_id) DO UPDATE SET content_type = excluded.content_type, "
        "filename = excluded.filename, data = excluded.data, uploaded_at = datetime('now')",
        (membership_id, content_type, filename, data))


def describe_proof(proof):
    return f"proof {proof[0]} {len(proof[2]) // 1024} KB" if proof else "no proof"


def student_number_taken(conn, number, user_id=None):
    return number and conn.execute(
        "SELECT 1 FROM users WHERE student_number = ? AND id IS NOT ?", (number, user_id)).fetchone()


def form_context(**kw):
    return {"levels": LEVELS, "roles": ROLES, "kinds": KINDS, "featured_choices": FEATURED_CHOICES, **kw}


@bp.route("/join", methods=["GET", "POST"])
def join():
    if current_user.is_authenticated:
        return redirect(url_for("members.me"))
    if request.method == "GET":
        return render_template("members/join.html", **form_context(v={}, errors={}, form_token=new_form_token()))

    problem = form_problem(request.form)
    if problem:
        reason, message = problem
        log.info("Join turned away (%s): %s", request.remote_addr, reason)
        v, _ = read_details(request.form, with_email=True)
        return render_template("members/join.html", **form_context(
            v=v, errors={"form": message}, form_token=form_token_for(request.form))), 400

    v, errors = read_details(request.form, with_email=True)
    conn = get_db()
    email = accounts.normalise_email(v.get("email"))
    if email and not errors:
        known = conn.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
        if known:
            # Never log a new device in on an email alone: prove it's yours first.
            log.info("Join with the email of user %s (%s): sending a login code instead",
                     known["id"], email)
            accounts.send_login(known["id"], email)
            record_action(conn, "join.known_email", user_id=known["id"])
            conn.commit()
            return render_template("auth/sent.html", email=email, known=True)
    if student_number_taken(conn, v["student_number"]):
        errors["student_number"] = "This student number is already registered. Log in with the email you used."
    if not v["featured_ok"]:  # joining needs an answer (either one); the details page can leave it for later
        errors["featured_ok"] = "Please choose whether we can use photos of you on the home page."
    v["privacy"] = bool(request.form.get("privacy"))
    if not v["privacy"]:
        errors["privacy"] = "Please confirm that you have read how the site uses your data."
    if not errors and not ip_joins.allow(request.remote_addr):
        errors["form"] = "Too many registrations from this connection. Try again later."
    if errors:
        log.info("Join rejected (%s): %s", email or v.get("email"),
                 ", ".join(f"{k}: {msg}" for k, msg in errors.items()))
        return render_template("members/join.html", **form_context(
            v=v, errors=errors, form_token=form_token_for(request.form))), 400

    try:
        user_id = conn.execute(
            "INSERT INTO users (email, full_name, phone, student_number, level, role, privacy_version, privacy_accepted_at, "
            "featured_ok, featured_ok_at) VALUES (?, ?, ?, ?, ?, ?, ?, datetime('now'), ?, datetime('now'))",
            (email, v["full_name"], v["phone"], v["student_number"] or None, v["level"], v["role"],
             PRIVACY_VERSION, FEATURED_VALUE[v["featured_ok"]])).lastrowid
        conn.execute("INSERT INTO memberships (user_id, year, kind) VALUES (?, ?, ?)",
                     (user_id, this_year(), v["kind"]))
        record_action(conn, "member.joined", user_id=user_id, kind=v["kind"], level=v["level"], role=v["role"])
        record_action(conn, "privacy.accepted", user_id=user_id, version=PRIVACY_VERSION, where="join")
        record_action(conn, "member.featured_choice", user_id=user_id, answer=v["featured_ok"], where="join")
        conn.commit()
    except sqlite3.IntegrityError:  # someone registered the same email or number a moment ago
        conn.rollback()
        log.info("Join lost a race: %s or its student number was registered a moment ago", email)
        errors["form"] = "That email or student number was just registered. Try logging in."
        return render_template("members/join.html", **form_context(
            v=v, errors=errors, form_token=form_token_for(request.form))), 400
    log.info("User %s joined (%s): %s, level %s, role %s", user_id, email, v["kind"], v["level"], v["role"])
    accounts.log_in(user_id, "joined")
    accounts.send_welcome(user_id, email)  # a failed email must not undo the registration
    # The welcome step only asks about payment, so without proof uploads (#87) joining ends here.
    return redirect(url_for("members.welcome" if current_app.config["PROOF_UPLOAD_ENABLED"] else "pages.home"))


@bp.get("/privacy")
def privacy():
    """How the site uses members' data."""
    return render_template("members/privacy.html", contact=current_app.config["PRIVACY_CONTACT"])


@bp.route("/welcome", methods=["GET", "POST"])
@login_required
def welcome():
    """Straight after joining: welcome; have you paid? Upload the proof now, or later."""
    conn = get_db()
    membership = current_membership(conn, current_user.id)
    if not current_app.config["PROOF_UPLOAD_ENABLED"] or not membership or membership["proof_type"]:
        return redirect(url_for("pages.home"))
    errors = {}
    if request.method == "POST":
        if request.form.get("paid") != "yes":
            log.info("User %s will add their proof later", current_user.id)
            return redirect(url_for("pages.home"))
        proof = read_proof(errors)
        if proof:
            save_proof(conn, membership["id"], proof)
            record_action(conn, "member.proof_added")
            conn.commit()
            log.info("User %s added their proof after joining: %s", current_user.id, describe_proof(proof))
            return redirect(url_for("pages.home"))
        errors.setdefault("proof", "Choose your screenshot or PDF.")
    return render_template("members/welcome.html", membership=membership, errors=errors,
                           first_name=(current_user["full_name"] or "").split()[0]), 400 if errors else 200


def current_membership(conn, user_id):
    return conn.execute(
        "SELECT m.*, p.content_type AS proof_type, p.uploaded_at AS proof_uploaded_at FROM memberships m "
        "LEFT JOIN proofs p ON p.membership_id = m.id WHERE m.user_id = ? AND m.year = ?",
        (user_id, this_year())).fetchone()


def render_me(status=200, **kw):
    conn = get_db()
    user = conn.execute("SELECT * FROM users WHERE id = ?", (current_user.id,)).fetchone()
    membership = current_membership(conn, current_user.id)
    v = kw.pop("v", None) or {**dict(user), "kind": membership["kind"] if membership else "",
                               "student_number": user["student_number"] or "",
                               "featured_ok": FEATURED_WORD[user["featured_ok"]]}
    return render_template("members/me.html", **form_context(
        user=user, membership=membership, year=this_year(), v=v, errors=kw.pop("errors", {}), **kw)), status


@bp.get("/me")
@login_required
def me():
    return render_me(saved=request.args.get("saved") == "1")


@bp.post("/me")
@login_required
def save():
    conn = get_db()
    membership = current_membership(conn, current_user.id)
    v, errors = read_details(request.form, with_email=False)
    proof = read_proof(errors)
    if student_number_taken(conn, v["student_number"], current_user.id):
        errors["student_number"] = "This student number is registered to another account."
    if errors:
        log.info("Profile save rejected for user %s: %s", current_user.id,
                 ", ".join(f"{k}: {msg}" for k, msg in errors.items()))
        return render_me(400, v=v, errors=errors)
    before = conn.execute("SELECT * FROM users WHERE id = ?", (current_user.id,)).fetchone()
    changed = [f for f in ("full_name", "phone", "level", "role") if before[f] != v[f]]
    if (before["student_number"] or "") != v["student_number"]:
        changed.append("student_number")
    if membership and membership["kind"] != v["kind"]:
        changed.append("kind")
    conn.execute(
        "UPDATE users SET full_name = ?, phone = ?, student_number = ?, level = ?, role = ?, "
        "updated_at = datetime('now') WHERE id = ?",
        (v["full_name"], v["phone"], v["student_number"] or None, v["level"], v["role"], current_user.id))
    if membership:
        conn.execute("UPDATE memberships SET kind = ? WHERE id = ?", (v["kind"], membership["id"]))
        membership_id = membership["id"]
    else:  # a member from an earlier year registering again
        membership_id = conn.execute("INSERT INTO memberships (user_id, year, kind) VALUES (?, ?, ?)",
                                     (current_user.id, this_year(), v["kind"])).lastrowid
    if proof:
        save_proof(conn, membership_id, proof)
        record_action(conn, "member.proof_added")
    if v["featured_ok"] and FEATURED_VALUE[v["featured_ok"]] != before["featured_ok"]:  # left blank: no change
        conn.execute("UPDATE users SET featured_ok = ?, featured_ok_at = datetime('now') WHERE id = ?",
                     (FEATURED_VALUE[v["featured_ok"]], current_user.id))
        record_action(conn, "member.featured_choice", answer=v["featured_ok"], where="details")
    record_action(conn, "member.profile_saved", fields=changed)
    conn.commit()
    log.info("User %s saved their profile: %s%s; %s", current_user.id,
             "changed " + ", ".join(changed) if changed else "no detail changes",
             "" if membership else f"; registered for {this_year()} as {v['kind']}", describe_proof(proof))
    return redirect(url_for("members.me", saved=1))


@bp.get("/me/proof")
@login_required
def own_proof():
    membership = current_membership(get_db(), current_user.id) or abort(404)
    record_action(get_db(), "member.proof_viewed")
    get_db().commit()
    log.info("User %s viewed their own proof", current_user.id)
    return proof_response(membership["id"])


def proof_response(membership_id):
    row = get_db().execute("SELECT content_type, filename, data FROM proofs WHERE membership_id = ?",
                           (membership_id,)).fetchone() or abort(404)
    return Response(row["data"], mimetype=row["content_type"], headers={
        "Cache-Control": "private, no-store",
        "Content-Disposition": f'inline; filename="{row["filename"]}"',
    })
