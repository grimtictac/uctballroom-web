import sqlite3

from app import db
from app.migrate import migrate


def test_applies_and_is_idempotent(tmp_path):
    conn = db.connect(str(tmp_path / "m.db"))
    assert migrate(conn, "migrations") == [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 19, 20, 21]
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 21
    assert migrate(conn, "migrations") == []


def test_failed_migration_rolls_back(tmp_path):
    mdir = tmp_path / "mig"
    mdir.mkdir()
    (mdir / "001_ok.sql").write_text("CREATE TABLE a (id INTEGER);")
    (mdir / "002_bad.sql").write_text("CREATE TABLE b (id INTEGER); BAD SQL;")
    conn = db.connect(str(tmp_path / "m.db"))
    try:
        migrate(conn, mdir)
    except sqlite3.Error:
        pass
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 1
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "b" not in tables


def test_foreign_keys_enforced(app):
    conn = db.connect(app.config["DATABASE"])
    try:
        conn.execute(
            "INSERT INTO photos (album_id, base_key, width, height) VALUES (999, 'k', 1, 1)"
        )
        assert False, "expected IntegrityError"
    except sqlite3.IntegrityError:
        pass


def test_renaming_bookmarks_to_likes_keeps_every_row_and_the_cascades(tmp_path):
    import shutil
    from pathlib import Path

    mdir = tmp_path / "mig"
    mdir.mkdir()
    for f in sorted(Path("migrations").glob("00[1-8]_*.sql")):
        shutil.copy(f, mdir / f.name)
    conn = db.connect(str(tmp_path / "m.db"))
    assert migrate(conn, str(mdir)) == [1, 2, 3, 4, 5, 6, 7, 8]
    conn.execute("INSERT INTO users (email) VALUES ('a@example.com'), ('b@example.com')")
    conn.execute("INSERT INTO albums (slug, title) VALUES ('x', 'X')")
    conn.execute("INSERT INTO photos (album_id, base_key, width, height) VALUES (1, 'k1', 10, 10), (1, 'k2', 10, 10)")
    conn.execute("INSERT INTO bookmarks (user_id, photo_id) VALUES (1, 1), (1, 2), (2, 2)")
    conn.commit()

    shutil.copy(Path("migrations/009_rename_bookmarks_to_likes.sql"), mdir)
    assert migrate(conn, str(mdir)) == [9]
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert "likes" in tables and "bookmarks" not in tables
    assert [tuple(r) for r in conn.execute("SELECT user_id, photo_id FROM likes ORDER BY user_id, photo_id")] == [(1, 1), (1, 2), (2, 2)]
    indexes = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'index'")}
    assert "idx_likes_photo" in indexes and "idx_bookmarks_photo" not in indexes
    # the foreign keys still cascade after the rename
    conn.execute("DELETE FROM photos WHERE id = 2")
    assert [tuple(r) for r in conn.execute("SELECT user_id, photo_id FROM likes")] == [(1, 1)]
    conn.execute("DELETE FROM users WHERE id = 1")
    assert conn.execute("SELECT COUNT(*) FROM likes").fetchone()[0] == 0
    conn.close()


