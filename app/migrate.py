"""Hand-rolled migration runner.

Applies migrations/NNN_name.sql in order. The applied version is stored in
SQLite's PRAGMA user_version, so there is no bookkeeping table.

Foreign keys are switched off while a migration runs (SQLite's documented way to rebuild a table
that other tables reference) and checked before it commits, so a migration can't leave dangling
references behind.
"""
import sqlite3
from pathlib import Path


def migrate(conn, migrations_dir):
    current = conn.execute("PRAGMA user_version").fetchone()[0]
    fks_on = conn.execute("PRAGMA foreign_keys").fetchone()[0]
    applied = []
    conn.execute("PRAGMA foreign_keys = OFF")  # only takes effect outside a transaction, so set it here
    try:
        for path in sorted(Path(migrations_dir).glob("[0-9][0-9][0-9]_*.sql")):
            version = int(path.name[:3])
            if version <= current:
                continue
            try:
                conn.executescript(f"BEGIN;\n{path.read_text()}\nPRAGMA user_version = {version};")
                broken = conn.execute("PRAGMA foreign_key_check").fetchall()
                if broken:
                    raise sqlite3.IntegrityError(f"{path.name} leaves broken foreign keys: {broken[:5]}")
                conn.execute("COMMIT")
            except Exception:
                if conn.in_transaction:
                    conn.rollback()
                raise
            applied.append(version)
    finally:
        conn.execute(f"PRAGMA foreign_keys = {'ON' if fks_on else 'OFF'}")
    return applied
