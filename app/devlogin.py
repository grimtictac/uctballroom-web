"""A shortcut for local testing: /dev-login logs this browser in as admin@example.com (made by `flask seed-medal-test --admin`).

It is only there when DEV_LOGIN=1, the app will not start with it on in production (APP_ENV=production), and even then it only answers a
connection that really came from this machine: the address is read from the connection itself, before the proxy headers are applied, so a
forwarded header cannot fake it. Everyone else gets the same 404 as a page that does not exist.
"""
from flask import Blueprint, abort, redirect, request, url_for

from . import accounts
from .db import get_db

bp = Blueprint("devlogin", __name__)
LOCAL = ("127.0.0.1", "::1")
ADMIN_EMAIL = "admin@example.com"


def connection_address():
    """Where the connection really came from (ProxyFix keeps the original address in the environ)."""
    return (request.environ.get("werkzeug.proxy_fix.orig") or request.environ).get("REMOTE_ADDR")


@bp.get("/dev-login")
def dev_login():
    if connection_address() not in LOCAL:
        abort(404)
    user = get_db().execute("SELECT id FROM users WHERE email = ? AND admin = 'super'", (ADMIN_EMAIL,)).fetchone()
    if not user:
        return "No local admin yet: run `flask seed-medal-test --admin` first.", 404
    accounts.log_in(user["id"], "dev")
    return redirect(url_for("admin.medals_entries"))
