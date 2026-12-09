-- Anonymous counts: how many times each photo was opened in the viewer, and how far down an album visitors got. Only totals per day
-- are kept: no account, address, cookie or visit id, nothing that links one visit to another (app/stats.py, #102).
CREATE TABLE photo_opens (
    day      TEXT    NOT NULL,                                          -- South African date, YYYY-MM-DD
    photo_id INTEGER NOT NULL REFERENCES photos (id) ON DELETE CASCADE,
    opens    INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (day, photo_id)
) WITHOUT ROWID;

CREATE TABLE album_depth (
    day      TEXT    NOT NULL,
    album_id INTEGER NOT NULL REFERENCES albums (id) ON DELETE CASCADE,
    tenth    INTEGER NOT NULL CHECK (tenth BETWEEN 0 AND 10),           -- furthest photo reached, in tenths of the album; 10 = the end
    visits   INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (day, album_id, tenth)
) WITHOUT ROWID;
