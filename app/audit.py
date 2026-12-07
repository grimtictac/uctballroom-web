"""Audit events: what members and admins did, kept in the `events` table and written to the journal as one JSON line each.

The table is the record the admin audit screen reads; the journal line is a second copy that can be grepped on the server
(`journalctl -u uctballroom | grep '"action"'`). Every event is tied to the member who did it, and is kept for RETENTION_DAYS.

`action` is a code from ACTIONS (anything else is refused), and `detail` may only carry the keys listed for that action,
so the one flexible column stays tidy. Recording happens on the caller's connection, in the same transaction as the action
itself, so there is never an event for an action that rolled back. A failure to record is logged and never stops the
member's action; in tests it raises, so a wrong action code or detail key is caught before it ships.
"""
import json
import logging
from datetime import UTC, date, datetime, timedelta, timezone

import click
from flask import current_app
from flask.cli import with_appcontext
from flask_login import current_user

from . import db

log = logging.getLogger(__name__)
RETENTION_DAYS = 90  # the audit: who did what
USAGE_RETENTION_DAYS = 180  # what members looked at (the view.* and visit.* events), kept longer for analysis
USAGE_PREFIXES = ("view.", "visit.")

# action code -> (what the audit screen shows, the detail keys the event may carry)
ACTIONS = {
    # members
    "member.joined": ("Joined the society", ("kind", "level", "role")),
    "privacy.accepted": ("Accepted the privacy notice", ("version", "where")),
    "member.featured_choice": ("Chose whether photos of them can be used on the home page", ("answer", "where")),
    "join.known_email": ("Tried to join with an email we know (login code sent)", ()),
    "member.logged_in": ("Logged in", ("method",)),
    "member.logged_out": ("Logged out", ()),
    "login.requested": ("Asked for a login email", ()),
    "login.code_failed": ("Login code refused", ("reason",)),
    "email.confirmed": ("Confirmed their email", ()),
    "member.profile_saved": ("Saved their details", ("fields",)),
    "member.proof_added": ("Added a proof of payment", ()),
    "member.proof_viewed": ("Viewed their own proof of payment", ()),
    "reminders.dismissed": ("Dismissed the reminders banner", ()),
    # browsing (only recorded while JOURNEYS_ENABLED; `admin` is set when an admin was browsing, so analysis can leave them out)
    "view.albums": ("Opened the albums list", ("admin",)),
    "view.album": ("Opened an album", ("album", "came_from", "admin")),
    "view.album_zip": ("Downloaded a whole album", ("album", "admin")),
    "view.photo": ("Opened a photo's page", ("album", "came_from", "admin")),
    "view.highlights": ("Opened Highlights", ("came_from", "admin")),
    "visit.page": ("Looked through a page", ("page", "visit", "total", "reached", "seconds", "zoom", "width", "dwell",
                                             "viewer", "pauses", "admin")),
    # likes
    "photo.liked": ("Liked a photo", ("album",)),
    "photo.unliked": ("Unliked a photo", ("album",)),
    # admin actions
    "admin.appointed": ("Made a member an admin", ()),
    "admin.removed": ("Removed a member as an admin", ()),
    "admin.membership_approved": ("Approved a membership", ("year",)),
    "admin.membership_unapproved": ("Undid a membership approval", ("year",)),
    "admin.competitive_marked": ("Marked a member as competitive", ()),
    "admin.competitive_unmarked": ("Unmarked a member as competitive", ()),
    "admin.email_changed": ("Changed a member's email", ()),
    "admin.member_logged_out": ("Logged a member out on every device", ()),
    "admin.proof_viewed": ("Viewed a member's proof of payment", ("year",)),
    "admin.albums_reordered": ("Reordered the albums", ("slugs",)),
    "admin.photos_opted_out": ("Kept photos out of the highlights", ("ids",)),
    "admin.photos_allowed": ("Allowed photos back into the highlights", ("ids",)),
    "admin.featured_changed": ("Changed an album's featured photos", ("album", "added", "removed")),
    "admin.featured_reframed": ("Reframed an album's featured photos", ("album", "fit")),
    "admin.settings_changed": ("Changed the Panel settings", ("changes",)),
    "admin.group_started": ("Started a group in an album", ("album", "photo", "group_id")),
    "admin.group_named": ("Named the dancers of a group", ("group_id", "names")),
    "admin.group_removed": ("Removed a group", ("group_id",)),
    "admin.photos_deleted": ("Deleted photos", ("ids",)),
}

# How the audit screen's action filter groups the actions: key -> (label, the action codes in it). Every action is in one group.
GROUPS = {
    "logins": ("Logins", ("member.logged_in", "member.logged_out", "login.requested", "login.code_failed", "email.confirmed")),
    "members": ("Members' own changes", ("member.joined", "privacy.accepted", "member.featured_choice", "join.known_email", "member.profile_saved", "member.proof_added",
                                         "member.proof_viewed", "reminders.dismissed")),
    "likes": ("Likes", ("photo.liked", "photo.unliked")),
    "browsing": ("Browsing", tuple(a for a in ACTIONS if a.startswith(USAGE_PREFIXES))),
    "admin": ("Admin actions", tuple(a for a in ACTIONS if a.startswith("admin."))),
}

