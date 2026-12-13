"""Shared set-up for the medal tests: members, and a database connection inside an app context."""
from contextlib import contextmanager

from app import db


def make_user(app, name, level="bronze", role="lead", phone="", student=None, email=None):
    conn = db.connect(app.config["DATABASE"])
    try:
        uid = conn.execute(
            "INSERT INTO users (email, full_name, phone, student_number, level, role) VALUES (?, ?, ?, ?, ?, ?)",
            (email or f"{name.lower().replace(' ', '.')}@test.invalid", name, phone, student, level, role)).lastrowid
        conn.commit()
        return uid
    finally:
        conn.close()


@contextmanager
def connection(app):
    """A connection that commits when the block ends (the commands never commit themselves)."""
    with app.app_context():
        conn = db.connect(app.config["DATABASE"])
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()
