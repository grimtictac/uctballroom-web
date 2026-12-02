"""What members look at: the server's view events, the visit beacon, and the retention of both."""
import json

import pytest
from fakes import FakeClient
from members_helpers import csrf_of, execute, join, query
from test_admin import make_album, sign_in

from app import db
from app.audit import prune
from app.storage import Storage


@pytest.fixture
def site(app):
    app.extensions["storage"] = Storage(FakeClient(), "b", "https://cdn.example")
    make_album(app, "a", 5, "Alpha")  # photos 1-5
    make_album(app, "b", 3, "Bravo")  # photos 6-8
    return app


@pytest.fixture
def member(site, client, sent):
    join(client)
    return client


def views(app, prefix="view."):
    return [(r["action"], r["user_id"], r["target_type"], r["target_id"], json.loads(r["detail"]) if r["detail"] else None)
            for r in query(app, "SELECT * FROM events WHERE action LIKE ? ORDER BY id", prefix + "%")]


def beacon(client, data, token=None):
    return client.post("/journey", data={"data": data if isinstance(data, str) else json.dumps(data),
                                         "csrf": token or csrf_of(client, "/albums/")})


GOOD = {"page": "a", "visit": "k3x9a1", "total": 5, "reached": 4, "seconds": 41, "zoom": "medium", "width": 412, "pauses": 2,
        "dwell": [[1, 2500], [2, 900], [4, 300]], "viewer": [[2, 8000]]}


# ---- the server's view events --------------------------------------------------------------------------------------

def test_members_opening_pages_are_recorded_with_where_they_came_from(site, member):
    member.get("/albums/")
    member.get("/albums/a", headers={"Referer": "http://localhost/albums/"})
    member.get("/photo/2", headers={"Referer": "http://localhost/albums/a"})
    member.get("/highlights", headers={"Referer": "https://example.org/somewhere"})
    got = views(site)
    assert [g[0] for g in got] == ["view.albums", "view.album", "view.photo", "view.highlights"]
    assert got[1][2:] == ("album", 1, {"album": "a", "came_from": "albums list"})
    assert got[2][2:] == ("photo", 2, {"album": "a", "came_from": "album"})
    assert got[3][4] == {"came_from": "other site"}
    assert all(g[1] == 1 for g in got)  # tied to the member


@pytest.mark.parametrize("referer, expected", [
    (None, "direct"), ("http://localhost/", "front page"), ("http://localhost/albums/", "albums list"),
    ("http://localhost/albums/b", "album"), ("http://localhost/highlights", "highlights"),
    ("http://localhost/photo/3", "photo"), ("http://localhost/likes", "likes"), ("http://localhost/me", "site"),
    ("https://t.co/x", "other site")])
def test_where_a_member_came_from_is_classified(site, member, referer, expected):
    member.get("/albums/a", headers={"Referer": referer} if referer else {})
    assert views(site)[-1][4]["came_from"] == expected


def test_visitors_and_page_fragments_and_admin_pages_are_not_recorded(site, client, member):
    visitor = site.test_client()
    visitor.get("/albums/")
    visitor.get("/albums/a")
    member.get("/albums/a/photos?offset=3")  # the rest of an album loading: not a new view
    assert views(site) == []
    adm = site.test_client()
    sign_in(adm, level="super")
    views_before = len(views(site))  # signing in browsed a member page or two: those are the admin's own, marked
    adm.get("/admin/members")
    adm.get("/admin/albums/a")
    adm.get("/admin/audit")
    assert len(views(site)) == views_before


def test_an_admin_browsing_is_recorded_but_marked(site, client):
    sign_in(client, level="super")
    client.get("/albums/a")
    assert views(site)[-1][4] == {"album": "a", "came_from": "direct", "admin": True}


def test_nothing_is_recorded_while_journeys_are_switched_off(site, member):
    site.config["JOURNEYS_ENABLED"] = False
    member.get("/albums/")
    member.get("/albums/a")
    page = member.get("/albums/a").text
    assert views(site) == [] and "data-journey" not in page and "journey.js" not in page
    assert beacon(member, GOOD).status_code == 204
    assert views(site, "visit.") == []


