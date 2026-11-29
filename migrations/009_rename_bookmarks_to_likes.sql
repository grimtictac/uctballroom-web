-- Bookmarks and likes are one thing: a member's favourite photos. Their private list, and the pool the admin ranks.
-- The rows stay; only the names change. (SQLite cannot rename an index, so it is dropped and made again.)
ALTER TABLE bookmarks RENAME TO likes;
DROP INDEX idx_bookmarks_photo;
CREATE INDEX idx_likes_photo ON likes(photo_id);
