"""The admin Journeys screens and the numbers behind them."""
import html as htmllib
import json
import re

import pytest
from fakes import FakeClient
from members_helpers import execute, join, query
from test_admin import make_album, sign_in

from app import db, journeys_stats
from app.storage import Storage


@pytest.fixture
def site(app):
    app.extensions["storage"] = Storage(FakeClient(), "b", "https://cdn.example")
    make_album(app, "a", 25, "Alpha")  # photos 1-25
    make_album(app, "b", 4, "Bravo")  # photos 26-29
    return app


@pytest.fixture
def admin(site, client, sent):
    sign_in(client, level="super")  # member 1
    execute(site, "DELETE FROM actions")
    return client


def member(site, n):
    c = site.test_client()
    join(c, email=f"m{n}@example.com", full_name=f"Member {n}", student_number=f"MEMBER00{n}")
    execute(site, "DELETE FROM actions")
    return query(site, "SELECT id FROM users WHERE email = ?", f"m{n}@example.com")[0][0]


def ev(app, action, user, target=None, detail=None, ago="-1 hours"):
    execute(app, "INSERT INTO actions (ts, user_id, type, target_type, target_id, detail) VALUES (datetime('now', ?), ?, ?, ?, ?, ?)",
            ago, user, action, target[0] if target else None, target[1] if target else None, json.dumps(detail) if detail else None)


def visit(app, user, album, reached, seconds, dwell=(), vid=None, zoom="large", width=412, pauses=0, admin=False, ago="-1 hours",
          viewer=()):
    d = {"page": "a" if album == 1 else "b", "total": 25 if album == 1 else 4, "reached": reached, "seconds": seconds,
         "zoom": zoom, "width": width, "pauses": pauses, "dwell": [list(x) for x in dwell], "viewer": [list(x) for x in viewer]}
    if vid:
        d["visit"] = vid
    if admin:
        d["admin"] = True
    ev(app, "visit.page", user, ("album", album), d, ago)


def text(response):
    return re.sub(r"\s+", " ", htmllib.unescape(re.sub(r"<[^>]+>", " ", response.text)))


# ---- access --------------------------------------------------------------------------------------------------------

def test_only_admins_see_the_journeys_screens(site, client, sent):
    paths = ["/admin/journeys", "/admin/journeys/albums/a", "/admin/journeys/members/1"]
    assert [client.get(p).status_code for p in paths] == [404, 404, 404]
    c = site.test_client()
    join(c)
    assert [c.get(p).status_code for p in paths] == [404, 404, 404]
    sign_in(client)
    assert [client.get(p).status_code for p in paths] == [200, 200, 200]
    assert 'href="/admin/journeys"' in client.get("/admin/members").text  # in the admin menu
    assert 'href="/admin/journeys/members/1"' in client.get("/admin/members/1").text  # and on a member's page
    assert client.get("/admin/journeys/albums/nope").status_code == 404 and client.get("/admin/journeys/members/99").status_code == 404


def test_the_overview_says_when_recording_is_off(site, admin):
    assert "Recording is switched off" not in admin.get("/admin/journeys").text
    site.config["JOURNEYS_ENABLED"] = False
    assert "Recording is switched off" in admin.get("/admin/journeys").text


# ---- the overview --------------------------------------------------------------------------------------------------

def test_the_overview_counts_opens_members_depth_and_time_per_album(site, admin):
    m1, m2 = member(site, 1), member(site, 2)
    for _ in range(3):
        ev(site, "view.albums", m1)
    ev(site, "view.album", m1, ("album", 1), {"album": "a", "came_from": "albums list"})
    ev(site, "view.album", m1, ("album", 1), {"album": "a", "came_from": "albums list"})
    ev(site, "view.album", m2, ("album", 1), {"album": "a", "came_from": "front page"})
    ev(site, "view.album", m2, ("album", 2), {"album": "b", "came_from": "front page"})
    visit(site, m1, 1, reached=25, seconds=100, width=412)  # all of it
    visit(site, m2, 1, reached=5, seconds=20, width=1280)  # a fifth of it
    visit(site, m2, 1, reached=10, seconds=60, width=1280)  # two fifths
    data = journeys_stats.overview(db.connect(site.config["DATABASE"]), 30)
    assert data["list_opens"] == 3
    a, b = data["albums"]
    assert (a["title"], a["opens"], a["members"], a["visits"]) == ("Alpha", 3, 2, 3)
    assert a["reached_pct"] == 40.0 and a["seconds"] == 60  # medians: 20%, 40%, 100% and 20 s, 60 s, 100 s
    assert (a["phones"], a["desktops"]) == (1, 2)
    assert (b["title"], b["opens"], b["members"], b["visits"], b["reached_pct"]) == ("Bravo", 1, 1, 0, None)
    page = text(admin.get("/admin/journeys"))
    assert "opened 3 times" in page and "40% of the album" in page and "60 s" in page and "1 / 2" in page


