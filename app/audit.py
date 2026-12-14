"""Audit actions: what members and admins did, kept in the `events` table and written to the journal as one JSON line each.

The table is the record the admin audit screen reads; the journal line is a second copy that can be grepped on the server
(`journalctl -u uctballroom | grep '"type"'`). Every event is tied to the member who did it, and is never deleted.

`type` is a code from ACTION_TYPES (anything else is refused), and `detail` may only carry the keys listed for that action,
so the one flexible column stays tidy. Recording happens on the caller's connection, in the same transaction as the action
itself, so there is never an event for an action that rolled back. A failure to record is logged and never stops the
member's action; in tests it raises, so a wrong action code or detail key is caught before it ships.
"""
import json
import logging
from datetime import UTC, datetime, timedelta, timezone

from flask import current_app
from flask_login import current_user

log = logging.getLogger(__name__)
USAGE_PREFIXES = ("view.", "visit.")

# action code -> (what the audit screen shows, the detail keys the event may carry)
ACTION_TYPES = {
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
    # medal tests and competitions (app/programme); `member` and `partner` are names, `programme` a slug
    "programme.signup_set": ("Opened or closed the entrants' sign-up form", ("open",)),
    "programme.entry_created": ("Entered a member in the programme", ("member", "level")),
    "programme.entry_level_changed": ("Changed an entry's level", ("member", "level", "was")),
    "programme.entry_available_set": ("Changed whether an entry is open to more partners", ("member", "available")),
    "programme.entry_withdrawn": ("Withdrew an entry", ("member", "left_events")),
    "programme.partner_named": ("Named a partner", ("member", "partner", "text", "identifier")),
    "programme.partner_unnamed": ("Took back a named partner", ("member", "partner", "text")),
    "programme.partner_linked": ("Linked a typed name to an entry", ("member", "partner", "by", "evidence")),
    "programme.link_dismissed": ("Turned down a suggested match", ("member", "partner")),
    "programme.event_created": ("Created an event", ("name", "level", "starts_at")),
    "programme.event_changed": ("Changed an event", ("name", "level", "starts_at")),
    "programme.event_removed": ("Removed an event that had no couples left", ("name",)),
    "programme.couple_confirmed": ("Confirmed a couple: they named each other", ("event", "member", "partner", "evaluated")),
    "programme.couple_approved": ("Approved a couple for an event", ("event", "member", "partner", "evaluated")),
    "programme.couple_moved": ("Moved a couple to another event", ("event", "was", "member", "partner")),
    "programme.evaluated_changed": ("Changed who is evaluated", ("event", "member", "partner", "evaluated")),
    "programme.couple_removed": ("Took a couple out of an event", ("event", "member", "partner")),
}

# How the audit screen's action filter groups the actions: key -> (label, the action codes in it). Every action is in one group.
GROUPS = {
    "logins": ("Logins", ("member.logged_in", "member.logged_out", "login.requested", "login.code_failed", "email.confirmed")),
    "members": ("Members' own changes", ("member.joined", "privacy.accepted", "member.featured_choice", "join.known_email", "member.profile_saved", "member.proof_added",
                                         "member.proof_viewed", "reminders.dismissed")),
    "likes": ("Likes", ("photo.liked", "photo.unliked")),
    "browsing": ("Browsing", tuple(a for a in ACTION_TYPES if a.startswith(USAGE_PREFIXES))),
    "programmes": ("Programmes", tuple(a for a in ACTION_TYPES if a.startswith("programme."))),
    "admin": ("Admin actions", tuple(a for a in ACTION_TYPES if a.startswith("admin."))),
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


def record_action(conn, action_type, user_id=_CURRENT, target=None, **detail):
    """Record one action on `conn` (it commits with the caller's transaction) and write it to the journal.

    `user_id` defaults to the logged-in member; `target` is `(type, id)`, e.g. `("photo", 12)`."""
    try:
        if action_type not in ACTION_TYPES:
            raise ValueError(f"Unknown audit action type {action_type!r}")
        unexpected = set(detail) - set(ACTION_TYPES[action_type][1])
        if unexpected:
            raise ValueError(f"Audit action type {action_type!r} does not take {sorted(unexpected)}")
        if user_id is _CURRENT:
            user_id = current_user.id if current_user and current_user.is_authenticated else None
        target_type, target_id = target if target else (None, None)
        ts = datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S")
        payload = json.dumps(detail, sort_keys=True, default=str) if detail else None
        conn.execute("INSERT INTO actions (ts, user_id, type, target_type, target_id, detail) VALUES (?, ?, ?, ?, ?, ?)",
                     (ts, user_id, action_type, target_type, target_id, payload))
        logging.getLogger("app.audit.event").info(json.dumps(
            {"ts": ts, "user": user_id, "type": action_type, "target": f"{target_type}:{target_id}" if target else None,
             "detail": detail or None}, sort_keys=True, default=str))
    except ValueError:
        if current_app.config.get("TESTING"):
            raise  # a wrong action or detail key is a bug: fail loudly in tests, never in front of a member
        log.exception("Audit action not recorded: %s", action_type)
    except Exception:  # the database failing must not stop what the member was doing
        log.exception("Audit action not recorded: %s", action_type)
