"""Member accounts: who is logged in, on which device, and the emailed link-and-code that logs a new
device in.

Flask-Login keeps a device logged in. Its user id is a random per-device session token (only its
hash is stored, in `sessions`), so one device can be logged out without touching the others, and a
leaked database copy contains no working sessions.
"""
import hashlib
import hmac
import logging
import re
import secrets
from datetime import timedelta

from flask import current_app, request, session, url_for
from flask_login import LoginManager, UserMixin, login_user, logout_user

from .audit import record_action
from .db import get_db
from .mail import mailer

LOGIN_MINUTES = 15
CODE_ATTEMPTS = 5  # wrong codes allowed per email before that link-and-code stops working
EMAILS_PER_HOUR = 5  # sign-in emails per account per hour
REMEMBER = timedelta(days=365)
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

log = logging.getLogger(__name__)

login_manager = LoginManager()
login_manager.login_view = "auth.login"
login_manager.login_message = None  # no flash messages on this site


class User(UserMixin):
    def __init__(self, row, session_token):
        self.row = row
        self.id = row["id"]
        self.session_token = session_token

    def get_id(self):
        return self.session_token

    def __getitem__(self, key):
        return self.row[key]


def hash_secret(value):
    return hashlib.sha256(value.encode()).hexdigest()


def hash_code(token_hash, code):
    """Codes are short, so they are keyed with the app secret and tied to their link."""
    key = current_app.config["SECRET_KEY"].encode()
    return hmac.new(key, f"{token_hash}:{code}".encode(), hashlib.sha256).hexdigest()


def normalise_email(value):
    email = (value or "").strip().lower()
    return email if len(email) <= 254 and EMAIL_RE.match(email) else None


ADMIN_LEVELS = ("admin", "super")


def may_log_in(user):
    """Members can log in while MEMBERS_ENABLED; while sign-up is parked only admins can. `user` is a users row."""
    return bool(current_app.config.get("MEMBERS_ENABLED")) or user["admin"] in ADMIN_LEVELS


@login_manager.user_loader
def load_user(session_token):
    conn = get_db()
    row = conn.execute(
        "SELECT u.*, s.last_seen_at < datetime('now', '-1 day') AS stale FROM sessions s "
        "JOIN users u ON u.id = s.user_id WHERE s.token_hash = ?", (hash_secret(session_token),)).fetchone()
    if row is None:
        return None
    if not may_log_in(row):  # sign-up is parked: only admins stay logged in
        return None
    if row["stale"]:  # at most daily, so ordinary page views don't write
        conn.execute("UPDATE sessions SET last_seen_at = datetime('now') WHERE token_hash = ?",
                     (hash_secret(session_token),))
        conn.commit()
        session["_remember"] = "set"  # Flask-Login re-issues the year-long cookie: a used device stays in
    return User(row, session_token)


def log_in(user_id, method="new_device"):
    """Log this device in as the user, with its own session row. `method` (joined, link or code) is for the audit."""
    token = secrets.token_urlsafe(32)
    conn = get_db()
    conn.execute("INSERT INTO sessions (token_hash, user_id) VALUES (?, ?)", (hash_secret(token), user_id))
    conn.commit()
    row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    login_user(User(row, token), remember=True, duration=REMEMBER)
    record_action(conn, "member.logged_in", user_id=user_id, method=method)
    conn.commit()
    log.info("User %s logged in on a new device (%s)", user_id, request.remote_addr)


def log_out(user):
    user_id = user.id  # read before logout_user(): `user` may be the current_user proxy
    get_db().execute("DELETE FROM sessions WHERE token_hash = ?", (hash_secret(user.session_token),))
    record_action(get_db(), "member.logged_out", user_id=user_id)
    get_db().commit()
    logout_user()
    log.info("User %s logged out on this device", user_id)


def log_out_everywhere(user_id):
    removed = get_db().execute("DELETE FROM sessions WHERE user_id = ?", (user_id,)).rowcount
    get_db().commit()
    log.info("User %s logged out on every device (%s sessions)", user_id, removed)


def base_url():
    """Links use the configured address, never the request's Host header, so a forged Host can't
    poison them. Local development falls back to the address being browsed."""
    return (current_app.config.get("BASE_URL") or request.host_url).rstrip("/")


def send_welcome(user_id, email):
    """Sent on joining. Nothing in it expires: it says how logging in on another device works."""
    text = ("Welcome to the UCT Ballroom and Latin Dancing Society.\n\n"
            "You're logged in on the device you joined on. To log in on another device, go to "
            f"{base_url()}{url_for('auth.login')} and enter this email address. We'll email you a code.\n")
    try:
        mailer()(email, "Welcome to UCT Ballroom", text)
    except Exception:
        log.exception("Could not send welcome email to user %s (%s)", user_id, email)
        return False
    log.info("Sent welcome email to user %s (%s)", user_id, email)
    return True


