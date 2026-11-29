-- Photos a member has bookmarked while browsing. Private to the member: nobody else sees them. One row per
-- member per photo. (Asking for a photo to be printed is a separate step, with its own table.)
CREATE TABLE bookmarks (
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    photo_id   INTEGER NOT NULL REFERENCES photos(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (user_id, photo_id)
);
CREATE INDEX idx_bookmarks_photo ON bookmarks(photo_id);
