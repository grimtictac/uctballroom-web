"""The admin audit screen: who can see it, what it shows, the filters and the paging."""
import html as htmllib
import re

import pytest
from fakes import FakeClient
from members_helpers import execute, join, query
from test_admin import make_album, sign_in

from app.audit import ACTIONS, GROUPS
from app.storage import Storage


@pytest.fixture
def site(app):
    app.extensions["storage"] = Storage(FakeClient(), "b", "https://cdn.example")
    make_album(app, "a", 3, "Alpha")
    return app


def add_event(app, ts, action, user_id=None, target=None, detail=None):
    target_type, target_id = target or (None, None)
    execute(app, "INSERT INTO events (ts, user_id, action, target_type, target_id, detail) VALUES (?, ?, ?, ?, ?, ?)",
            ts, user_id, action, target_type, target_id, detail)


@pytest.fixture
def admin(site, client, sent):
    sign_in(client, level="super")  # member 1
    execute(site, "DELETE FROM events")  # signing in recorded events of its own: start from a clean slate
    return client


def member(site, email, name, number):
    join(site.test_client(), email=email, full_name=name, student_number=number)
    execute(site, "DELETE FROM events")  # joining recorded events of its own: the tests add the ones they want
    return query(site, "SELECT id FROM users WHERE email = ?", email)[0][0]


def rows(html):
    """(when, who, what) text of each row, newest first."""
    out = []
    for tr in re.findall(r"<tr>(.*?)</tr>", html, re.DOTALL)[0:]:
        cells = [re.sub(r"\s+", " ", htmllib.unescape(re.sub(r"<[^>]+>", "", c))).strip() for c in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.DOTALL)]
        if cells:
            out.append(cells)
    return out


def test_only_admins_can_open_the_audit_screen(site, client, sent):
    assert client.get("/admin/audit").status_code == 404
    c = site.test_client()
    join(c, email="pat@example.com", full_name="Pat Plain", student_number="PATPAT001")
    assert c.get("/admin/audit").status_code == 404
    sign_in(client)
    assert client.get("/admin/audit").status_code == 200
    assert 'href="/admin/audit"' in client.get("/admin/members").text  # in the admin menu


def test_it_lists_events_newest_first_with_who_and_what(site, admin):
    pat = member(site, "pat@example.com", "Pat Plain", "PATPAT001")
    add_event(site, "2026-12-01 10:00:00", "photo.liked", pat, ("photo", 2), '{"album": "a"}')
    add_event(site, "2026-12-01 11:00:00", "admin.membership_approved", 1, ("member", pat), '{"year": 2026}')
    add_event(site, "2026-12-01 12:00:00", "member.logged_out", None)
    got = rows(admin.get("/admin/audit").text)
    assert got[0] == ["01 Dec 14:00:00", "not logged in", "Logged out"]  # 12:00 UTC is 14:00 in South Africa
    assert got[1][2] == "Approved a membership Pat Plain · year: 2026"
    assert got[2][1] == "Pat Plain" and got[2][2] == "Liked a photo photo 2 · album: a"
    assert 'href="/photo/2"' in admin.get("/admin/audit").text and f'/admin/members/{pat}"' in admin.get("/admin/audit").text


def test_the_time_is_south_african_and_the_utc_time_is_on_hover(site, admin):
    add_event(site, "2026-12-01 21:59:59", "member.logged_out")
    html = admin.get("/admin/audit").text
    assert "01 Dec 23:59:59" in html and 'title="2026-12-01 21:59:59 UTC"' in html


def test_filter_by_member_finds_what_they_did_and_what_was_done_to_them(site, admin):
    pat = member(site, "pat@example.com", "Pat Plain", "PATPAT001")
    lee = member(site, "lee@example.com", "Lee Other", "LEEOTH001")
    add_event(site, "2026-12-01 10:00:00", "photo.liked", pat, ("photo", 1), '{"album": "a"}')
    add_event(site, "2026-12-01 10:01:00", "photo.liked", lee, ("photo", 2), '{"album": "a"}')
    add_event(site, "2026-12-01 10:02:00", "admin.competitive_marked", 1, ("member", pat))
    for query_text in ("Pat", "pat@example", str(pat), "pat plain"[:3]):
        got = rows(admin.get("/admin/audit", query_string={"member": query_text}).text)
        whats = [r[2] for r in got]
        assert any("Liked a photo photo 1" in w for w in whats) and any("competitive" in w.lower() for w in whats), query_text
        assert not any("photo 2" in w for w in whats), query_text  # Lee's like is not Pat's
    assert rows(admin.get("/admin/audit", query_string={"member": "%"}).text) == []  # no wildcard surprises