# ---- the visit beacon ----------------------------------------------------------------------------------------------

def test_a_visit_is_stored_as_one_summary_tied_to_the_member_and_album(site, member):
    assert beacon(member, GOOD).status_code == 204
    [(action, user, target_type, target_id, detail)] = views(site, "visit.")
    assert (action, user, target_type, target_id) == ("visit.page", 1, "album", 1)
    assert detail == {"page": "a", "visit": "k3x9a1", "total": 5, "reached": 4, "seconds": 41, "zoom": "medium", "width": 412,
                      "pauses": 2, "dwell": [[1, 2500], [2, 900], [4, 300]], "viewer": [[2, 8000]]}


def test_the_page_carries_what_the_script_needs_and_loads_it(site, member):
    page = member.get("/albums/a").text
    assert 'data-journey="a"' in page and 'data-journey-total="5"' in page and "js/journey.js" in page
    assert 'data-journey="@highlights"' not in page
    execute(site, "INSERT INTO likes (user_id, photo_id) VALUES (1, 1)")
    highlights = member.get("/highlights").text
    assert 'data-journey="@highlights"' in highlights and "js/journey.js" in highlights
    assert "data-journey" not in site.test_client().get("/albums/a").text  # a visitor's page has none of it


def test_on_an_album_the_server_works_out_the_size_and_how_far_they_got(site, member):
    beacon(member, {**GOOD, "total": 999, "reached": 1, "furthest": 4})  # the page's own numbers are not trusted
    [(*_, detail)] = views(site, "visit.")
    assert detail["total"] == 5 and detail["reached"] == 4
    beacon(member, {**GOOD, "visit": "k3x9a2", "furthest": 7, "reached": 3})  # photo 7 is in another album: use the page's number
    assert views(site, "visit.")[-1][4]["reached"] == 3


def test_a_highlights_visit_can_name_any_liked_photo(site, member):
    assert beacon(member, {"page": "@highlights", "visit": "hl1234", "seconds": 12, "reached": 3, "width": 412, "zoom": "large",
                           "dwell": [[1, 1200], [7, 3000]]}).status_code == 204
    [(_, _, target_type, target_id, detail)] = views(site, "visit.")
    assert target_type is None and target_id is None and detail["page"] == "@highlights" and detail["dwell"] == [[1, 1200], [7, 3000]]


def test_the_beacon_needs_csrf_and_a_known_page_and_valid_json(site, member):
    assert beacon(member, GOOD, token="wrong").status_code == 400
    assert beacon(member, {**GOOD, "page": "nope"}).status_code == 400
    assert beacon(member, {**GOOD, "page": 7}).status_code == 400
    assert beacon(member, "not json").status_code == 400
    assert beacon(member, "[1, 2]").status_code == 400
    assert views(site, "visit.") == []


def test_a_visitor_cannot_send_visits(site, client):
    r = client.post("/journey", data={"data": json.dumps(GOOD), "csrf": csrf_of(client, "/join")})
    assert r.status_code == 204 and views(site, "visit.") == []


def test_invalid_numbers_and_photos_are_dropped_not_stored(site, member):
    beacon(member, {**GOOD, "visit": "BAD VISIT!", "zoom": "huge", "width": 5, "total": -1, "reached": "4", "pauses": True,
                    "seconds": 99999,
                    "dwell": [[1, 500], [1, 600], [6, 700], [99, 300], [2, 0], [3, -5], [4, 700000], ["x", 1], [5], "z"],
                    "viewer": [[2, 100], [7, 100]]})
    [(*_, detail)] = views(site, "visit.")
    assert detail["dwell"] == [[1, 500]]  # a repeat, another album's photo, an unknown one and bad times are gone
    assert detail["viewer"] == [[2, 100]]
    for key in ("visit", "zoom", "width"):
        assert key not in detail
    assert detail["total"] == 5  # the server's own count, whatever the page said
    assert detail["page"] == "a" and "reached" not in detail and "seconds" not in detail and "pauses" not in detail