def test_admins_own_browsing_is_left_out_unless_asked_for(site, admin):
    m1 = member(site, 1)
    visit(site, m1, 1, reached=10, seconds=30)
    visit(site, 1, 1, reached=25, seconds=300, admin=True)
    ev(site, "view.album", 1, ("album", 1), {"album": "a", "admin": True})
    conn = db.connect(site.config["DATABASE"])
    assert journeys_stats.overview(conn, 30)["albums"][0]["visits"] == 1
    assert journeys_stats.overview(conn, 30)["albums"][0]["opens"] == 0
    both = journeys_stats.overview(conn, 30, include_admin=True)["albums"][0]
    assert both["visits"] == 2 and both["opens"] == 1
    assert "(1)" not in text(admin.get("/admin/journeys")) and "Alpha" in text(admin.get("/admin/journeys", query_string={"admins": "1"}))


def test_only_the_chosen_number_of_days_counts(site, admin):
    m1 = member(site, 1)
    visit(site, m1, 1, reached=10, seconds=30, ago="-3 days")
    visit(site, m1, 1, reached=20, seconds=30, ago="-40 days")
    conn = db.connect(site.config["DATABASE"])
    assert journeys_stats.overview(conn, 7)["albums"][0]["visits"] == 1
    assert journeys_stats.overview(conn, 90)["albums"][0]["visits"] == 2
    assert "Alpha" in text(admin.get("/admin/journeys", query_string={"days": "90"}))


def test_summaries_of_one_visit_are_merged(site, admin):
    m1 = member(site, 1)
    visit(site, m1, 1, reached=8, seconds=20, dwell=[(1, 3000), (2, 1000)], vid="visit1", pauses=1, viewer=[(2, 4000)])
    visit(site, m1, 1, reached=14, seconds=15, dwell=[(2, 500), (12, 2000)], vid="visit1", pauses=2, width=1280)  # came back to it
    visit(site, m1, 1, reached=3, seconds=9, vid="visit2")
    vs = journeys_stats.visits(db.connect(site.config["DATABASE"]), 30)
    assert len(vs) == 2
    v = next(x for x in vs if x["seconds"] == 35)
    assert (v["reached"], v["pauses"], v["width"]) == (14, 3, 1280)
    assert dict(v["dwell"]) == {1: 3000, 2: 1500, 12: 2000} and dict(v["viewer"]) == {2: 4000}


# ---- the attention chart for one album -----------------------------------------------------------------------------

def album_with_visits(site):
    m1, m2 = member(site, 1), member(site, 2)
    visit(site, m1, 1, reached=25, seconds=120, dwell=[(1, 4000), (2, 6000), (11, 2000), (21, 1000)], zoom="large", width=412)
    visit(site, m1, 1, reached=12, seconds=50, dwell=[(1, 2000), (11, 3000)], zoom="large", width=412)
    visit(site, m2, 1, reached=5, seconds=20, dwell=[(1, 1000)], zoom="small", width=1280)
    visit(site, m2, 1, reached=3, seconds=10, dwell=[(2, 2000)], zoom="small", width=1280)
    ev(site, "view.album", m1, ("album", 1), {"album": "a", "came_from": "albums list"})
    ev(site, "view.album", m2, ("album", 1), {"album": "a", "came_from": "albums list"})
    ev(site, "view.album", m2, ("album", 1), {"album": "a", "came_from": "front page"})
    return m1, m2


