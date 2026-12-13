-- The audit table is called `actions` (one row per thing someone did) and each row has a `type`, a code from app/audit.py's ACTION_TYPES.
-- This frees the name `events` for the events of a competition. The rows are kept as they are.
ALTER TABLE events RENAME TO actions;
ALTER TABLE actions RENAME COLUMN action TO type;
DROP INDEX idx_events_ts;
DROP INDEX idx_events_user;
DROP INDEX idx_events_action;
CREATE INDEX idx_actions_ts ON actions(ts);
CREATE INDEX idx_actions_user ON actions(user_id, ts);
CREATE INDEX idx_actions_type ON actions(type, ts);