SAST = timezone(timedelta(hours=2))  # South African time: UTC+2, no daylight saving


def when(ts):
    """A stored UTC timestamp as South African time, for display."""
    return datetime.strptime(ts, "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC).astimezone(SAST)


def sast(ts):
    """Template filter: a stored UTC timestamp as 'dd Mon HH:MM:SS' South African time."""
    return when(ts).strftime("%d %b %H:%M:%S")


def describe(detail, skip=()):
    """An event's detail as one short readable line: 'fields: level, phone · album: oweek'. Empty values and the keys in
    `skip` (already shown elsewhere) are left out."""
    parts = []
    for key, value in (detail or {}).items():
        if key in skip or value in (None, "", [], {}):
            continue
        if isinstance(value, bool):
            shown = "yes" if value else "no"
        elif isinstance(value, list):
            shown = ", ".join(map(str, value[:8])) + (f" (+{len(value) - 8} more)" if len(value) > 8 else "")
        elif isinstance(value, dict):
            shown = ", ".join(f"{k}={v}" for k, v in value.items())
        else:
            shown = str(value)
        parts.append(f"{key.replace('_', ' ')}: {shown}")
    return " · ".join(parts)


_CURRENT = object()  # "the member making this request"


def record_event(conn, action, user_id=_CURRENT, target=None, **detail):
    """Record one event on `conn` (it commits with the caller's transaction) and write it to the journal.

    `user_id` defaults to the logged-in member; `target` is `(type, id)`, e.g. `("photo", 12)`."""
    try:
        if action not in ACTIONS:
            raise ValueError(f"Unknown audit action {action!r}")
        unexpected = set(detail) - set(ACTIONS[action][1])
        if unexpected:
            raise ValueError(f"Audit action {action!r} does not take {sorted(unexpected)}")
        if user_id is _CURRENT:
            user_id = current_user.id if current_user and current_user.is_authenticated else None
        target_type, target_id = target if target else (None, None)
        ts = datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S")
        payload = json.dumps(detail, sort_keys=True, default=str) if detail else None
        conn.execute("INSERT INTO events (ts, user_id, action, target_type, target_id, detail) VALUES (?, ?, ?, ?, ?, ?)",
                     (ts, user_id, action, target_type, target_id, payload))
        logging.getLogger("app.audit.event").info(json.dumps(
            {"ts": ts, "user": user_id, "action": action, "target": f"{target_type}:{target_id}" if target else None,
             "detail": detail or None}, sort_keys=True, default=str))
        prune_if_due(conn)
    except ValueError:
        if current_app.config.get("TESTING"):
            raise  # a wrong action or detail key is a bug: fail loudly in tests, never in front of a member
        log.exception("Audit event not recorded: %s", action)
    except Exception:  # the database failing must not stop what the member was doing
        log.exception("Audit event not recorded: %s", action)


def prune(conn, days=RETENTION_DAYS, usage_days=USAGE_RETENTION_DAYS):
    """Delete audit events older than `days` and browsing events (view.*, visit.*) older than `usage_days`. Returns how many."""
    return conn.execute(
        "DELETE FROM events WHERE ts < datetime('now', ?) OR "
        "(action NOT LIKE 'view.%' AND action NOT LIKE 'visit.%' AND ts < datetime('now', ?))",
        (f"-{int(usage_days)} days", f"-{int(days)} days")).rowcount


def prune_if_due(conn):
    """At most once a day (the first event of the day does it), so no timer is needed and ordinary requests pay nothing."""
    today = date.today().isoformat()
    row = conn.execute("SELECT value FROM settings WHERE key = 'events_pruned_on'").fetchone()
    if row and row["value"] == today:
        return
    removed = prune(conn)
    conn.execute("INSERT INTO settings (key, value) VALUES ('events_pruned_on', ?) "
                 "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (today,))
    if removed:
        log.info("Pruned %s old events (audit older than %s days, browsing older than %s)", removed, RETENTION_DAYS,
                 USAGE_RETENTION_DAYS)


@click.command("prune-events")
@with_appcontext
@click.option("--days", default=RETENTION_DAYS, show_default=True, help="Keep audit events this many days.")
@click.option("--usage-days", default=USAGE_RETENTION_DAYS, show_default=True, help="Keep browsing events this many days.")
def prune_events_cmd(days, usage_days):
    """Delete old events: audit events older than --days, browsing events older than --usage-days (it also happens
    by itself once a day)."""
    conn = db.connect(current_app.config["DATABASE"])
    try:
        removed = prune(conn, days, usage_days)
        conn.commit()
    finally:
        conn.close()
    click.echo(f"Deleted {removed} events (audit older than {days} days, browsing older than {usage_days}).")
