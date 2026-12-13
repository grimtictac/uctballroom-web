"""The local-only login shortcut (app/devlogin.py): there only when switched on, and only for this machine."""
import pytest
from members_helpers import query

from app import create_app, db
from app.migrate import migrate
from app.programme.cli import make_dev_admin


@pytest.fixture
def dev_app(app, tmp_path):
    """A second app on its own database with DEV_LOGIN on, and the local admin made."""
    dev = create_app({"TESTING": True, "DATABASE": str(tmp_path / "dev.db"), "DEV_LOGIN": True, "MEMBERS_ENABLED": False})
    conn = db.connect(dev.config["DATABASE"])
    migrate(conn, dev.config["MIGRATIONS_DIR"])
    make_dev_admin(conn)
    conn.commit()
    conn.close()
    return dev


def test_the_route_does_not_exist_unless_it_is_switched_on(app):
    assert app.config["DEV_LOGIN"] is False and app.test_client().get("/dev-login").status_code == 404


def test_it_logs_a_local_browser_in_as_the_admin_even_while_members_cannot_log_in(dev_app):
    c = dev_app.test_client()
    r = c.get("/dev-login")
    assert r.status_code == 302 and r.headers["Location"].endswith("/admin/medals/entries")
    assert c.get("/admin/medals/entries").status_code == 200
    assert query(dev_app, "SELECT method FROM (SELECT json_extract(detail, '$.method') AS method FROM actions WHERE type = 'member.logged_in')")[0]["method"] == "dev"


def test_a_connection_from_elsewhere_gets_a_404_even_if_it_forges_a_local_forwarded_address(dev_app):
    c = dev_app.test_client()
    assert c.get("/dev-login", environ_overrides={"REMOTE_ADDR": "203.0.113.9"}).status_code == 404
    forged = c.get("/dev-login", environ_overrides={"REMOTE_ADDR": "203.0.113.9"}, headers={"X-Forwarded-For": "127.0.0.1"})
    assert forged.status_code == 404
    assert c.get("/admin/medals/entries").status_code in (302, 404)  # nobody was logged in


def test_without_the_local_admin_it_says_what_to_run(dev_app):
    conn = db.connect(dev_app.config["DATABASE"])
    conn.execute("DELETE FROM users")
    conn.commit()
    conn.close()
    r = dev_app.test_client().get("/dev-login")
    assert r.status_code == 404 and "seed-medal-test --admin" in r.text


def test_the_app_will_not_start_with_it_on_in_production(monkeypatch, tmp_path):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("SECRET_KEY", "a-real-secret")
    with pytest.raises(RuntimeError, match="DEV_LOGIN"):
        create_app({"TESTING": True, "DATABASE": str(tmp_path / "x.db"), "DEV_LOGIN": True})
