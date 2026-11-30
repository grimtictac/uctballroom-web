"""Manual check of the photo grid's touch behaviour in a real browser (Chromium in Android phone mode).

Not part of the test suite or CI: it needs a browser. It builds a throwaway site (its own database, photos and image
server, nothing shared with data/app.db or the live site) and drives it with Playwright.

    uv run --with playwright python scripts/touch_check.py            # uses /usr/bin/chromium
    CHROMIUM=/path/to/chrome uv run --with playwright python scripts/touch_check.py

Prints PASS/FAIL per scenario and exits non-zero if any fail.
"""
import os
import sys
import tempfile
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

from fakes import FakeClient
from members_helpers import join, png
from PIL import Image
from playwright.sync_api import sync_playwright
from werkzeug.serving import make_server

from app import create_app, db
from app.migrate import migrate
from app.storage import Storage

CHROMIUM = os.environ.get("CHROMIUM", "/usr/bin/chromium")
IMG_PORT, APP_PORT = 8765, 5055
BASE = f"http://127.0.0.1:{APP_PORT}"
PHONE = {"viewport": {"width": 412, "height": 915}, "device_scale_factor": 2.6, "is_mobile": True, "has_touch": True,
         "user_agent": "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 Chrome/130 Mobile Safari/537.36"}

