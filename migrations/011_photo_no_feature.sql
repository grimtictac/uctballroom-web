-- An admin can mark a photo "don't feature" when the person in it would rather not be featured. It keeps the photo
-- out of the featured set (album cards, front-page strip, album index) and out of the members' highlights page.
-- It does not hide the photo from its album. Existing photos stay featurable.
ALTER TABLE photos ADD COLUMN no_feature INTEGER NOT NULL DEFAULT 0;
