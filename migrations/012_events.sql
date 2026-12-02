-- Audit events: what members and admins did, tied to the member who did it, kept 90 days (see app/audit.py).
-- `action` is a code from app/audit.py's ACTIONS; `target_type`/`target_id` say what it was about (a member, a photo,
-- an album...); `detail` is the one flexible column: JSON, with the keys each action may carry listed in ACTIONS.
CREATE TABLE events (
    id          INTEGER PRIMARY KEY,
    ts          TEXT    NOT NULL DEFAULT (datetime('now')),           -- UTC
    user_id     INTEGER REFERENCES users(id) ON DELETE SET NULL,      -- who did it
    action      TEXT    NOT NULL,
    target_type TEXT,
    target_id   INTEGER,
    detail      TEXT CHECK (detail IS NULL OR json_valid(detail))
);
CREATE INDEX idx_events_ts ON events(ts);
CREATE INDEX idx_events_user ON events(user_id, ts);
CREATE INDEX idx_events_action ON events(action, ts);
