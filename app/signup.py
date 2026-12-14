"""The medal sign-up form (a test version at /test/medals/signup/old): a name and a level, appended as a row to the society's Google Sheet.

The sheet is the only record (there is no copy in our database yet), so a submission that cannot be written is NOT thanked: the person is
told to try again and the failure is logged without their name. Switched off unless SIGNUP_FORM_ENABLED=1; while it is off the address
answers "not found" like any unknown one. Against form-filling bots it has no outside service: a hidden field only a bot fills in, a signed
timestamp (too fast, or too old, is turned away; the same settings as the join form) and a per-address rate limit.

The route is outside the CSRF check, like the anonymous counter: a visitor has no session (so no cookie is set), the signed form token is
what ties a post to a form we served, and the worst a forged post can do is add one row from the visitor's own address, rate limited.
"""
import logging
import time
import unicodedata

from flask import Blueprint, abort, current_app, redirect, render_template, request, url_for
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from .members import LEVELS
from .security import RateLimit
from .sheets import SheetsError, a1_tab, get_sheets

bp = Blueprint("signup", __name__)
log = logging.getLogger(__name__)

HEADER = ["Name", "Level"]
MAX_NAME = 100
HONEYPOT = "website"
LEVEL_NAMES = [label for _, label in LEVELS]  # saved as the wording people see: "Pre-bronze", not "pre-bronze"
ip_signups = RateLimit("signups", limit=60, window=3600)  # per address per hour: a stall or a society room shares one address


def _clock():
    return URLSafeTimedSerializer(current_app.config["SECRET_KEY"], salt="signup-form")


def new_form_token():
    return _clock().dumps("medals")


def form_problem(form):
    """Why this post looks automated, or None: (reason for the log, message for a person)."""
    if form.get(HONEYPOT):
        return "honeypot field filled", "Something went wrong. Please try again."
    try:
        _, issued = _clock().loads(form.get("form_token", ""), max_age=current_app.config["JOIN_FORM_MAX_AGE"], return_timestamp=True)
    except SignatureExpired:
        return "form expired", "This form has expired. Check your details and press Sign up again."
    except BadSignature:
        return "no valid form token", "Something went wrong. Please try again."
    if time.time() - issued.timestamp() < current_app.config["JOIN_MIN_SECONDS"]:
        return "submitted too fast", "That was quick! Please check your details and press Sign up again."
    return None


def read_entry(form):
    """(values to show again, {field: message}). The name is tidied: spaces collapsed, anything that is not printable text refused."""
    name = " ".join((form.get("name") or "").split())
    level = form.get("level") or ""
    errors = {}
    if not name:
        errors["name"] = "Please enter your name."
    elif len(name) > MAX_NAME:
        errors["name"] = f"Please keep your name under {MAX_NAME} characters."
    elif any(unicodedata.category(c).startswith("C") for c in name):
        errors["name"] = "Please use only letters, numbers and ordinary punctuation in your name."
    if level not in LEVEL_NAMES:
        errors["level"] = "Please choose your level."
    return {"name": name, "level": level}, errors


def _tab(sheets):
    """The first tab's name, looked up once and kept; a failed write forgets it, in case the tab was renamed."""
    ext = current_app.extensions
    if "signup_tab" not in ext:
        tabs = sheets.info()[1]
        if not tabs:
            raise SheetsError("The sheet has no tabs.")
        ext["signup_tab"] = tabs[0]
    return ext["signup_tab"]


def save_entry(entry):
    """Append the row, writing the header first if the sheet is empty. Raises SheetsError."""
    sheets = get_sheets()
    ext = current_app.extensions
    try:
        tab = _tab(sheets)
        if not ext.get("signup_header_ok"):
            if not sheets.read(f"{a1_tab(tab)}!A1:B1"):
                sheets.append(tab, HEADER)
            ext["signup_header_ok"] = True
        sheets.append(tab, [entry["name"], entry["level"]])
    except SheetsError:
        ext.pop("signup_tab", None)
        ext.pop("signup_header_ok", None)
        raise


def page(entry=None, errors=None, form_token=None, status=200):
    return render_template("signup/medals.html", v=entry or {}, errors=errors or {}, levels=LEVEL_NAMES,
                           form_token=form_token or new_form_token(), thanks=False), status


@bp.route("/test/medals/signup/old", methods=["GET", "POST"])
def medals_old():
    if not current_app.config["SIGNUP_FORM_ENABLED"]:
        abort(404)
    if request.method == "GET":
        if request.args.get("thanks"):
            return render_template("signup/medals.html", thanks=True, v={}, errors={}, levels=LEVEL_NAMES, form_token="")
        return page()

    problem = form_problem(request.form)
    if problem:
        reason, message = problem
        log.info("Sign-up turned away (%s): %s", request.remote_addr, reason)
        entry, _ = read_entry(request.form)
        return page(entry, {"form": message}, request.form.get("form_token") if reason == "form expired" else None, 400)

    entry, errors = read_entry(request.form)
    if errors:
        return page(entry, errors, request.form.get("form_token"), 400)
    if not ip_signups.allow(request.remote_addr):
        log.info("Sign-up turned away (%s): too many from this address", request.remote_addr)
        return page(entry, {"form": "Too many sign-ups from this connection. Please try again later."}, request.form.get("form_token"), 429)

    try:
        save_entry(entry)
    except SheetsError as e:  # no name or level in the log: it is personal information
        log.error("Sign-up could not be written to the sheet: %s", e)
        return page(entry, {"form": "Sorry, we couldn't save that. Please try again in a minute."}, request.form.get("form_token"), 503)
    log.info("Sign-up written to the sheet (level %s)", entry["level"])
    return redirect(url_for("signup.medals_old", thanks=1))  # a refresh must not submit it again
