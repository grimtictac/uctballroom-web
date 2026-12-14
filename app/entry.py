"""The entrants' own medal-test sign-up: /test/medals/signup.

An entrant gives a name, email, phone, level and role, may name a partner, and may say they are available to partner. The email makes a
real account on the fly (or finds the one that has it) and the entry is made in the programme (app/programme). Nothing on the page says
whether the email was known: the entrant is emailed a private link to their own entry page either way, which is also what proves the
email is theirs. That link is signed, so it needs no login (members are parked), and anyone holding it can change that one entry.

Open only when SIGNUP_FORM_ENABLED is on and the coordinator has opened sign-ups (/admin/medals). The same bot checks as the old form
(app/signup.py): a hidden field, a signed timestamp, and a rate limit per address; the emailed links are also limited per email address.
"""
import logging
import re
import unicodedata

from flask import Blueprint, abort, current_app, redirect, render_template, request, url_for
from itsdangerous import BadSignature, URLSafeTimedSerializer

from . import accounts
from .audit import record_action
from .db import get_db
from .mail import mailer
from .members import LEVELS, MAX_NAME, ROLES
from .programme import commands as cmd
from .programme import queries
from .security import RateLimit
from .signup import form_problem, ip_signups, new_form_token

bp = Blueprint("entry", __name__)
log = logging.getLogger(__name__)

LEVEL_LABEL, ROLE_LABEL = dict(LEVELS), dict(ROLES)
LINK_DAYS = 120
email_links = RateLimit("entry-links", limit=5, window=3600)  # entry links emailed per address per hour


def signup_open(conn):
    row = conn.execute("SELECT value FROM settings WHERE key = 'medal_signup_open'").fetchone()
    return bool(row) and row["value"] == "1"


def _links():
    return URLSafeTimedSerializer(current_app.config["SECRET_KEY"], salt="medal-entry")


def entry_link(user_id):
    return accounts.base_url() + url_for("entry.mine", token=_links().dumps(user_id))


def _entrants(conn, comp_id, exclude_entry=None):
    """For the partner dropdown: [(entry id, 'Name (Level)')], everyone still in, by name."""
    users = queries.users_by_id(conn)
    rows = [(e["id"], f"{users[e['user_id']]['full_name']} ({LEVEL_LABEL.get(e['level'], e['level'])})")
            for e in queries.entries(conn, comp_id, live_only=True) if e["id"] != exclude_entry and e["user_id"] in users]
    return sorted(rows, key=lambda r: r[1].lower())


def read_form(form):
    """(values to show again, {field: message})."""
    v = {"name": " ".join((form.get("name") or "").split()), "email": (form.get("email") or "").strip(),
         "phone": " ".join((form.get("phone") or "").split()), "level": form.get("level") or "", "role": form.get("role") or "",
         "available": form.get("available") == "1", "partner_entry": form.get("partner_entry", type=int),
         "partner_text": " ".join((form.get("partner_text") or "").split())}
    errors = {}
    if not v["name"]:
        errors["name"] = "Please enter your name."
    elif len(v["name"]) > MAX_NAME:
        errors["name"] = f"Please keep your name under {MAX_NAME} characters."
    elif any(unicodedata.category(c).startswith("C") for c in v["name"]):
        errors["name"] = "Please use only letters, numbers and ordinary punctuation in your name."
    if not accounts.normalise_email(v["email"]):
        errors["email"] = "Enter a valid email address."
    digits = re.sub(r"\D", "", v["phone"])
    if not 9 <= len(digits) <= 15 or not re.fullmatch(r"[+\d\s()-]+", v["phone"]):
        errors["phone"] = "Enter a phone number."
    if v["level"] not in LEVEL_LABEL:
        errors["level"] = "Choose your level."
    if v["role"] not in ROLE_LABEL:
        errors["role"] = "Choose lead, follow or both."
    return v, errors


def page(conn, v=None, errors=None, form_token=None, status=200):
    comp = queries.programme(conn)
    return render_template("signup/entry.html", v=v or {}, errors=errors or {}, levels=LEVELS, roles=ROLES,
                           entrants=_entrants(conn, comp["id"]), form_token=form_token or new_form_token(), state="form"), status


def send_link(user_id, email):
    """Email the private link; a failure is logged and never shown (so the page cannot tell whether the address is known)."""
    if not email_links.allow(email):
        log.info("Entry link not sent to user %s: too many for that address", user_id)
        return
    text = ("Thanks for signing up for the UCT Ballroom medal test.\n\nThis is your own page. You can change your partner or "
            f"withdraw there:\n\n{entry_link(user_id)}\n\nKeep the link to yourself: anyone who has it can change your entry.\n")
    try:
        mailer()(email, "Your UCT Ballroom medal test entry", text)
    except Exception:
        log.exception("Could not send the entry link to user %s", user_id)