work = Path(tempfile.mkdtemp(prefix="touch_check_"))
for i, colour in enumerate(["#c0392b", "#2980b9", "#27ae60"]):
    d = work / "imgs" / "albums" / "test" / f"k{i}"
    d.mkdir(parents=True)
    for w in (400, 800):
        Image.new("RGB", (w, w * 2 // 3), colour).save(d / f"{w}.webp")

app = create_app({"TESTING": True, "DATABASE": str(work / "t.db"), "SPACES_KEY": None, "SPACES_SECRET": None,
                  "SPACES_BUCKET": None, "SPACES_REGION": None, "SPACES_PUBLIC_BASE_URL": None, "SPACES_PREFIX": "",
                  "JOIN_MIN_SECONDS": 0})
app.extensions["storage"] = Storage(FakeClient(), "b", f"http://127.0.0.1:{IMG_PORT}")
app.extensions["mailer"] = lambda *_: None
conn = db.connect(app.config["DATABASE"])
migrate(conn, app.config["MIGRATIONS_DIR"])
aid = conn.execute("INSERT INTO albums (slug, title) VALUES ('test', 'Test album')").lastrowid
for i in range(3):
    conn.execute("""INSERT INTO photos (album_id, base_key, width, height, placeholder, original_ext, variants, source_sha256,
                    sort_order) VALUES (?, ?, 1200, 800, 'data:image/webp;base64,AAAA', 'jpg', '400,800', ?, ?)""",
                 (aid, f"albums/test/k{i}", f"sha{i}", i + 1))
conn.commit()
conn.close()
member = app.test_client()
join(member, email="phone@example.com", full_name="Phone Tester", student_number="PHNTST001", proof=png())
cookies = [{"name": c.key, "value": c.value, "url": BASE} for c in member._cookies.values()]


def liked():
    c = db.connect(app.config["DATABASE"])
    try:
        return sorted(r[0] for r in c.execute("SELECT photo_id FROM likes"))
    finally:
        c.close()


def reset():
    c = db.connect(app.config["DATABASE"])
    c.execute("DELETE FROM likes")
    c.commit()
    c.close()


class Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


servers = [ThreadingHTTPServer(("127.0.0.1", IMG_PORT), partial(Quiet, directory=str(work / "imgs"))),
           make_server("127.0.0.1", APP_PORT, app, threaded=True)]
for s in servers:
    threading.Thread(target=s.serve_forever, daemon=True).start()

results = []


def check(name, ok, detail=""):
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {name}{('  (' + detail + ')') if detail else ''}")


def centre(page, n=0):
    box = page.locator("a.tile").nth(n).bounding_box()
    return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2


def open_album(ctx, clear=True):
    if clear:
        reset()
    page = ctx.new_page()
    page.on("pageerror", lambda e: print("  [pageerror]", e))
    page.goto(f"{BASE}/albums/test")
    page.wait_for_selector("a.tile")
    page.wait_for_timeout(300)
    return page


viewer_open = "() => !!document.querySelector('.pswp--open')"

with sync_playwright() as p:
    browser = p.chromium.launch(executable_path=CHROMIUM, args=["--no-sandbox"])
    phone = browser.new_context(**PHONE)
    phone.add_cookies(cookies)

    # A single tap waits for a possible second tap, then opens the viewer.
    page = open_album(phone)
    x, y = centre(page)
    page.touchscreen.tap(x, y)
    page.wait_for_timeout(100)
    early = page.evaluate(viewer_open)
    page.wait_for_selector(".pswp--open", timeout=3000)
    check("single tap opens the viewer, after a short wait", not early and page.evaluate(viewer_open) and liked() == [])
    page.close()

    # A double-tap likes in place: no viewer, a heart on the tile.
    for gap in (80, 120, 180):
        page = open_album(phone)
        x, y = centre(page)
        page.touchscreen.tap(x, y)
        page.wait_for_timeout(gap)
        page.touchscreen.tap(x, y)
        page.wait_for_timeout(120)
        pulse = page.locator("a.tile .like-pulse").count() == 1
        page.wait_for_timeout(1500)
        check(f"double-tap ({gap} ms apart) likes the photo and stays in the grid",
              liked() == [1] and pulse and not page.evaluate(viewer_open), f"likes={liked()}")
        page.close()

    # The Panel's setting is what decides how slow a double-tap may be.
    def set_wait(ms):
        c = db.connect(app.config["DATABASE"])
        c.execute("INSERT INTO settings (key, value) VALUES ('double_tap_ms', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                  (str(ms),))
        c.commit()
        c.close()

    for wait, gap, expect in ((350, 300, [1]), (150, 220, [])):
        set_wait(wait)
        page = open_album(phone)
        x, y = centre(page)
        page.touchscreen.tap(x, y)
        page.wait_for_timeout(gap)
        page.touchscreen.tap(x, y)
        page.wait_for_timeout(900)
        check(f"with the wait set to {wait} ms, a double-tap {gap} ms apart " + ("likes" if expect else "counts as two taps"),
              liked() == expect, f"likes={liked()}")
        page.close()
    set_wait(200)

    # Already liked: pulses, but never unlikes.
    page = open_album(phone)
    x, y = centre(page)
    page.touchscreen.tap(x, y)
    page.wait_for_timeout(100)
    page.touchscreen.tap(x, y)
    page.wait_for_timeout(1500)
    page.touchscreen.tap(x, y)
    page.wait_for_timeout(100)
    page.touchscreen.tap(x, y)
    page.wait_for_timeout(1000)
    check("a double-tap on an already-liked photo leaves the like alone", liked() == [1] and not page.evaluate(viewer_open))
    page.close()

    # Taps on two different photos: the first opens, the second is ignored.
    page = open_album(phone)
    x0, y0 = centre(page, 0)
    x1, y1 = centre(page, 1)
    page.touchscreen.tap(x0, y0)
    page.wait_for_timeout(80)
    page.touchscreen.tap(x1, y1)
    page.wait_for_timeout(800)
    check("taps on two different photos open the first and like nothing", page.evaluate(viewer_open) and liked() == [])
    page.close()

    # Selection mode: a tap chooses the photo at once.
    page = open_album(phone)
    page.locator("button.select-button").tap()
    x, y = centre(page)
    page.touchscreen.tap(x, y)
    page.wait_for_timeout(60)
    chosen = page.evaluate("Alpine.store('selection').count")
    check("in selection mode a tap chooses the photo at once", chosen == 1 and not page.evaluate(viewer_open))
    page.close()

    # Inside the viewer a double-tap still likes (and never zooms).
    page = open_album(phone)
    x, y = centre(page)
    page.touchscreen.tap(x, y)
    page.wait_for_selector(".pswp--open", timeout=3000)
    page.wait_for_timeout(1200)
    page.touchscreen.tap(206, 450)
    page.wait_for_timeout(90)
    page.touchscreen.tap(206, 450)
    page.wait_for_timeout(1000)
    zoomed = page.evaluate("getComputedStyle(document.querySelector('.pswp__zoom-wrap')).transform") != "matrix(1, 0, 0, 1, 0, 320)"
    check("double-tap inside the viewer likes the photo", liked() == [1] and not zoomed, f"likes={liked()}")
    page.close()

    # In the viewer, a tap on the dark area above or below the photo closes it; a tap on the photo does not.
    page = open_album(phone)
    x, y = centre(page)
    page.touchscreen.tap(x, y)
    page.wait_for_selector(".pswp--open", timeout=3000)
    page.wait_for_timeout(1200)
    page.touchscreen.tap(206, 450)  # on the photo
    page.wait_for_timeout(700)
    still_open = page.evaluate(viewer_open)
    page.touchscreen.tap(206, 120)  # the dark area above it
    page.wait_for_timeout(1200)
    check("a tap on the dark area closes the viewer; a tap on the photo does not", still_open and not page.evaluate(viewer_open))
    page.close()

    # A mouse opens at once, and a double-click does not like.
    desk = browser.new_context(viewport={"width": 1200, "height": 800})
    desk.add_cookies(cookies)
    page = open_album(desk)
    x, y = centre(page)
    page.mouse.click(x, y)
    page.wait_for_timeout(120)
    check("a mouse click opens the viewer at once", page.evaluate(viewer_open))
    page.close()

    # A visitor (not logged in) opens at once too.
    visitor = browser.new_context(**PHONE)
    page = open_album(visitor)
    x, y = centre(page)
    page.touchscreen.tap(x, y)
    page.wait_for_timeout(120)
    check("a visitor's tap opens the viewer at once", page.evaluate(viewer_open))
    page.close()
    browser.close()

for s in servers:
    s.shutdown()
print(f"\n{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
