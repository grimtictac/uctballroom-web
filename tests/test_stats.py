import json

import pytest
from fakes import FakeClient
from members_helpers import query
from test_admin import make_album, sign_in

from app.storage import Storage


@pytest.fixture
def site(app):
    app.extensions["storage"] = Storage(FakeClient(), "b", "https://cdn.example")
    make_album(app, "oweek", 10, "O-Week")
    make_album(app, "other", 3, "Other")
    return app


def beacon(client, **data):
    return client.post("/stats", data={"data": json.dumps({"page": "oweek", **data})})


def depth(app):
    return [tuple(r) for r in query(app, "SELECT tenth, visits FROM album_depth ORDER BY tenth")]


def opens(app):
    return {r[0]: r[1] for r in query(app, "SELECT photo_id, opens FROM photo_opens")}


def test_a_visitor_needs_no_session_or_token_and_gets_no_cookie(site, client):
    r = beacon(client, reached=5, opened=[1])
    assert r.status_code == 204 and "Set-Cookie" not in r.headers
    assert depth(site) == [(5, 1)] and opens(site) == {1: 1}


def test_depth_is_kept_in_tenths_and_the_end_is_its_own_bucket(site, client):
    for reached in (1, 4, 5, 9, 10):
        beacon(client, reached=reached)
    assert depth(site) == [(1, 1), (4, 1), (5, 1), (9, 1), (10, 1)]  # reached * 10 // 10 photos
    beacon(client, reached=10)
    assert depth(site)[-1] == (10, 2)


def test_counts_add_up_per_photo_and_a_photo_from_another_album_is_ignored(site, client):
    beacon(client, opened=[1, 2])
    beacon(client, opened=[2, 3])
    other = query(site, "SELECT MIN(id) FROM photos WHERE album_id = (SELECT id FROM albums WHERE slug = 'other')")[0][0]
    beacon(client, opened=[other, 99999])
    assert opens(site) == {1: 1, 2: 2, 3: 1}


def test_nonsense_is_refused_or_ignored_and_nothing_is_stored(site, client):
    assert client.post("/stats", data={"data": "not json"}).status_code == 400
    assert client.post("/stats", data={"data": json.dumps([1])}).status_code == 400
    assert client.post("/stats", data={"data": json.dumps({"page": "nope", "reached": 1})}).status_code == 400
    assert client.post("/stats", data={"data": "x" * 9000}).status_code == 413
    assert beacon(client, reached=0, opened=["a", True, -3, None]).status_code == 204  # nothing valid in it
    assert beacon(client, reached=11).status_code == 204 and beacon(client, reached="5").status_code == 204
    assert depth(site) == [] and opens(site) == {}


def test_a_logged_in_member_or_admin_is_not_counted(site, client):
    sign_in(client, level="admin")
    assert beacon(client, reached=5, opened=[1]).status_code == 204
    assert depth(site) == [] and opens(site) == {}


def test_nothing_is_counted_while_the_switch_is_off(site, client):
    site.config["STATS_ENABLED"] = False
    assert beacon(client, reached=5, opened=[1]).status_code == 204
    assert depth(site) == [] and opens(site) == {}


def test_an_address_may_send_only_so_many(site, client):
    codes = [beacon(client, reached=1).status_code for _ in range(122)]
    assert codes[:120] == [204] * 120 and codes[120:] == [429, 429]


def test_deleting_a_photo_or_album_takes_its_counts_with_it(site, client):
    beacon(client, reached=3, opened=[1])
    from members_helpers import execute
    execute(site, "DELETE FROM photos WHERE id = 1")
    assert opens(site) == {}
    execute(site, "DELETE FROM albums WHERE slug = 'oweek'")
    assert depth(site) == []


# ---- the page: script, footer line, and who gets them -----------------------------------------------------------------------------------

def test_a_visitor_to_an_album_gets_the_counter_script_and_no_notice(site, client):
    html = client.get("/albums/oweek").text
    assert 'data-stats="oweek"' in html and "js/stats.js" in html
    assert "We count" not in html and "cookie" not in html.lower()  # nothing identifies anyone, so there is nothing to give notice of


def test_the_script_is_not_on_the_page_when_switched_off_or_for_an_admin(site, client):
    site.config["STATS_ENABLED"] = False
    html = client.get("/albums/oweek").text
    assert "data-stats" not in html and "stats.js" not in html
    site.config["STATS_ENABLED"] = True
    sign_in(client, level="admin")
    html = client.get("/albums/oweek").text
    assert "data-stats" not in html and "stats.js" not in html  # an admin is not counted, so no script is sent


