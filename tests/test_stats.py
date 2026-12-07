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

def test_a_visitor_to_an_album_gets_the_counter_script_and_the_footer_line(site, client):
    html = client.get("/albums/oweek").text
    assert 'data-stats="oweek"' in html and "js/stats.js" in html
    assert "Nothing identifies you" in html and "Nothing identifies you" in client.get("/").text


def test_nothing_of_it_is_on_the_page_when_switched_off_or_for_an_admin(site, client):
    site.config["STATS_ENABLED"] = False
    html = client.get("/albums/oweek").text
    assert "data-stats" not in html and "stats.js" not in html and "Nothing identifies you" not in html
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
    assert "O-Week" in html and "3</td>" in html  # three visits counted
    assert "Reached the end" in html and "2 (67%)" in html and "80% of the album" in html  # tenths 10, 10 and 4: on average 8
    flat = " ".join(html.split())
    assert "3 opens" in flat and "1 open " in flat and flat.index("3 opens") < flat.index("1 open ")  # the most opened first
    assert "Counts</a>" in html  # the admin nav link


def test_the_counts_screen_is_admin_only_and_remembers_the_period(site, client):
    assert client.get("/admin/counts").status_code in (302, 404)
    sign_in(client, level="admin")
    assert "<strong>last 7 days</strong>" in client.get("/admin/counts?days=7").text
    assert "<strong>last 30 days</strong>" in client.get("/admin/counts?days=999").text  # anything else falls back
    site.config["STATS_ENABLED"] = False
    assert "switched off" in client.get("/admin/counts").text