def test_a_visit_with_nothing_in_it_is_not_stored(site, member):
    assert beacon(member, {"page": "a", "visit": "empty1", "seconds": 1, "reached": 0, "dwell": [], "viewer": []}).status_code == 204
    assert views(site, "visit.") == []
    assert beacon(member, {"page": "a", "visit": "empty2", "seconds": 2}).status_code == 204  # two seconds on the page counts
    assert len(views(site, "visit.")) == 1


def test_a_huge_beacon_is_refused_and_the_lists_are_capped(site, member):
    assert beacon(member, "x" * 41_000).status_code == 413
    make_album(site, "big", 700, "Big")
    conn = db.connect(site.config["DATABASE"])
    ids = [r[0] for r in conn.execute("SELECT id FROM photos WHERE album_id = 3")]
    beacon(member, {"page": "big", "seconds": 30, "dwell": [[i, 500] for i in ids]})
    [(*_, detail)] = views(site, "visit.")
    assert len(detail["dwell"]) == 600


def test_beacons_are_rate_limited_per_address(site, member, monkeypatch):
    monkeypatch.setattr("app.journeys.ip_beacons.limit", 3)
    assert [beacon(member, GOOD).status_code for _ in range(5)] == [204, 204, 204, 429, 429]


def test_an_admin_visit_is_marked(site, client):
    sign_in(client, level="super")
    beacon(client, GOOD)
    assert views(site, "visit.")[-1][4]["admin"] is True


# ---- retention -----------------------------------------------------------------------------------------------------

def test_browsing_is_kept_180_days_and_the_audit_90(app):
    def add(days, action):
        execute(app, "INSERT INTO events (ts, action) VALUES (datetime('now', ?), ?)", f"-{days} days", action)
    for days in (89, 91, 179, 181):
        add(days, "member.logged_out")
        add(days, "view.album")
        add(days, "visit.page")
    conn = db.connect(app.config["DATABASE"])
    assert prune(conn) == 3 + 2  # audit events older than 90 days (91, 179, 181) and browsing older than 180 (181, twice)
    conn.commit()
    kept = sorted((r["action"], round(r["age"])) for r in conn.execute(
        "SELECT action, julianday('now') - julianday(ts) AS age FROM events"))
    assert kept == [("member.logged_out", 89), ("view.album", 89), ("view.album", 91), ("view.album", 179),
                    ("visit.page", 89), ("visit.page", 91), ("visit.page", 179)]


def test_the_prune_command_has_a_separate_browsing_limit(app):
    execute(app, "INSERT INTO events (ts, action) VALUES (datetime('now', '-100 days'), 'view.album')")
    execute(app, "INSERT INTO events (ts, action) VALUES (datetime('now', '-100 days'), 'member.logged_out')")
    out = app.test_cli_runner().invoke(args=["prune-events"]).output
    assert "Deleted 1 events (audit older than 90 days, browsing older than 180)" in out
    out = app.test_cli_runner().invoke(args=["prune-events", "--usage-days", "30"]).output
    assert "Deleted 1 events" in out


# ---- the page script (its behaviour is checked in a real browser by scripts/journey_check.py) ----------------------

def test_the_page_script_sends_nothing_while_scrolling_and_only_one_summary_on_leaving(site, member):
    js = member.get("/static/js/journey.js").text
    assert "IntersectionObserver" in js and "navigator.sendBeacon" in js and "visibilitychange" in js and "pagehide" in js
    scroll = js[js.index('addEventListener("scroll"'):js.index("}, { passive: true })")]
    assert "fetch" not in scroll and "sendBeacon" not in scroll and "{ passive: true }" in js  # a timestamp, nothing more
    assert js.count("sendBeacon(") == 1  # one place that sends
    assert 'document.getElementById("grid")' in js and "dataset.journey" in js  # does nothing on a page without the attribute


def test_the_viewer_tells_the_page_which_photo_it_shows_and_when_it_closes(site, member):
    js = member.get("/static/js/gallery.js").text
    assert '"viewer:photo"' in js and '"viewer:close"' in js
    assert "announce();" in js and 'pswp.on("change", announce)' in js  # including the photo it opened on
