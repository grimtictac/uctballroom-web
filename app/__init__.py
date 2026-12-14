import os
from datetime import timedelta
from pathlib import Path

import click
from dotenv import load_dotenv
from flask import Flask
from werkzeug.middleware.proxy_fix import ProxyFix

from . import accounts, db, security
from .accounts import login_manager
from .entry import bp as entry_bp
from .importer import (
    album_photos_cmd,
    album_state_cmd,
    import_album_cmd,
    register_photos_cmd,
    update_photos_cmd,
)
from .migrate import migrate
from .programme.cli import seed_medal_test_cmd
from .sheets import sheets_check_cmd, sheets_test_row_cmd
from .signup import bp as signup_bp
from .stats import bp as stats_bp

ROOT = Path(__file__).resolve().parent.parent


def create_app(test_config=None):
    load_dotenv(ROOT / ".env")
    app = Flask(__name__)
    app.config.from_mapping(
        SECRET_KEY=os.environ.get("SECRET_KEY", "dev"),
        DATABASE=os.environ.get("DATABASE", str(ROOT / "data" / "app.db")),
        MIGRATIONS_DIR=str(ROOT / "migrations"),
        SPACES_KEY=os.environ.get("SPACES_KEY"),
        SPACES_SECRET=os.environ.get("SPACES_SECRET"),
        SPACES_BUCKET=os.environ.get("SPACES_BUCKET"),
        SPACES_REGION=os.environ.get("SPACES_REGION"),
        SPACES_PUBLIC_BASE_URL=os.environ.get("SPACES_PUBLIC_BASE_URL"),
        SPACES_PREFIX=os.environ.get("SPACES_PREFIX", ""),
        # Login emails (Resend). With no RESEND_API_KEY (local dev) emails are printed to the console.
        RESEND_API_KEY=os.environ.get("RESEND_API_KEY"),
        MAIL_FROM=os.environ.get("MAIL_FROM"),
        MAIL_REPLY_TO=os.environ.get("MAIL_REPLY_TO"),
        # Links in emails use this, never the request's Host header.
        BASE_URL=os.environ.get("BASE_URL")
        or ("https://www.uctballroom.co.za" if os.environ.get("APP_ENV") == "production" else None),
        # Shown to members once their membership is approved.
        WHATSAPP_INVITE_URL=os.environ.get("WHATSAPP_INVITE_URL"),
        MAX_CONTENT_LENGTH=12 * 1024 * 1024,  # proof-of-payment uploads
        # Asking members for a proof of payment is switched off for now (#87); set PROOF_UPLOAD_ENABLED=1 to bring it back.
        PROOF_UPLOAD_ENABLED=os.environ.get("PROOF_UPLOAD_ENABLED") == "1",
        # Sign-up is parked (albums are public, photos are shared through a WhatsApp group): with these off there is no /join, no
        # member login (admins can still log in at /login) and no likes. MEMBERS_ENABLED=1 / LIKES_ENABLED=1 bring them back.
        MEMBERS_ENABLED=os.environ.get("MEMBERS_ENABLED") == "1",
        LIKES_ENABLED=os.environ.get("LIKES_ENABLED") == "1",
        # The scrolling strip of photos on the front page is taken off for now; HOME_STRIP_ENABLED=1 brings it back.
        HOME_STRIP_ENABLED=os.environ.get("HOME_STRIP_ENABLED") == "1",
        # Anonymous counts of photo opens and how far down albums visitors scroll (app/stats.py); STATS_ENABLED=1 turns them on.
        STATS_ENABLED=os.environ.get("STATS_ENABLED") == "1",
        # What members look at is recorded only once this is switched on (JOURNEYS_ENABLED=1), after the privacy notice is live.
        JOURNEYS_ENABLED=os.environ.get("JOURNEYS_ENABLED") == "1",
        # Google Sheets (app/sheets.py): the service-account key file (kept OUTSIDE the repository) and the sheet's ID.
        GOOGLE_SHEETS_KEY_FILE=os.environ.get("GOOGLE_SHEETS_KEY_FILE"),
        GOOGLE_SHEET_ID=os.environ.get("GOOGLE_SHEET_ID"),
        # The medal sign-up form at /test/medals/signup (app/signup.py), which writes to the Google Sheet. Off unless SIGNUP_FORM_ENABLED=1.
        SIGNUP_FORM_ENABLED=os.environ.get("SIGNUP_FORM_ENABLED") == "1",
        # A login shortcut for local testing at /dev-login (app/devlogin.py). Never on a production server: the app refuses to start.
        DEV_LOGIN=os.environ.get("DEV_LOGIN") == "1",
        # Who to ask about the data the site keeps (shown on the privacy page when set).
        PRIVACY_CONTACT=os.environ.get("PRIVACY_CONTACT"),
        JOIN_MIN_SECONDS=3,  # a join form posted sooner than this after it was shown is turned away
        JOIN_FORM_MAX_AGE=24 * 3600,  # ...and so is one older than this
        SESSION_COOKIE_SECURE=os.environ.get("APP_ENV") == "production",
        SESSION_COOKIE_SAMESITE="Lax",
        PERMANENT_SESSION_LIFETIME=timedelta(hours=12),  # the admin password session
        # Member devices stay logged in for a year, renewed daily while used (Flask-Login remember cookie).
        REMEMBER_COOKIE_SECURE=os.environ.get("APP_ENV") == "production",
        REMEMBER_COOKIE_SAMESITE="Lax",
        REMEMBER_COOKIE_DURATION=timedelta(days=365),
    )
    if test_config:
        app.config.update(test_config)
    if os.environ.get("APP_ENV") == "production" and app.config["SECRET_KEY"] in (None, "", "dev"):
        raise RuntimeError("SECRET_KEY must be set to a real secret when APP_ENV=production")
    if app.config["DEV_LOGIN"] and os.environ.get("APP_ENV") == "production":
        raise RuntimeError("DEV_LOGIN must not be on when APP_ENV=production")
    Path(app.config["DATABASE"]).parent.mkdir(parents=True, exist_ok=True)

    # App logs (the `app` logger and every `app.*` module logger) go to stderr in Flask's default format:
    # the dev server's terminal locally, the systemd journal on the server. Info shows every action.
    app.logger.setLevel(os.environ.get("LOG_LEVEL", "INFO").upper())
    app.logger.info("Starting: email %s, database %s",
                    "on" if app.config.get("RESEND_API_KEY") else "printed to console", app.config["DATABASE"])

    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)  # Caddy is the one proxy in front
    app.teardown_appcontext(db.close_db)
    login_manager.init_app(app)
    for cmd in (import_album_cmd, album_state_cmd, register_photos_cmd, album_photos_cmd, update_photos_cmd,
                sheets_check_cmd, sheets_test_row_cmd, seed_medal_test_cmd):
        app.cli.add_command(cmd)

    @app.cli.command("migrate")
    def migrate_cmd():
        """Apply pending SQL migrations."""
        conn = db.connect(app.config["DATABASE"])
        applied = migrate(conn, app.config["MIGRATIONS_DIR"])
        conn.close()
        click.echo(f"Applied: {applied}" if applied else "Up to date.")

    @app.cli.command("logout-everywhere")
    @click.argument("email", required=False)
    @click.option("--all", "everyone", is_flag=True, help="Log every member out on every device.")
    def logout_everywhere_cmd(email, everyone):
        """Log a member (EMAIL) or everyone (--all) out on every device. They log in again by email."""
        if bool(email) == everyone:
            raise click.UsageError("Give an email address, or --all.")
        conn = db.connect(app.config["DATABASE"])
        try:
            if everyone:
                removed = conn.execute("DELETE FROM sessions").rowcount
                conn.commit()
                app.logger.info("Everyone logged out on every device (%s sessions)", removed)
                click.echo(f"Logged everyone out ({removed} sessions).")
                return
            user = conn.execute("SELECT id FROM users WHERE email = ?",
                                (accounts.normalise_email(email) or "",)).fetchone()
            if not user:
                raise click.ClickException("No member with that email address.")
            removed = conn.execute("DELETE FROM sessions WHERE user_id = ?", (user["id"],)).rowcount
            conn.commit()
            app.logger.info("User %s logged out on every device (%s sessions)", user["id"], removed)
            click.echo(f"Logged out ({removed} sessions).")
        finally:
            conn.close()

    @app.cli.command("set-super-admin")
    @click.argument("email")
    def set_super_admin_cmd(email):
        """Make the member with EMAIL the super admin (they must have joined). Replaces any other."""
        conn = db.connect(app.config["DATABASE"])
        try:
            user = conn.execute("SELECT id FROM users WHERE email = ?",
                                (accounts.normalise_email(email) or "",)).fetchone()
            if not user:
                raise click.ClickException("No member with that email address. Join the site first.")
            # One statement, so the one-super-admin index is never violated half way.
            conn.execute("UPDATE users SET admin = CASE WHEN id = ? THEN 'super' "
                         "WHEN admin = 'super' THEN NULL ELSE admin END WHERE id = ? OR admin = 'super'",
                         (user["id"], user["id"]))
            conn.commit()
            app.logger.info("User %s is now the super admin", user["id"])
            click.echo("Done: that member is now the super admin.")
        finally:
            conn.close()

    from .admin import bp as admin_bp
    from .auth import bp as auth_bp
    from .gallery.routes import bp as gallery_bp
    from .journeys import bp as journeys_bp
    from .likes import bp as likes_bp
    from .members import bp as members_bp
    from .pages import bp as pages_bp
    from .programme import views as _medal_views  # noqa: F401  (adds the coordinator's screen to the admin blueprint)

    app.register_blueprint(admin_bp)
    app.register_blueprint(auth_bp)
    app.register_blueprint(journeys_bp)
    app.register_blueprint(likes_bp)
    app.register_blueprint(members_bp)
    app.register_blueprint(pages_bp)
    app.register_blueprint(signup_bp)
    app.register_blueprint(entry_bp)
    app.register_blueprint(stats_bp)
    app.register_blueprint(gallery_bp)
    if app.config["DEV_LOGIN"]:
        from .devlogin import bp as devlogin_bp
        app.register_blueprint(devlogin_bp)
    security.init_app(app)  # after the blueprints: the admin 404 guard must run first

    @app.get("/healthz")
    def healthz():
        return {"status": "ok"}

    return app
