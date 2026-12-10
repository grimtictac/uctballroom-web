import json
from datetime import timedelta

import pytest
from fakes import FakeClient
from members_helpers import execute, query
from test_admin import make_album, sign_in

from app import activity as act
from app import stats
from app.storage import Storage

DAY = "2026-12-09"  # a South African day; 2026-12-09 12:00 UTC is 14:00 there


@pytest.fixture
def site(app):
    app.extensions["storage"] = Storage(FakeClient(), "b", "https://cdn.example")
    make_album(app, "oweek", 10, "O-Week")
    make_album(app, "other", 3, "Other")
    return app


@pytest.fixture
def admin(site, client):
    sign_in(client, level="admin")
    return client


def click(app, ts, visitor, kind="open", album=1, photo=None, device="phone"):
    execute(app, "INSERT INTO clicks (ts, album_id, photo_id, kind, visitor, device) VALUES (?, ?, ?, ?, ?, ?)",
            f"{DAY} {ts}", album, photo, kind, visitor, device)


def opens(app, day, photo, n):
    execute(app, "INSERT INTO photo_opens (day, photo_id, opens, openers) VALUES (?, ?, ?, ?)", day, photo, n, n)


def visits(app, day, album, n, tenth=0):
    execute(app, "INSERT INTO album_depth (day, album_id, tenth, visits) VALUES (?, ?, ?, ?)", day, album, tenth, n)


# ---- the dates a screen covers --------------------------------------------------------------------------------------------------------

def test_a_preset_covers_the_days_it_names_in_south_african_time():
    t = stats.today()
    assert stats.period({"range": "today"}) == {"start": t.isoformat(), "end": t.isoformat(), "preset": "today", "label": "Today"}
    y = (t - timedelta(days=1)).isoformat()
    assert stats.period({"range": "yesterday"})["start"] == stats.period({"range": "yesterday"})["end"] == y
    week = stats.period({"range": "7"})
    assert week["end"] == t.isoformat() and week["start"] == (t - timedelta(days=6)).isoformat() and week["label"] == "Last 7 days"
    assert stats.period({"range": "all"})["start"] < "2001"


def test_a_picked_range_beats_a_preset_and_is_put_the_right_way_round():
    assert stats.period({"from": "2026-12-01", "to": "2026-12-05", "range": "7"}) == {
        "start": "2026-12-01", "end": "2026-12-05", "preset": None, "label": "2026-12-01 to 2026-12-05"}
    assert stats.period({"from": "2026-12-05", "to": "2026-12-01"})["start"] == "2026-12-01"
    assert stats.period({"from": "2026-12-03", "to": "2026-12-03"})["label"] == "2026-12-03"  # one day
    assert stats.period({"from": "2026-12-03"})["end"] == stats.today().isoformat()  # an open end means until today


def test_nonsense_or_the_old_days_link_falls_back_sensibly():
    assert stats.period({"range": "forever"}, "7")["preset"] == "7"
    assert stats.period({"from": "yesterday", "to": "x"}, "30")["preset"] == "30"
    assert stats.period({"days": "90"})["preset"] == "90" and stats.period({"days": "0"})["preset"] == "all"


# ---- the page and its tabs -----------------------------------------------------------------------------------------------------------

def test_the_activity_screen_is_admin_only_and_linked_from_the_nav(site, client):
    assert client.get("/admin/activity").status_code in (302, 404)
    sign_in(client, level="admin")
    html = client.get("/admin/activity").text
    assert "Activity</a>" in html and "Albums</a>" in html and "Timeline</a>" in html and 'aria-current="page"' in html
    assert client.get("/admin/activity?tab=nonsense").status_code == 200  # unknown tab: the first one


