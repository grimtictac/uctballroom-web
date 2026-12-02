"""Manual check, in a real browser, of the page script that records what members look at (static/js/journey.js).

Not part of the test suite or CI: it needs a browser. It builds a throwaway site (its own database, 150 plain test photos and
an image server, nothing shared with data/app.db or the live site) with journeys switched on, scrolls a phone-sized
Chromium through an album with known pauses, opens the viewer, leaves, and checks the summary that was stored.

    uv run --with playwright python scripts/journey_check.py            # uses /usr/bin/chromium
    CHROMIUM=/path/to/chrome uv run --with playwright python scripts/journey_check.py
"""
import json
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
from members_helpers import join, query
from PIL import Image
from playwright.sync_api import sync_playwright
from werkzeug.serving import make_server

from app import create_app, db
from app.migrate import migrate
from app.storage import Storage

CHROMIUM = os.environ.get("CHROMIUM", "/usr/bin/chromium")
N, IMG_PORT, APP_PORT = 150, 8766, 5072
work = Path(tempfile.mkdtemp(prefix="journey_check_"))
for i in range(N):
    d = work / "imgs" / "albums" / "test" / f"k{i}"
    d.mkdir(parents=True)
    for w in (400, 800):
        Image.new("RGB", (w, w * 2 // 3), (i * 5 % 255, 90, 160)).save(d / f"{w}.webp")
app = create_app({"TESTING": True, "DATABASE": str(work / "t.db"), "SPACES_KEY": None, "SPACES_SECRET": None, "SPACES_BUCKET": None,
                  "SPACES_REGION": None, "SPACES_PUBLIC_BASE_URL": None, "SPACES_PREFIX": "", "JOIN_MIN_SECONDS": 0,
                  "JOURNEYS_ENABLED": True})
app.extensions["storage"] = Storage(FakeClient(), "b", f"http://127.0.0.1:{IMG_PORT}")
app.extensions["mailer"] = lambda *_: None
conn = db.connect(app.config["DATABASE"])
migrate(conn, app.config["MIGRATIONS_DIR"])
aid = conn.execute("INSERT INTO albums (slug, title) VALUES ('test', 'Test')").lastrowid
for i in range(N):
    conn.execute("""INSERT INTO photos (album_id, base_key, width, height, placeholder, original_ext, variants, source_sha256,
                    sort_order) VALUES (?, ?, 1200, 800, 'data:image/webp;base64,AAAA', 'jpg', '400,800', ?, ?)""",
                 (aid, f"albums/test/k{i}", f"s{i}", i + 1))
conn.commit()
conn.close()
member = app.test_client()
join(member)
cookies = [{"name": c.key, "value": c.value, "url": f"http://127.0.0.1:{APP_PORT}"} for c in member._cookies.values()]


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


def last_visit():
    rows = query(app, "SELECT detail FROM events WHERE action = 'visit.page' ORDER BY id DESC LIMIT 1")
    return json.loads(rows[0]["detail"]) if rows else None


def visit(browser, script):
    ctx = browser.new_context(viewport={"width": 412, "height": 915}, device_scale_factor=2, is_mobile=True, has_touch=True)
    ctx.add_cookies(cookies)
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(f"http://127.0.0.1:{APP_PORT}/albums/test")
    page.wait_for_function(f"document.querySelectorAll('a.tile').length >= {N}", timeout=15000)
    page.wait_for_timeout(500)
    script(page)
    page.goto("about:blank")  # leaving the page is what sends the summary
    page.wait_for_timeout(800)
    ctx.close()
    return errors


def scrolled(page):
    page.wait_for_timeout(3000)  # the top of the album for about 3 s
    for y in range(0, 15000, 600):  # then down the page without stopping
        page.evaluate(f"window.scrollTo({{top: {y}, behavior: 'instant'}})")
        page.wait_for_timeout(120)
    page.wait_for_timeout(1800)  # one pause...
    page.evaluate("window.scrollTo({top: 15300, behavior: 'instant'})")  # ...which is noticed when scrolling starts again
    page.wait_for_timeout(300)


def with_viewer(page):
    page.wait_for_timeout(1500)
    box = page.locator("a.tile").first.bounding_box()
    page.touchscreen.tap(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    page.wait_for_selector(".pswp--open")
    page.wait_for_timeout(2500)
    page.keyboard.press("Escape")
    page.wait_for_timeout(1200)


with sync_playwright() as p:
    browser = p.chromium.launch(executable_path=CHROMIUM, args=["--no-sandbox"])
    errors = visit(browser, scrolled)
    v = last_visit() or {}
    dwell = dict(map(tuple, v.get("dwell", [])))
    check("a visit is stored when the member leaves, with no page errors", bool(v) and not errors, str(errors))
    check("the photos at the top were on screen for about 3 s or more", dwell.get(1, 0) >= 2500 and dwell.get(2, 0) >= 2500,
          f"photo 1: {dwell.get(1)} ms")
    check("how far they got is about photo 61 of 150", 55 <= v.get("reached", 0) <= 66 and v.get("total") == N, f"{v.get('reached')}")
    check("the pause was noticed and the time on the page is right", v.get("pauses", 0) >= 1 and 7 <= v.get("seconds", 0) <= 12,
          f"{v.get('pauses')} pauses, {v.get('seconds')} s")
    check("photos flicked past without stopping are not counted as looked at", len(dwell) <= 12, f"{len(dwell)} photos")
    check("the zoom level and screen width are recorded", v.get("zoom") == "large" and v.get("width") == 412, f"{v.get('zoom')}")

    errors = visit(browser, with_viewer)
    v = last_visit() or {}
    viewer = dict(map(tuple, v.get("viewer", [])))
    dwell = dict(map(tuple, v.get("dwell", [])))
    check("time in the viewer is counted for that photo", 2200 <= viewer.get(1, 0) <= 4000 and not errors, f"{viewer}")
    check("and not counted again against the grid behind it", 0 < dwell.get(1, 0) <= 3800, f"{dwell.get(1)} ms")
    browser.close()

for s in servers:
    s.shutdown()
print(f"\n{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
