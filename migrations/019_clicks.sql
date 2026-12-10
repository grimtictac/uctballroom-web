-- A log of what visitors do on album pages, one row per beacon from static/js/stats.js, so that a timeline can be drawn (app/stats.py).
-- `visitor` is the day's one-way code for an address + browser (see stats.visitor_key): it changes every day, so rows from different
-- days cannot be linked, and it holds no address. Rows are deleted after 180 days. The daily totals (photo_opens, album_depth, ...)
-- are kept separately and are not affected by this table.
-- (Numbered 019 on purpose: 018 is taken by the whole-album zips branch, and the migration runner skips any number at or below the
-- database's current version, so a number must never be used out of order.)
CREATE TABLE clicks (
    id       INTEGER PRIMARY KEY,
    ts       TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S', 'now')),  -- UTC; the screens show South African time (+2)
    album_id INTEGER NOT NULL REFERENCES albums (id) ON DELETE CASCADE,
    photo_id INTEGER REFERENCES photos (id) ON DELETE CASCADE,                 -- only for kind = 'open'
    kind     TEXT    NOT NULL CHECK (kind IN ('visit', 'open', 'end')),       -- album opened, photo held open for 0.7 s, reached the bottom
    visitor  TEXT    NOT NULL,
    device   TEXT    CHECK (device IN ('phone', 'desktop'))                     -- from the screen width; NULL if the page did not say
);
CREATE INDEX clicks_ts ON clicks (ts);
CREATE INDEX clicks_visitor ON clicks (visitor, ts);