def test_the_albums_tab_charts_visits_and_photo_opens_per_album_for_the_dates(site, admin):
    visits(site, DAY, 1, 5)
    opens(site, DAY, 1, 8)
    opens(site, DAY, 2, 2)
    visits(site, "2026-11-01", 2, 40)  # outside the dates asked for
    html = admin.get(f"/admin/activity?from={DAY}&to={DAY}").text
    assert "O-Week" in html
    flat = " ".join(html.split())
    assert "<span>5</span>" in flat and "<span>10</span>" in flat  # O-Week: 5 visits, 8 + 2 photo opens
    assert "width: 100.0%" in flat and "width: 50.0%" in flat  # the biggest bar is full width, 5 visits is half of 10
    assert "<span>40</span>" not in flat
    assert "Nothing counted" in admin.get("/admin/activity?from=2020-01-01&to=2020-01-02").text


def test_the_photos_tab_shows_the_most_opened_photos_of_one_album_numbered_by_place(site, admin):
    for pid, n in ((3, 7), (1, 2), (5, 9)):
        opens(site, DAY, pid, n)
    html = admin.get(f"/admin/activity?tab=photos&from={DAY}&to={DAY}").text
    assert html.index("Photo 5") < html.index("Photo 3") < html.index("Photo 1")  # most opened first
    assert "Photo 2" not in html  # never opened
    whole = admin.get(f"/admin/activity?tab=photos&from={DAY}&to={DAY}&whole=1").text
    assert whole.index("Photo 1") < whole.index("Photo 2") < whole.index("Photo 10")  # album order, every photo
    other = admin.get(f"/admin/activity?tab=photos&from={DAY}&to={DAY}&album=other").text
    assert "Photo 5" in other and '<option value="other"' not in other  # nothing in Other was opened: not offered, falls back to O-Week
    assert "O-Week (18)" in html  # the choice shows the album's opens


def test_the_photos_tab_keeps_to_the_top_25(site, admin):
    make_album(site, "big", 40, "Big")
    big = query(site, "SELECT id FROM photos WHERE album_id = (SELECT id FROM albums WHERE slug = 'big')")
    for r in big:
        opens(site, DAY, r[0], 1)
    html = admin.get(f"/admin/activity?tab=photos&from={DAY}&to={DAY}&album=big").text
    assert html.count('class="bar-row"') == act.TOP
    assert admin.get(f"/admin/activity?tab=photos&from={DAY}&to={DAY}&album=big&whole=1").text.count('class="bar-row"') == 40


def test_the_top_tab_lists_photos_across_albums_with_a_thumbnail_at_the_end_of_the_bar(site, admin):
    other = query(site, "SELECT MIN(id) FROM photos WHERE album_id = (SELECT id FROM albums WHERE slug = 'other')")[0][0]
    opens(site, DAY, 1, 3)
    opens(site, DAY, other, 6)
    html = admin.get(f"/admin/activity?tab=top&from={DAY}&to={DAY}").text
    assert html.index("Other") < html.index("O-Week")
    assert html.count('class="bar-thumb"') == 2 and "cdn.example" in html


# ---- the timeline --------------------------------------------------------------------------------------------------------------------

def test_the_timeline_has_a_lane_per_visitor_numbered_by_who_clicked_first_and_shows_south_african_time(site, admin):
    click(site, "12:05:00", "bbb", photo=2)
    click(site, "12:00:00", "aaa", kind="visit")
    click(site, "12:01:30", "aaa", photo=1)
    click(site, "12:30:00", "aaa", kind="end")
    html = admin.get(f"/admin/activity?tab=timeline&day={DAY}").text
    assert html.count('class="tl-lane"') == 2
    assert html.index("Visitor 1 ") < html.index("Visitor 2 ")  # aaa clicked first
    assert "Visitor 1 · phone · 1 photo opened · 14:00:00&ndash;14:30:00" in " ".join(html.split())  # 12:00 UTC is 14:00 there
    assert 'class="tl-open"' in html and 'tl-mark--visit' in html and 'tl-mark--end' in html and "14:01:30 · O-Week" in html


