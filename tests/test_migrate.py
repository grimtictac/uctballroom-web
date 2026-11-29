import sqlite3

from app import db
from app.migrate import migrate


def test_applies_and_is_idempotent(tmp_path):
    conn = db.connect(str(tmp_path / "m.db"))
    assert migrate(conn, "migrations") == [1, 2, 3, 4, 5, 6, 7, 8, 9]
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 9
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
