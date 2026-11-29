-- The admin's hand-picked photos are "featured photos" ("highlights" now means the members' feed of liked photos).
-- The rows stay; only the names change. SQLite cannot rename an index, so it is dropped and made again.
ALTER TABLE album_highlights RENAME TO album_featured;
DROP INDEX idx_album_highlights_order;
CREATE INDEX idx_album_featured_order ON album_featured(album_id, position);

-- The Panel's display settings are stored rows keyed highlight_*; keep what the admin chose under the new names.
UPDATE settings SET key = 'featured_' || substr(key, 11) WHERE key LIKE 'highlight\_%' ESCAPE '\';