def test_renaming_highlights_to_featured_keeps_the_rows_the_cascades_and_the_panel_settings(tmp_path):
    import shutil
    from pathlib import Path

    mdir = tmp_path / "mig"
    mdir.mkdir()
    for f in sorted(Path("migrations").glob("00[1-9]_*.sql")):  # 001 to 009
        shutil.copy(f, mdir / f.name)
    conn = db.connect(str(tmp_path / "m.db"))
    assert migrate(conn, str(mdir)) == [1, 2, 3, 4, 5, 6, 7, 8, 9]
    conn.execute("INSERT INTO albums (slug, title) VALUES ('x', 'X')")
    conn.execute("INSERT INTO photos (album_id, base_key, width, height) VALUES (1, 'k1', 10, 10), (1, 'k2', 10, 10)")
    conn.execute("INSERT INTO album_highlights (album_id, photo_id, position, x, y) VALUES (1, 1, 1, 10, 20), (1, 2, 2, 60, 70)")
    conn.executemany("INSERT INTO settings (key, value) VALUES (?, ?)",
                     [("highlight_mode", "slide"), ("highlight_seconds", "7"), ("highlight_shuffle", "0"), ("strip_click", "photo")])
    conn.commit()

    shutil.copy(Path("migrations/010_rename_highlights_to_featured.sql"), mdir)
    assert migrate(conn, str(mdir)) == [10]
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert "album_featured" in tables and "album_highlights" not in tables
    assert [tuple(r) for r in conn.execute("SELECT photo_id, position, x, y FROM album_featured ORDER BY position")] == [(1, 1, 10, 20), (2, 2, 60, 70)]
    indexes = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'index'")}
    assert "idx_album_featured_order" in indexes and "idx_album_highlights_order" not in indexes
    # what the admin chose in the Panel is still there, under the new names; unrelated settings are untouched
    assert {r[0]: r[1] for r in conn.execute("SELECT key, value FROM settings")} == {
        "featured_mode": "slide", "featured_seconds": "7", "featured_shuffle": "0", "strip_click": "photo"}
    # the foreign keys still cascade
    conn.execute("DELETE FROM photos WHERE id = 1")
    assert [r[0] for r in conn.execute("SELECT photo_id FROM album_featured")] == [2]
    conn.execute("DELETE FROM albums WHERE id = 1")
    assert conn.execute("SELECT COUNT(*) FROM album_featured").fetchone()[0] == 0
    conn.close()


def test_adding_the_no_feature_mark_changes_no_existing_photo(tmp_path):
    import shutil
    from pathlib import Path

    mdir = tmp_path / "mig"
    mdir.mkdir()
    for f in sorted(Path("migrations").glob("0[01][0-9]_*.sql")):
        if not f.name.startswith(("011_", "012_", "013_", "014_", "015_", "016_", "017_", "019_", "020_", "021_")):
            shutil.copy(f, mdir / f.name)
    conn = db.connect(str(tmp_path / "m.db"))
    assert migrate(conn, str(mdir)) == [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]
    conn.execute("INSERT INTO albums (slug, title) VALUES ('x', 'X')")
    conn.execute("INSERT INTO photos (album_id, base_key, width, height) VALUES (1, 'k1', 10, 10), (1, 'k2', 10, 10)")
    conn.commit()

    shutil.copy(Path("migrations/011_photo_no_feature.sql"), mdir)
    assert migrate(conn, str(mdir)) == [11]
    assert [tuple(r) for r in conn.execute("SELECT base_key, no_feature FROM photos ORDER BY id")] == [("k1", 0), ("k2", 0)]  # all featurable
    conn.execute("INSERT INTO photos (album_id, base_key, width, height) VALUES (1, 'k3', 10, 10)")
    assert conn.execute("SELECT no_feature FROM photos WHERE base_key = 'k3'").fetchone()[0] == 0  # new photos too
    conn.close()


def test_renaming_events_to_actions_keeps_every_row(tmp_path):
    import shutil
    from pathlib import Path

    mdir = tmp_path / "mig"
    mdir.mkdir()
    for f in sorted(Path("migrations").glob("*.sql")):
        if not f.name.startswith(("020_", "021_")):
            shutil.copy(f, mdir / f.name)
    conn = db.connect(str(tmp_path / "m.db"))
    migrate(conn, str(mdir))
    conn.execute("INSERT INTO users (email) VALUES ('a@example.com')")
    conn.execute("INSERT INTO events (ts, user_id, action, target_type, target_id, detail) "
                 "VALUES ('2026-12-01 10:00:00', 1, 'photo.liked', 'photo', 3, '{\"album\": \"x\"}')")
    conn.commit()

    shutil.copy(Path("migrations/020_rename_events_to_actions.sql"), mdir)
    assert migrate(conn, str(mdir)) == [20]
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert "actions" in tables and "events" not in tables
    assert [tuple(r) for r in conn.execute("SELECT ts, user_id, type, target_type, target_id, detail FROM actions")] == [
        ("2026-12-01 10:00:00", 1, "photo.liked", "photo", 3, '{"album": "x"}')]
    indexes = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'index'")}
    assert {"idx_actions_ts", "idx_actions_user", "idx_actions_type"} <= indexes and not any(i.startswith("idx_events") for i in indexes)
    conn.execute("DELETE FROM users WHERE id = 1")  # the member link still sets the user to NULL
    assert conn.execute("SELECT user_id FROM actions").fetchone()[0] is None
    conn.close()
