-- Whether a member is happy for photos of them to be used on the home page (the featured photos). NULL means they have not been
-- asked or have not answered: that is unknown, never a yes. 1 = yes, 0 = no (group photos may still be used either way).
ALTER TABLE users ADD COLUMN featured_ok INTEGER CHECK (featured_ok IN (0, 1));
ALTER TABLE users ADD COLUMN featured_ok_at TEXT;
