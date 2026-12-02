-- Which version of the "How we use your data" notice a member has accepted, and when (see app/members.py PRIVACY_VERSION).
-- NULL means they have not accepted it yet: they are shown a reminder until they do.
ALTER TABLE users ADD COLUMN privacy_version INTEGER;
ALTER TABLE users ADD COLUMN privacy_accepted_at TEXT;
