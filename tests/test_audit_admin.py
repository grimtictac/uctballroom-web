"""The audit events for likes and for every admin action."""
import json
import re
from pathlib import Path

import pytest
from fakes import FakeClient
from members_helpers import csrf_of, join, png, query
from test_admin import make_album, post, sign_in, token

from app.audit import ACTION_TYPES
from app.storage import Storage


@pytest.fixture
def site(app):
    app.extensions["storage"] = Storage(FakeClient(), "b", "https://cdn.example")
    make_album(app, "a", 4, "Alpha")
    make_album(app, "b", 2, "Bravo")
    return app


def events(app, prefix=""):
    rows = query(app, "SELECT * FROM actions WHERE type LIKE ? ORDER BY id", prefix + "%")
    return [(r["type"], r["user_id"], r["target_type"], r["target_id"], json.loads(r["detail"]) if r["detail"] else None)
            for r in rows]


def last(app):
    return events(app)[-1]


# ---- likes ---------------------------------------------------------------------------------------------------------

def likes(client, add=(), remove=()):
    return client.post("/likes", json={"add": list(add), "remove": list(remove)}, headers={"X-CSRF-Token": token(client)})


def test_every_real_like_and_unlike_is_recorded_once_per_photo_with_its_album(site, client, sent):
    join(client)
    likes(client, add=[1, 2, 5])
    assert events(site, "photo.") == [("photo.liked", 1, "photo", 1, {"album": "a"}), ("photo.liked", 1, "photo", 2, {"album": "a"}),
                                      ("photo.liked", 1, "photo", 5, {"album": "b"})]
    likes(client, add=[1, 2])  # already liked: nothing changed, so nothing recorded
    assert len(events(site, "photo.")) == 3
    likes(client, remove=[1, 3])  # 3 was never liked
    assert events(site, "photo.")[-1] == ("photo.unliked", 1, "photo", 1, {"album": "a"}) and len(events(site, "photo.")) == 4
    likes(client, add=[3], remove=[2])  # one request can do both, as the selection bar does
    assert [e[0:4] for e in events(site, "photo.")[-2:]] == [("photo.liked", 1, "photo", 3), ("photo.unliked", 1, "photo", 2)]


def test_a_like_of_a_photo_that_does_not_exist_is_not_recorded(site, client, sent):
    join(client)
    likes(client, add=[999], remove=[998])
    assert events(site, "photo.") == []


def test_the_plain_form_like_is_recorded_too(site, client, sent):
    join(client)
    client.post("/likes/1", data={"liked": "1", "csrf": csrf_of(client, "/me")})
    assert last(site) == ("photo.liked", 1, "photo", 1, {"album": "a"})
    client.post("/likes/1", data={"liked": "0", "csrf": csrf_of(client, "/me")})
    assert last(site)[0] == "photo.unliked"


# ---- admin actions -------------------------------------------------------------------------------------------------

@pytest.fixture
def admin(site, client, sent):
    """The super admin (member 1), signed in on `client`; photos 1-4 are in album 'a', 5-6 in 'b'."""
    sign_in(client, level="super")
    return client


def other_member(site, email="pat@example.com", name="Pat Plain", number="PATPAT001", proof=False):
    c = site.test_client()
    join(c, email=email, full_name=name, student_number=number, proof=png() if proof else None)
    return query(site, "SELECT id FROM users WHERE email = ?", email)[0][0]


def form(client, url, **data):
    return client.post(url, data={**data, "csrf": csrf_of(client, "/admin/members")})


def test_appointing_and_removing_an_admin_are_recorded(site, admin):
    uid = other_member(site)
    form(admin, "/admin/admins", email="pat@example.com")
    assert last(site) == ("admin.appointed", 1, "member", uid, None)
    form(admin, f"/admin/admins/{uid}/remove")
    assert last(site) == ("admin.removed", 1, "member", uid, None)