def test_how_far_they_got_and_how_long_each_photo_was_on_screen_by_block_of_ten(site, admin):
    album_with_visits(site)
    conn = db.connect(site.config["DATABASE"])
    data = journeys_stats.attention(conn, {"id": 1}, 30)
    b1, b2, b3 = data["blocks"]
    assert [(b["start"], b["end"]) for b in data["blocks"]] == [(1, 10), (11, 20), (21, 25)]
    assert [b["visits"] for b in data["blocks"]] == [4, 2, 1]
    assert [b["reached_pct"] for b in data["blocks"]] == [100.0, 50.0, 25.0]
    # block 1: photos 1-10 on screen for 4+6+2+1+2 = 15 s over 4 visits and 10 photos
    assert b1["seconds_per_photo"] == pytest.approx(15 / 4 / 10)
    assert b2["seconds_per_photo"] == pytest.approx((2 + 3) / 2 / 10)  # photo 11, over the 2 visits that got there
    assert b3["seconds_per_photo"] == pytest.approx(1 / 1 / 5)  # photo 21, over the one visit, in a block of 5 photos
    assert (data["visits"], data["members"], data["total"], data["median_reached"], data["median_seconds"]) == (4, 2, 25, 8.5, 35.0)
    assert data["came_from"] == [("albums list", 2), ("front page", 1)]
    assert [p[0] for p in data["top_photos"]][:3] == [2, 1, 11] and data["top_photos"][0][2] == 8.0
    assert data["zooms"] == {"large": 2, "small": 2} and (data["phones"], data["desktops"]) == (2, 2)


def test_the_attention_chart_can_be_filtered_by_zoom_and_device(site, admin):
    album_with_visits(site)
    conn = db.connect(site.config["DATABASE"])
    small = journeys_stats.attention(conn, {"id": 1}, 30, zoom="small")
    assert small["visits"] == 2 and [b["reached_pct"] for b in small["blocks"]] == [100.0, 0.0, 0.0]
    phones = journeys_stats.attention(conn, {"id": 1}, 30, device="phone")
    assert phones["visits"] == 2 and phones["blocks"][1]["visits"] == 2
    assert journeys_stats.attention(conn, {"id": 1}, 30, device="desktop")["visits"] == 2
    assert journeys_stats.attention(conn, {"id": 1}, 30, zoom="medium")["visits"] == 0


def test_the_album_screen_shows_the_chart_and_its_filters(site, admin):
    album_with_visits(site)
    page = text(admin.get("/admin/journeys/albums/a"))
    assert "4 visits by 2 members" in page and "typically got to photo 8 of 25" in page
    assert "1–10" in page and "11–20" in page and "21–25" in page and "100%" in page and "50%" in page and "25%" in page
    assert "albums list: 2" in page and "front page: 1" in page and "photo 2" in page
    filtered = text(admin.get("/admin/journeys/albums/a", query_string={"zoom": "small", "device": "desktop"}))
    assert "2 visits by 1 member" in filtered
    assert "No visits recorded" in text(admin.get("/admin/journeys/albums/b"))
    assert "time on screen is not the same as attention" in page  # the caveat about the Small size is always shown


def test_a_bad_filter_value_is_ignored(site, admin):
    album_with_visits(site)
    assert "4 visits" in text(admin.get("/admin/journeys/albums/a", query_string={"zoom": "huge", "device": "toaster", "days": "x"}))


# ---- one member's trail --------------------------------------------------------------------------------------------

def test_a_members_trail_shows_what_they_opened_and_looked_through_newest_first(site, admin):
    m1, m2 = member(site, 1), member(site, 2)
    ev(site, "view.albums", m1, ago="-5 hours")
    ev(site, "view.album", m1, ("album", 1), {"album": "a", "came_from": "albums list"}, ago="-4 hours")
    visit(site, m1, 1, reached=14, seconds=95, dwell=[(2, 7000), (11, 3000)], pauses=2, zoom="medium", width=412, ago="-3 hours")
    ev(site, "view.photo", m1, ("photo", 2), {"album": "a", "came_from": "album"}, ago="-2 hours")
    ev(site, "view.highlights", m1, None, {"came_from": "front page"}, ago="-1 hours")
    ev(site, "view.album", m2, ("album", 2), {"album": "b", "came_from": "direct"}, ago="-30 minutes")  # someone else
    page = admin.get(f"/admin/journeys/members/{m1}")
    rows = [re.sub(r"\s+", " ", htmllib.unescape(re.sub(r"<[^>]+>", " ", r))).strip() for r in re.findall(r"<tr>(.*?)</tr>", page.text, re.DOTALL)[1:]]
    assert "Opened Highlights · from front page" in rows[0] and "Opened photo 2 in a · from album" in rows[1]
    assert ("Looked through Alpha · reached photo 14 of 25 · 95 s · 2 pauses · medium · 412 px · longest on: photo 2 7s, photo 11 3s"
            in rows[2])
    assert "Opened Alpha · from albums list" in rows[3] and rows[4].endswith("Opened the albums list") and len(rows) == 5


def test_the_trail_marks_admin_browsing(site, admin):
    ev(site, "view.album", 1, ("album", 1), {"album": "a", "admin": True})
    assert "(as admin)" in text(admin.get("/admin/journeys/members/1"))
