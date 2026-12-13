"""Logging in on a new device: email -> link or 6-digit code -> logged in. No passwords."""
import logging

from flask import Blueprint, redirect, render_template, request, url_for
from flask_login import current_user

from . import accounts
from .audit import record_action
from .db import get_db
from .security import RateLimit

bp = Blueprint("auth", __name__)
log = logging.getLogger(__name__)

ip_emails = RateLimit("login-emails", limit=10, window=3600)  # login emails requested per address
ip_codes = RateLimit("login-codes", limit=20, window=600)  # codes tried per address


def may_log_in(user_id):
    row = get_db().execute("SELECT admin FROM users WHERE id = ?", (user_id,)).fetchone()
    return bool(row) and accounts.may_log_in(row)


def finish_login(user_id, method):
    """Log this device in, unless it already is (e.g. confirming the email on the device that joined)."""
    if not may_log_in(user_id):  # sign-up is parked: only admins can log in
        log.info("Login refused for user %s: members are not logging in at the moment", user_id)
        return render_template("auth/invalid.html"), 400
    if not (current_user.is_authenticated and current_user.id == user_id):
        accounts.log_in(user_id, method)
    return redirect(url_for("pages.home"))


@bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("members.me"))
    if request.method == "GET":
        return render_template("auth/login.html")
    email = accounts.normalise_email(request.form.get("email"))
    if not email:
        log.info("Login asked with an invalid email address")
        return render_template("auth/login.html", error="Enter a valid email address."), 400
    if ip_emails.allow(request.remote_addr):
        user = get_db().execute("SELECT id, admin FROM users WHERE email = ?", (email,)).fetchone()
        if user and not accounts.may_log_in(user):
            log.info("Login asked for user %s (%s): members cannot log in at the moment, nothing sent", user["id"], email)
        elif user:
            log.info("Login asked for user %s (%s)", user["id"], email)
            accounts.send_login(user["id"], email)
            record_action(get_db(), "login.requested", user_id=user["id"])
            get_db().commit()
        else:
            log.info("Login asked for an unknown email (%s): nothing sent", email)
    else:
        log.info("Login email not sent: %s asked for too many in the last hour", request.remote_addr)
    # The same answer for known and unknown addresses.
    return render_template("auth/sent.html", email=email)


@bp.post("/login/code")
def code():
    email = accounts.normalise_email(request.form.get("email"))
    if not email:
        return redirect(url_for("auth.login"))
    user_id = None
    if ip_codes.allow(request.remote_addr):
        user = get_db().execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
        if not user:
            log.info("Code entered for an unknown email (%s)", email)
        user_id = user and accounts.redeem_code(user["id"], request.form.get("code"))
    else:
        log.info("Code not checked: %s tried too many codes in the last 10 minutes", request.remote_addr)
    if not user_id:
        return render_template("auth/sent.html", email=email,
                               error="That code didn't work. Check it, or get a new one."), 400
    return finish_login(user_id, "code")


@bp.get("/login/<token>")
def confirm(token):
    # Opening the link never logs in by itself: email security scanners open links before people do.
    return render_template("auth/confirm.html", token=token)


@bp.post("/login/<token>")
def consume(token):
    user_id = accounts.redeem_link(token)
    if not user_id:
        return render_template("auth/invalid.html"), 400
    return finish_login(user_id, "link")


@bp.post("/logout")
def logout():
    if current_user.is_authenticated:
        accounts.log_out(current_user)
    return redirect(url_for("pages.home"))