def test_filter_by_action_and_by_group(site, admin):
    add_event(site, "2026-12-01 10:00:00", "photo.liked", 1, ("photo", 1), '{"album": "a"}')
    add_event(site, "2026-12-01 10:01:00", "member.logged_out", 1)
    add_event(site, "2026-12-01 10:02:00", "admin.albums_reordered", 1, None, '{"slugs": ["a"]}')
    assert [r[2][:5] for r in rows(admin.get("/admin/audit", query_string={"action": "photo.liked"}).text)] == ["Liked"]
    assert [r[2] for r in rows(admin.get("/admin/audit", query_string={"action": "group:admin"}).text)] == ["Reordered the albums · slugs: a"]
    assert len(rows(admin.get("/admin/audit", query_string={"action": "group:logins"}).text)) == 1
    assert len(rows(admin.get("/admin/audit", query_string={"action": "made.up"}).text)) == 3  # an unknown action filters nothing


def test_filter_by_date_uses_south_african_days(site, admin):
    add_event(site, "2026-12-01 21:59:59", "member.logged_out", 1)  # 23:59:59 on 1 Dec in South Africa
    add_event(site, "2026-12-01 22:00:00", "member.logged_in", 1, None, '{"method": "code"}')  # 00:00:00 on 2 Dec
    on_second = rows(admin.get("/admin/audit", query_string={"from": "2026-12-02", "to": "2026-12-02"}).text)
    assert [r[2][:9] for r in on_second] == ["Logged in"]
    on_first = rows(admin.get("/admin/audit", query_string={"from": "2026-12-01", "to": "2026-12-01"}).text)
    assert [r[2] for r in on_first] == ["Logged out"]
    assert len(rows(admin.get("/admin/audit", query_string={"from": "nonsense", "to": "2026-99-99"}).text)) == 2  # bad dates ignored


def test_paging_100_at_a_time_keeps_the_filters(site, admin):
    for i in range(105):
        add_event(site, f"2026-12-01 10:{i // 60:02d}:{i % 60:02d}", "member.logged_out", 1)
    add_event(site, "2026-12-01 09:00:00", "photo.liked", 1, ("photo", 1), '{"album": "a"}')
    first = admin.get("/admin/audit", query_string={"action": "member.logged_out"}).text
    assert len(rows(first)) == 100
    older = re.search(r'href="([^"]*before=[^"]+)"', first).group(1).replace("&amp;", "&")
    assert "action=member.logged_out" in older
    second = admin.get(older).text
    assert len(rows(second)) == 5 and not re.search(r'<a class="btn" href="[^"]*before=', second)  # no Older link on the last page
    assert len(rows(admin.get("/admin/audit").text)) == 100  # unfiltered: still a page of 100


def test_html_in_names_and_details_is_escaped(site, admin):
    evil = member(site, "x@example.com", "<script>alert(1)</script>", "XXXXXX001")
    add_event(site, "2026-12-01 10:00:00", "member.profile_saved", evil, None, '{"fields": ["<b>x</b>"]}')
    html = admin.get("/admin/audit").text
    assert "<script>alert(1)</script>" not in html and "<b>x</b>" not in html and "&lt;script&gt;" in html


def test_the_empty_screen_says_so(site, admin):
    assert "Nothing recorded." in admin.get("/admin/audit").text
    assert "Nothing recorded for these filters." in admin.get("/admin/audit", query_string={"member": "zzz"}).text


def test_every_action_is_in_exactly_one_filter_group():
    grouped = [code for _, codes in GROUPS.values() for code in codes]
    assert sorted(grouped) == sorted(ACTIONS) and len(grouped) == len(set(grouped))


def test_an_album_event_shows_the_album_once_and_empty_details_are_left_out(site, admin):
    add_event(site, "2026-12-01 10:00:00", "admin.featured_changed", 1, ("album", 1), '{"album": "a", "added": [3, 4], "removed": []}')
    [row] = rows(admin.get("/admin/audit").text)
    assert row[2] == "Changed an album's featured photos a · added: 3, 4"  # the album once; the empty 'removed' is not shown
    assert 'href="/admin/albums/a"' in admin.get("/admin/audit").text


def test_a_browsing_visit_shows_a_short_summary_not_the_per_photo_lists(site, admin):
    add_event(site, "2026-12-01 10:00:00", "visit.page", 1, ("album", 1),
              '{"page": "a", "visit": "abc123", "total": 3, "reached": 2, "seconds": 40, "dwell": [[1, 2000], [2, 900]], "viewer": [[2, 5000]]}')
    [row] = rows(admin.get("/admin/audit", query_string={"action": "group:browsing"}).text)
    assert row[2].startswith("Looked through a page") and "reached: 2" in row[2] and "seconds: 40" in row[2]
    assert "dwell" not in row[2] and "viewer" not in row[2] and "abc123" not in row[2]
    assert row[2].startswith("Looked through a page a ·") and 'href="/admin/albums/a"' in admin.get("/admin/audit").text