def send_login(user_id, email):
    """Email a one-time link and a 6-digit code. Returns False when the hourly allowance is used up
    or the email could not be sent."""
    conn = get_db()
    recent = conn.execute(
        "SELECT COUNT(*) FROM login_tokens WHERE user_id = ? AND created_at > datetime('now', '-1 hour')",
        (user_id,)).fetchone()[0]
    if recent >= EMAILS_PER_HOUR:
        log.info("Not sending login email to user %s (%s): hourly cap of %s reached",
                 user_id, email, EMAILS_PER_HOUR)
        return False
    token = secrets.token_urlsafe(32)
    code = f"{secrets.randbelow(10**6):06d}"
    token_hash = hash_secret(token)
    conn.execute(
        "INSERT INTO login_tokens (token_hash, code_hash, user_id, expires_at) "
        "VALUES (?, ?, ?, datetime('now', ?))",
        (token_hash, hash_code(token_hash, code), user_id, f"+{LOGIN_MINUTES} minutes"))
    conn.commit()
    link = base_url() + url_for("auth.confirm", token=token)
    text = (f"Log in to UCT Ballroom with this link:\n\n{link}\n\n"
            f"Or enter this code on the site: {code}\n\n"
            f"The link and code work once and expire in {LOGIN_MINUTES} minutes.\n")
    subject = f"{code} is your UCT Ballroom code"  # the code shows in the notification, no need to open it
    try:
        mailer()(email, subject, text)
    except Exception:
        log.exception("Could not send login email to user %s (%s)", user_id, email)
        return False
    log.info("Sent login email to user %s (%s)", user_id, email)
    return True


def _claim(conn, token_hash):
    """Mark a link-and-code used, once. Returns the user id, or None."""
    row = conn.execute(
        "SELECT user_id FROM login_tokens WHERE token_hash = ? AND used_at IS NULL "
        "AND expires_at > datetime('now') AND attempts < ?", (token_hash, CODE_ATTEMPTS)).fetchone()
    if row is None:
        return None
    claimed = conn.execute(
        "UPDATE login_tokens SET used_at = datetime('now') WHERE token_hash = ? AND used_at IS NULL",
        (token_hash,)).rowcount == 1
    return row["user_id"] if claimed else None


def _verified(conn, user_id):
    first = conn.execute("UPDATE users SET email_verified_at = datetime('now') "
                         "WHERE id = ? AND email_verified_at IS NULL", (user_id,)).rowcount
    conn.commit()
    if first:
        record_action(conn, "email.confirmed", user_id=user_id)
        conn.commit()
        log.info("User %s confirmed their email", user_id)
    return user_id


def redeem_link(token):
    """The emailed link was followed (and confirmed with a button press). Returns the user id or None."""
    conn = get_db()
    user_id = _claim(conn, hash_secret(token))
    if user_id is None:
        conn.rollback()
        log.info("Login link rejected: expired, already used or unknown")
        return None
    log.info("User %s used a login link", user_id)
    return _verified(conn, user_id)


def redeem_code(user_id, code):
    """A code was typed in. Checks it against the account's newest unused link-and-code."""
    conn = get_db()
    row = conn.execute(
        "SELECT token_hash, code_hash FROM login_tokens WHERE user_id = ? AND used_at IS NULL "
        "AND expires_at > datetime('now') AND attempts < ? ORDER BY created_at DESC, rowid DESC LIMIT 1",
        (user_id, CODE_ATTEMPTS)).fetchone()
    code = re.sub(r"\D", "", code or "")
    if row is None:
        log.info("Code rejected for user %s: no active code (expired, used, or too many wrong tries)", user_id)
        record_action(conn, "login.code_failed", user_id=user_id, reason="no_active_code")
        conn.commit()
        return None
    if len(code) != 6:
        log.info("Code rejected for user %s: not 6 digits", user_id)
        record_action(conn, "login.code_failed", user_id=user_id, reason="not_six_digits")
        conn.commit()
        return None
    if not hmac.compare_digest(hash_code(row["token_hash"], code), row["code_hash"]):
        attempts = conn.execute("UPDATE login_tokens SET attempts = attempts + 1 WHERE token_hash = ? "
                                "RETURNING attempts", (row["token_hash"],)).fetchone()[0]
        record_action(conn, "login.code_failed", user_id=user_id, reason="wrong_code")
        conn.commit()
        log.info("Wrong code for user %s (try %s of %s)", user_id, attempts, CODE_ATTEMPTS)
        return None
    if _claim(conn, row["token_hash"]) is None:
        conn.rollback()
        return None
    log.info("User %s entered a correct code", user_id)
    return _verified(conn, user_id)
