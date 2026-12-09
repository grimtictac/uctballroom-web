-- The file name of a photo's viewer JPEG (the 1600 px copy the photo viewer shows and people download), stored next to its other
-- files as <base_key>/<viewer_name>, e.g. medals26-beginners_11-20-22-000_106A2561.jpg. NULL means the photo has none yet: the
-- site then shows its 1600 px WebP, as before. Photos get one when they are imported or re-processed (deploy/reprocess_batch.py).
ALTER TABLE photos ADD COLUMN viewer_name TEXT;