@bp.route("/test/medals/signup", methods=["GET", "POST"])
def form():
    if not current_app.config["SIGNUP_FORM_ENABLED"]:
        abort(404)
    conn = get_db()
    if not signup_open(conn):
        return render_template("signup/entry.html", state="closed")
    if request.method == "GET":
        if request.args.get("sent"):
            return render_template("signup/entry.html", state="sent")
        return page(conn)

    problem = form_problem(request.form)
    if problem:
        reason, message = problem
        log.info("Entry form turned away (%s): %s", request.remote_addr, reason)
        v, _ = read_form(request.form)
        return page(conn, v, {"form": message}, request.form.get("form_token") if reason == "form expired" else None, 400)
    v, errors = read_form(request.form)
    if errors:
        return page(conn, v, errors, request.form.get("form_token"), 400)
    if not ip_signups.allow(request.remote_addr):
        log.info("Entry form turned away (%s): too many from this address", request.remote_addr)
        return page(conn, v, {"form": "Too many sign-ups from this connection. Please try again later."}, request.form.get("form_token"), 429)

    email = accounts.normalise_email(v["email"])
    comp = queries.programme(conn)
    user = conn.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
    try:
        if user:  # their account is left as it is: an unproven email address must not change it
            user_id = user["id"]
        else:
            user_id = conn.execute(
                "INSERT INTO users (email, full_name, phone, level, role) VALUES (?, ?, ?, ?, ?)",
                (email, v["name"], v["phone"], v["level"], v["role"])).lastrowid
            record_action(conn, "member.joined", user_id=user_id, kind="entrant", level=v["level"], role=v["role"])
        if not conn.execute("SELECT 1 FROM programme_entries WHERE programme_id = ? AND user_id = ? AND withdrawn = 0",
                            (comp["id"], user_id)).fetchone():
            entry_id = cmd.create_entry(conn, user_id, comp["id"], user_id, v["level"])
            if v["available"]:
                cmd.set_available(conn, user_id, entry_id, True)
            if v["partner_entry"]:
                cmd.name_partner(conn, user_id, entry_id, target=v["partner_entry"])
            elif v["partner_text"]:
                cmd.name_partner(conn, user_id, entry_id, text=v["partner_text"])
        conn.commit()
    except cmd.ProgrammeError as e:
        conn.rollback()
        return page(conn, v, {"form": str(e)}, request.form.get("form_token"), 400)
    log.info("Medal sign-up for user %s", user_id)
    send_link(user_id, email)
    return redirect(url_for("entry.form", sent=1))  # a refresh must not submit it again


def _user_entry(conn, token):
    """(user, the live entry or None) for a link; a bad or old link is a 404."""
    try:
        user_id = _links().loads(token, max_age=LINK_DAYS * 86400)
    except BadSignature:
        abort(404)
    user = conn.execute("SELECT id, full_name, level FROM users WHERE id = ?", (user_id,)).fetchone()
    if not user:
        abort(404)
    comp = queries.programme(conn)
    entry = conn.execute("SELECT * FROM programme_entries WHERE programme_id = ? AND user_id = ? AND withdrawn = 0",
                         (comp["id"], user_id)).fetchone()
    return user, comp, entry


@bp.get("/test/medals/signup/entry/<token>")
def mine(token):
    if not current_app.config["SIGNUP_FORM_ENABLED"]:
        abort(404)
    conn = get_db()
    user, comp, entry = _user_entry(conn, token)
    if not entry:
        return render_template("signup/entry.html", state="withdrawn", user=user)
    users = queries.users_by_id(conn)
    namings = conn.execute("SELECT * FROM programme_namings WHERE entry_id = ? ORDER BY id", (entry["id"],)).fetchall()
    partners = [{"id": n["id"], "label": users[_entry_user(conn, n["target_entry_id"])]["full_name"] if n["target_entry_id"] else n["text"] or n["identifier"]}
                for n in namings]
    events = [r["name"] for r in conn.execute(
        "SELECT ev.name FROM programme_event_dancers d JOIN programme_events ev ON ev.id = d.event_id WHERE d.entry_id = ? ORDER BY ev.id",
        (entry["id"],))]
    return render_template("signup/entry.html", state="mine", user=user, entry=entry, level=LEVEL_LABEL.get(entry["level"], entry["level"]),
                           partners=partners, events=events, entrants=_entrants(conn, comp["id"], exclude_entry=entry["id"]),
                           message=request.args.get("msg", ""), token=token)


@bp.post("/test/medals/signup/entry/<token>")
def act(token):
    """What an entrant can do on their own page: change or take back their partner, say whether they are available, or withdraw."""
    if not current_app.config["SIGNUP_FORM_ENABLED"]:
        abort(404)
    conn = get_db()
    user, _, entry = _user_entry(conn, token)
    if not entry:
        abort(404)
    what, form = request.form.get("do"), request.form
    try:
        if what == "partner":
            target, text = form.get("partner_entry", type=int), form.get("partner_text", "")
            namings = conn.execute("SELECT id FROM programme_namings WHERE entry_id = ?", (entry["id"],)).fetchall()
            for n in namings[1:]:  # one partner here: the coordinator can add more
                cmd.unname_partner(conn, user["id"], n["id"])
            if namings:
                cmd.change_partner(conn, user["id"], namings[0]["id"], text=text, target=target)
            else:
                cmd.name_partner(conn, user["id"], entry["id"], text=text, target=target)
            done = "Your partner is saved."
        elif what == "remove":
            for n in conn.execute("SELECT id FROM programme_namings WHERE entry_id = ?", (entry["id"],)).fetchall():
                cmd.unname_partner(conn, user["id"], n["id"])
            done = "Your partner is taken off."
        elif what == "available":
            cmd.set_available(conn, user["id"], entry["id"], form.get("available") == "1")
            done = "Saved."
        elif what == "withdraw":
            cmd.withdraw(conn, user["id"], entry["id"])
            done = "You are withdrawn."
        else:
            abort(400)
        conn.commit()
    except cmd.ProgrammeError as e:
        conn.rollback()
        done = str(e)
    return redirect(url_for("entry.mine", token=token, msg=done))


def _entry_user(conn, entry_id):
    return conn.execute("SELECT user_id FROM programme_entries WHERE id = ?", (entry_id,)).fetchone()["user_id"]