def test_the_timeline_filters_by_album_device_and_visitor_without_renumbering(site, admin):
    click(site, "12:00:00", "aaa", photo=1, device="phone")
    click(site, "12:10:00", "bbb", photo=2, device="desktop")
    click(site, "12:20:00", "ccc", album=2, photo=11, device="phone")
    base = f"/admin/activity?tab=timeline&day={DAY}"
    assert admin.get(base).text.count('class="tl-lane"') == 3
    assert admin.get(base + "&device=desktop").text.count('class="tl-lane"') == 1
    only_other = admin.get(base + "&album=2").text
    assert only_other.count('class="tl-lane"') == 1 and "Visitor 3 " in only_other  # still Visitor 3 with the filter on
    assert admin.get(base + "&visitor=2").text.count('class="tl-lane"') == 1
    assert "No clicks" in admin.get(base + "&visitor=9").text


def test_overlapping_clicks_are_stacked_in_sub_rows_and_a_new_day_is_empty(site, admin):
    for s in range(6):
        click(site, f"12:00:{s:02d}", "aaa", photo=s + 1)  # six photos in six seconds: closer together than a thumbnail is wide
    click(site, "12:20:00", "aaa", photo=9)  # well apart: back on the first row
    with site.app_context():
        from app.db import get_db
        tl = act.timeline(get_db(), DAY, zoom=3)
    ys = [i["y"] for i in tl["lanes"][0]["events"]]
    assert ys == [0, 36, 72, 108, 144, 180, 0] and tl["lanes"][0]["height"] == 6 * act.LANE_STEP
    assert "No clicks" in admin.get("/admin/activity?tab=timeline&day=2020-01-01").text
    assert admin.get("/admin/activity?tab=timeline&day=nonsense").status_code == 200  # falls back to today


def test_a_day_runs_from_midnight_to_midnight_south_african_time(site):
    click(site, "21:59:59", "aaa", photo=1)  # 23:59:59 on the 9th there
    execute(site, "INSERT INTO clicks (ts, album_id, photo_id, kind, visitor) VALUES ('2026-12-09 22:00:00', 1, 1, 'open', 'bbb')")  # 00:00 the 10th
    execute(site, "INSERT INTO clicks (ts, album_id, photo_id, kind, visitor) VALUES ('2026-12-08 21:59:59', 1, 1, 'open', 'ccc')")  # 23:59 the 8th
    with site.app_context():
        from app.db import get_db
        conn = get_db()
        assert [r["visitor"] for r in act.day_clicks(conn, DAY)] == ["aaa"]
        assert [r["visitor"] for r in act.day_clicks(conn, "2026-12-10")] == ["bbb"]


def test_the_ticks_follow_the_zoom(site):
    click(site, "12:00:00", "aaa", photo=1)
    click(site, "13:30:00", "aaa", photo=2)
    with site.app_context():
        from app.db import get_db
        conn = get_db()
        far = act.timeline(conn, DAY, zoom=1)
        near = act.timeline(conn, DAY, zoom=30)
        odd = act.timeline(conn, DAY, zoom=999)
    assert [t["label"] for t in far["ticks"]] == ["14:00", "15:00", "16:00"] and far["tick_px"] == 60
    assert near["tick_px"] == 150 and near["ticks"][1]["label"] == "14:05"
    assert odd["zoom"] == act.DEFAULT_ZOOM  # an odd zoom falls back


def test_the_beacon_feeds_the_timeline_end_to_end(site, admin):
    visitor = site.test_client()
    visitor.post("/stats", data={"data": json.dumps({"page": "oweek", "visit": True, "device": "phone"})})
    visitor.post("/stats", data={"data": json.dumps({"page": "oweek", "opened": [2], "device": "phone"})})
    html = admin.get(f"/admin/activity?tab=timeline&day={stats.today().isoformat()}").text
    assert "Visitor 1 · phone · 1 photo opened" in " ".join(html.split())
