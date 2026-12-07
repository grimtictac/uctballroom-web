import pytest

from app import create_app, db
from app.migrate import migrate


@pytest.fixture
def app(tmp_path):
    app = create_app({
            "TESTING": True,
            "DATABASE": str(tmp_path / "test.db"),
            # Never let a developer's real .env leak into tests.
            "SPACES_KEY": None,
            "SPACES_SECRET": None,
            "SPACES_BUCKET": None,
            "SPACES_REGION": None,
            "SPACES_PUBLIC_BASE_URL": None,
            "SPACES_PREFIX": "",
            "MEMBERS_ENABLED": True,  # off in production while sign-up is parked: the tests of members need them on
            "LIKES_ENABLED": True,
            "HOME_STRIP_ENABLED": True,  # off in production for now
            "STATS_ENABLED": True,  # off in production until the owner turns it on
            "JOURNEYS_ENABLED": True,  # off in production until the privacy notice is live (#89)
            "PROOF_UPLOAD_ENABLED": True,  # off in production for now (#87); the tests of the proof flow need it on
            "JOIN_MIN_SECONDS": 0,  # tests post straight away; test_bot_protection.py turns the check on
        })
    conn = db.connect(app.config["DATABASE"])
    migrate(conn, app.config["MIGRATIONS_DIR"])
    conn.close()
    return app


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def sent(app):
    """Collects outgoing emails (to, subject, text) instead of sending them."""
    outbox = []
    app.extensions["mailer"] = lambda to, subject, text: outbox.append((to, subject, text))
    return outbox