def test_member_admin_actions_are_recorded_against_the_member(site, admin):
    uid = other_member(site, proof=True)
    year = query(site, "SELECT year FROM memberships WHERE user_id = ?", uid)[0][0]
    form(admin, f"/admin/members/{uid}/approve", approve="1", year=year)
    assert last(site) == ("admin.membership_approved", 1, "member", uid, {"year": year})
    form(admin, f"/admin/members/{uid}/approve", approve="0", year=year)
    assert last(site) == ("admin.membership_unapproved", 1, "member", uid, {"year": year})
    form(admin, f"/admin/members/{uid}/competitive", competitive="1")
    assert last(site) == ("admin.competitive_marked", 1, "member", uid, None)
    form(admin, f"/admin/members/{uid}/competitive", competitive="0")
    assert last(site) == ("admin.competitive_unmarked", 1, "member", uid, None)
    form(admin, f"/admin/members/{uid}/email", email="new@example.com")
    assert last(site) == ("admin.email_changed", 1, "member", uid, None)
    assert "new@example.com" not in json.dumps(last(site))  # no addresses in the record
    admin.get(f"/admin/members/{uid}/proof?year={year}")
    assert last(site) == ("admin.proof_viewed", 1, "member", uid, {"year": year})
    form(admin, f"/admin/members/{uid}/logout-all")
    assert last(site) == ("admin.member_logged_out", 1, "member", uid, None)


def test_album_and_photo_admin_actions_are_recorded(site, admin):
    post(admin, "/admin/albums/order", {"slugs": ["b", "a"]})
    assert last(site) == ("admin.albums_reordered", 1, None, None, {"slugs": ["b", "a"]})
    post(admin, "/admin/photos/no-feature", {"ids": [1, 2], "on": True})
    assert last(site) == ("admin.photos_opted_out", 1, None, None, {"ids": [1, 2]})
    post(admin, "/admin/photos/no-feature", {"ids": [2], "on": False})
    assert last(site) == ("admin.photos_allowed", 1, None, None, {"ids": [2]})
    post(admin, "/admin/albums/a/featured", {"add": [3, 4]})
    assert last(site) == ("admin.featured_changed", 1, "album", 1, {"album": "a", "added": [3, 4], "removed": []})
    post(admin, "/admin/albums/a/crop", {"fit": "full", "items": [{"photo_id": 3, "x": 40, "y": 60}]})
    assert last(site) == ("admin.featured_reframed", 1, "album", 1, {"album": "a", "fit": "full"})
    post(admin, "/admin/photos/delete", {"ids": [6]})
    assert last(site) == ("admin.photos_deleted", 1, None, None, {"ids": [6]})


def test_groups_and_panel_settings_are_recorded(site, admin):
    gid = post(admin, "/admin/albums/a/groups", {"start": 2}).get_json()["group"]
    assert last(site) == ("admin.group_started", 1, "album", 1, {"album": "a", "photo": 2, "group_id": gid})
    post(admin, f"/admin/groups/{gid}/people", {"names": ["Alice Smith", "Bob Jones"]})
    assert last(site) == ("admin.group_named", 1, None, None, {"group_id": gid, "names": ["Alice Smith", "Bob Jones"]})
    post(admin, f"/admin/groups/{gid}/delete", {})
    assert last(site) == ("admin.group_removed", 1, None, None, {"group_id": gid})
    post(admin, "/admin/settings", {"mode": "slide", "seconds": 6, "double_tap_ms": 260})
    action, user, _, _, detail = last(site)
    assert (action, user) == ("admin.settings_changed", 1) and detail["changes"]["double_tap_ms"] == "260"
    assert detail["changes"]["featured_mode"] == "slide"


def test_admin_actions_that_change_nothing_are_not_recorded(site, admin):
    before = len(events(site, "admin."))
    post(admin, "/admin/photos/no-feature", {"ids": [999], "on": True})  # refused: the photo does not exist
    form(admin, "/admin/admins", email="nobody@example.com")
    assert len(events(site, "admin.")) == before


def test_every_action_code_in_the_code_is_known_and_every_known_one_is_used():
    used = set()
    for path in Path("app").rglob("*.py"):
        if path.name == "audit.py":
            continue
        used |= set(re.findall(r'(?:record_action|record_view|alog)\([^"\n]*"([a-z_]+\.[a-z_]+)"', path.read_text()))
    assert used <= set(ACTION_TYPES), sorted(used - set(ACTION_TYPES))
    assert set(ACTION_TYPES) <= used, sorted(set(ACTION_TYPES) - used)  # a listed action nothing records is a gap
