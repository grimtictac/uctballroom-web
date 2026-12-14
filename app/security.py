"""Shared request protection: CSRF on every form/JSON write, and a small per-address rate limiter."""
import secrets
import time
from collections import defaultdict, deque

from flask import abort, current_app, request, session

WRITE_METHODS = ("POST", "PUT", "PATCH", "DELETE")
# Routes visitors use, who have no session and so no token: the anonymous counter (app/stats.py) and the sign-up form (app/signup.py).
CSRF_EXEMPT = ("stats.count", "signup.medals_old", "entry.form", "entry.act")  # the sign-up form has a signed form token instead (app/signup.py)


def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(24)
    return session["csrf"]


def check_csrf():
    """Every write must echo the session's token, as a form field or an X-CSRF-Token header."""
    if request.method not in WRITE_METHODS or request.endpoint in CSRF_EXEMPT:
        return
    sent = request.form.get("csrf") or request.headers.get("X-CSRF-Token") or ""
    expected = session.get("csrf") or ""
    if not expected or not secrets.compare_digest(sent, expected):  # an empty token never matches
        abort(400)


def init_app(app):
    app.before_request(check_csrf)
    app.context_processor(lambda: {"csrf_token": csrf_token})


class RateLimit:
    """At most `limit` hits per `window` seconds per key. In memory and per worker process: a brake on
    abuse, not an exact quota."""

    def __init__(self, name, limit, window):
        self.name, self.limit, self.window = name, limit, window

    def _hits(self, key):
        store = current_app.extensions.setdefault(f"ratelimit:{self.name}", defaultdict(deque))
        hits = store[key]
        while hits and time.monotonic() - hits[0] > self.window:
            hits.popleft()
        return hits

    def exceeded(self, key):
        return len(self._hits(key)) >= self.limit

    def hit(self, key):
        self._hits(key).append(time.monotonic())

    def allow(self, key):
        """Count a hit and say whether it is within the limit."""
        if self.exceeded(key):
            return False
        self.hit(key)
        return True
