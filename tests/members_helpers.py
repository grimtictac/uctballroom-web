"""Helpers for the member and login tests."""
import io
import re

from PIL import Image

from app import db

DETAILS = {"full_name": "Sam Dancer", "kind": "student", "student_number": "dncsam001",
           "phone": "082 123 4567", "level": "beginner", "role": "both"}


def csrf_of(client, path="/join"):
    return re.search(r'name="csrf" value="([^"]+)"', client.get(path).text).group(1)


def join(client, email="sam@example.com", proof=None, ip="1.2.3.4", **changes):
    data = {**DETAILS, "email": email, **changes, "csrf": csrf_of(client)}
    if proof is not None:
        data["proof"] = proof
    return client.post("/join", data=data, content_type="multipart/form-data", headers={"X-Forwarded-For": ip})


def png(exif_gps=False):
    img = Image.new("RGB", (40, 30), "red")
    out = io.BytesIO()
    exif = Image.Exif()
    if exif_gps:
        exif[0x8825] = {1: "S", 2: (33.0, 57.0, 0.0)}
    exif[0x010F] = "PhoneMaker"  # Make
    img.save(out, "PNG", exif=exif)
    return (io.BytesIO(out.getvalue()), "Screenshot 2026-11-25.png")


def code_in(sent):
    return re.search(r"enter this code on the site: (\d{6})", sent[-1][2]).group(1)


def link_in(sent):
    return re.search(r"/login/(\S+)", sent[-1][2]).group(1)


def query(app, sql, *args):
    conn = db.connect(app.config["DATABASE"])
    try:
        return conn.execute(sql, args).fetchall()
    finally:
        conn.close()


def execute(app, sql, *args):
    conn = db.connect(app.config["DATABASE"])
    conn.execute(sql, args)
    conn.commit()
    conn.close()


def logged_in(client):
    return client.get("/me").status_code == 200
