-- Unique visitors per day, with no cookie. A visitor is a one-way hash of address + browser, mixed with a secret that is different every
-- day (app/stats.py). `seen` holds those hashes only to avoid counting the same visitor twice in a day: the first beacon of a new day
-- deletes every earlier day's rows, so a hash lives for about a day. What is kept for good is only the totals below.
CREATE TABLE seen (
    day  TEXT    NOT NULL,                                  -- South African date, YYYY-MM-DD
    kind TEXT    NOT NULL CHECK (kind IN ('site', 'album', 'photo')),
    key  TEXT    NOT NULL,                                  -- the day's hash of address + browser
    ref  INTEGER NOT NULL DEFAULT 0,                        -- the album or photo id (0 for the whole site)
    PRIMARY KEY (day, kind, key, ref)
) WITHOUT ROWID;

CREATE TABLE daily_visitors (
    day      TEXT    PRIMARY KEY,
    visitors INTEGER NOT NULL DEFAULT 0
) WITHOUT ROWID;

CREATE TABLE album_visitors (
    day      TEXT    NOT NULL,
    album_id INTEGER NOT NULL REFERENCES albums (id) ON DELETE CASCADE,
    visitors INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (day, album_id)
) WITHOUT ROWID;

ALTER TABLE photo_opens ADD COLUMN openers INTEGER NOT NULL DEFAULT 0;  -- different visitors who opened the photo that day
