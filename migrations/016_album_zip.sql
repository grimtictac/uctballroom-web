-- A pre-built zip of a whole album (the viewer JPEGs, in album order), kept on the Space and offered as one download. The key has a
-- random part so the address is not guessable; zip_signature fingerprints the photos that went in, so the site only offers a zip
-- that still matches the album (add or delete a photo and the button disappears until the zip is rebuilt: flask build-zips).
ALTER TABLE albums ADD COLUMN zip_key TEXT;
ALTER TABLE albums ADD COLUMN zip_signature TEXT;
ALTER TABLE albums ADD COLUMN zip_photos INTEGER;
ALTER TABLE albums ADD COLUMN zip_bytes INTEGER;
ALTER TABLE albums ADD COLUMN zip_built_at TEXT;
