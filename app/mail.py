"""Outgoing email through Resend's HTTP API (HTTPS, so DigitalOcean's SMTP port blocks don't matter)."""
import json
import urllib.request

from flask import current_app

API_URL = "https://api.resend.com/emails"


def send_email(to, subject, text):
    """Send one plain-text email. With no RESEND_API_KEY (local dev) the message is printed instead."""
    cfg = current_app.config
    if not cfg.get("RESEND_API_KEY"):
        print(f"\n--- email to {to} ---\n{subject}\n\n{text}\n---", flush=True)
        return
    payload = {"from": cfg["MAIL_FROM"], "to": [to], "subject": subject, "text": text}
    if cfg.get("MAIL_REPLY_TO"):
        payload["reply_to"] = cfg["MAIL_REPLY_TO"]
    req = urllib.request.Request(
        API_URL,
        data=json.dumps(payload).encode(),
        headers={
            "Authorization": f"Bearer {cfg['RESEND_API_KEY']}",
            "Content-Type": "application/json",
            "User-Agent": "uctballroom-web",  # Resend's edge rejects urllib's default agent
        },
    )
    with urllib.request.urlopen(req, timeout=10):
        pass


def mailer():
    """The sender in use; tests replace app.extensions['mailer']."""
    return current_app.extensions.get("mailer", send_email)