# ---- the admin screen ---------------------------------------------------------------------------------------------------------------

def test_the_counts_screen_shows_depth_per_album_and_the_most_opened_photos(site, client):
    visitor = site.test_client()
    for reached in (10, 10, 4):
        beacon(visitor, reached=reached, opened=[2])
    beacon(visitor, opened=[1])
    sign_in(client, level="admin")
    html = client.get("/admin/counts").text
    assert "O-Week" in html and "<td>1</td><td>3</td>" in html  # one visitor-day, three visits counted
    assert "Reached the end" in html and "2 (67%)" in html and "80% of the album" in html  # tenths 10, 10 and 4: on average 8
    flat = " ".join(html.split())
    assert "3 opens, 1 visitor-day" in flat and "1 open, 1 visitor-day" in flat
    assert flat.index("3 opens") < flat.index("1 open,")  # the most opened first
    assert "Counts</a>" in html  # the admin nav link
    assert "Visitors per day" in html and "<strong>1</strong>" in html


def test_the_counts_screen_is_admin_only_and_remembers_the_period(site, client):
    assert client.get("/admin/counts").status_code in (302, 404)
    sign_in(client, level="admin")
    assert "<strong>last 7 days</strong>" in client.get("/admin/counts?days=7").text
    assert "<strong>last 30 days</strong>" in client.get("/admin/counts?days=999").text  # anything else falls back
    site.config["STATS_ENABLED"] = False
    assert "switched off" in client.get("/admin/counts").text


# ---- unique visitors per day, with no cookie ----------------------------------------------------------------------------------------

def uniques(app):
    return {
        "site": [tuple(r) for r in query(app, "SELECT visitors FROM daily_visitors")],
        "album": [tuple(r) for r in query(app, "SELECT visitors FROM album_visitors")],
        "openers": {r[0]: r[1] for r in query(app, "SELECT photo_id, openers FROM photo_opens")},
    }


def test_the_same_visitor_twice_in_a_day_is_one_visitor_but_two_visits(site, client):
    beacon(client, reached=3, opened=[1])
    beacon(client, reached=8, opened=[1, 2])
    u = uniques(site)
    assert u["site"] == [(1,)] and u["album"] == [(1,)] and u["openers"] == {1: 1, 2: 1}
    assert sum(v for _, v in depth(site)) == 2 and opens(site) == {1: 2, 2: 1}  # visits and opens still add up


def test_a_different_browser_or_address_is_a_different_visitor(site):
    def send(browser, address="10.0.0.1"):
        site.test_client().post("/stats", data={"data": json.dumps({"page": "oweek", "reached": 2, "opened": [1]})},
                                headers={"User-Agent": browser}, environ_overrides={"REMOTE_ADDR": address})
    send("Phone")
    send("Laptop")
    assert uniques(site)["site"] == [(2,)] and uniques(site)["openers"] == {1: 2}
    send("Phone", address="10.9.9.9")
    send("Phone")  # the first visitor again
    assert uniques(site)["site"] == [(3,)] and uniques(site)["openers"] == {1: 3}


def test_the_key_is_different_every_day_and_holds_no_address(site):
    from app.stats import visitor_key
    with site.app_context():
        a, b = visitor_key("2026-12-08", "10.0.0.1", "Phone"), visitor_key("2026-12-09", "10.0.0.1", "Phone")
        assert a != b and a == visitor_key("2026-12-08", "10.0.0.1", "Phone") and "10.0.0.1" not in a and len(a) == 32
        site.config["SECRET_KEY"] = "another secret"
        assert visitor_key("2026-12-08", "10.0.0.1", "Phone") != a  # without the site's secret nobody can recompute it


def test_yesterdays_hashes_are_deleted_by_the_first_beacon_of_the_next_day_but_the_totals_stay(site, client):
    from members_helpers import execute
    execute(site, "INSERT INTO seen (day, kind, key, ref) VALUES ('2000-01-01', 'site', 'old', 0)")
    execute(site, "INSERT INTO daily_visitors (day, visitors) VALUES ('2000-01-01', 7)")
    beacon(client, reached=1)
    assert [tuple(r) for r in query(site, "SELECT day FROM seen WHERE day < '2001-01-01'")] == []
    assert [tuple(r) for r in query(site, "SELECT visitors FROM daily_visitors WHERE day = '2000-01-01'")] == [(7,)]
    assert {r[0] for r in query(site, "SELECT kind FROM seen")} == {"site", "album"}


def test_no_cookie_is_ever_set_even_after_several_visits(site, client):
    for _ in range(3):
        assert "Set-Cookie" not in beacon(client, reached=2, opened=[1]).headers
