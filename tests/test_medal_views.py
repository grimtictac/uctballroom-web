"""The coordinator's screen (app/medal/views.py): who can see it, that each action does what it says and is recorded with who did it, and
that a refused action says why and changes nothing."""
import re

import pytest
from medal_helpers import connection, make_user
from members_helpers import query
from test_admin import sign_in

from app.medal import commands as cmd
from app.medal import queries as q

URL = "/admin/medals"


@pytest.fixture
def people(app):
    return {
        "ann": make_user(app, "Ann Lee", "bronze", "follow", "0821110001", "LEEANN001"),
        "jon": make_user(app, "Jon Smith", "bronze", "lead", "0821110002", "SMTJON001"),
        "kim": make_user(app, "Kim Park", "silver", "follow", "0821110003"),
    }


@pytest.fixture
def admin(app, client, people):
    sign_in(client, level="admin")
    return client


def csrf(client):
    return re.search(r'name="csrf" value="([^"]+)"', client.get(URL).text).group(1)


def post(client, path, **data):
    return client.post(URL + path, data={"csrf": csrf(client), **data}, follow_redirects=True)


def enter(client, user_id, **extra):
    return post(client, "/entry", user_id=user_id, **extra)


def entry_ids(app):
    return {r["full_name"]: r["id"] for r in query(app, "SELECT e.id, u.full_name FROM entries e JOIN users u ON u.id = e.user_id")}


def audit(app, prefix="medal."):
    return [r["type"] for r in query(app, "SELECT type FROM actions WHERE type LIKE ? ORDER BY id", prefix + "%")]


def test_only_admins_see_the_screen_and_it_is_in_the_admin_nav(app, client):
    assert client.get(URL).status_code in (302, 404) and client.post(URL + "/entry", data={"user_id": 1}).status_code in (302, 400, 404)
    sign_in(client, level="admin")
    html = client.get(URL).text
    assert client.get(URL).status_code == 200 and "Medal tests" in html and "Medals</a>" in html


def test_a_post_without_the_csrf_token_is_refused(admin, people):
    assert admin.post(URL + "/entry", data={"user_id": people["ann"]}).status_code == 400


def test_an_empty_competition_says_so_and_offers_the_members_who_can_be_entered(admin):
    html = admin.get(URL).text
    assert "Nobody is entered yet" in html and "Ann Lee" in html and "Jon Smith" in html and "No events yet" in html


def test_entering_a_member_shows_them_audited_with_who_did_it(app, admin, people):
    html = enter(admin, people["ann"]).text
    assert "Ann Lee" in html and "Bronze" in html and "Seeking" in html
    [row] = query(app, "SELECT u.full_name AS who, a.type FROM actions a JOIN users u ON u.id = a.user_id WHERE a.type = 'medal.entry_created'")
    assert row["who"] != "Ann Lee" and "Entered a member in the competition" in admin.get(URL).text  # the admin did it, and the page says so
    assert "already entered" in enter(admin, people["ann"]).text


def test_naming_a_partner_and_the_partner_naming_back_confirms_the_pair(app, admin, people):
    enter(admin, people["ann"]), enter(admin, people["jon"])
    ids = entry_ids(app)
    html = post(admin, "/partner", entry_id=ids["Jon Smith"], target=ids["Ann Lee"]).text
    assert "Pending" in html
    html = post(admin, "/partner", entry_id=ids["Ann Lee"], target=ids["Jon Smith"]).text
    assert "Confirmed" in html and "Pending" not in html.split("Partnerships (")[1].split("What happened")[0]


def test_a_typed_name_waits_in_the_queue_with_suggestions_and_can_be_linked_or_turned_down(app, admin, people):
    enter(admin, people["ann"]), enter(admin, people["jon"])
    ids = entry_ids(app)
    html = post(admin, "/partner", entry_id=ids["Ann Lee"], text="Jon Smith").text
    assert "waiting to be matched (1)" in html and "That is them" in html and "name+level" in html
    with connection(app) as c:
        naming = q.unresolved_namings(c, 1)[0]["id"]
    html = post(admin, "/link", naming_id=naming, entry_id=ids["Jon Smith"], do="link", evidence="name+level").text
    assert "waiting to be matched (0)" in html and "medal.partner_linked" in audit(app)


def test_an_event_is_made_and_a_couple_entered_moved_and_taken_out(app, admin, people):
    enter(admin, people["ann"]), enter(admin, people["jon"])
    ids = entry_ids(app)
    post(admin, "/partner", entry_id=ids["Ann Lee"], target=ids["Jon Smith"])
    assert "Beginner Medal Test 5" in post(admin, "/event", name="Beginner Medal Test 5", level="beginner", starts_at="10:30").text
    post(admin, "/event", name="Bronze Ballroom")
    with connection(app) as c:
        e1, e2 = (r["id"] for r in q.events(c, 1))
        pid = q.partnerships(c, 1)[0]["id"]
    html = post(admin, "/enter", event_id=e1, partnership_id=pid).text
    assert "Ann Lee &amp; Jon Smith" in html or "Ann Lee" in html.split("Beginner Medal Test 5")[1]
    assert "Done." not in post(admin, "/enter", event_id=e1, partnership_id=pid).text  # already there: refused with the database untouched
    [couple] = query(app, "SELECT id FROM event_entries")
    post(admin, f"/couple/{couple['id']}", do="move", event_id=e2)
    assert query(app, "SELECT event_id FROM event_entries")[0]["event_id"] == e2
    post(admin, f"/couple/{couple['id']}", do="evaluated", who="a")
    assert query(app, "SELECT evaluated FROM event_entries")[0]["evaluated"] == "a"
    post(admin, f"/couple/{couple['id']}", do="remove")
    assert query(app, "SELECT COUNT(*) AS n FROM event_entries")[0]["n"] == 0
    assert {"medal.event_created", "medal.couple_entered", "medal.couple_moved", "medal.evaluated_changed", "medal.couple_removed"} <= set(audit(app))


def test_a_refused_action_says_why_and_changes_nothing(app, admin, people):
    enter(admin, people["ann"])
    ids = entry_ids(app)
    before = len(audit(app))
    html = post(admin, "/partner", entry_id=ids["Ann Lee"], target=ids["Ann Lee"]).text
    assert "own partner" in html and 'class="form-error"' in html
    assert "Choose one of the levels" in post(admin, f"/entry/{ids['Ann Lee']}", do="level", level="made-up").text
    assert query(app, "SELECT level FROM entries")[0]["level"] == "bronze" and len(audit(app)) == before


def test_level_open_to_more_and_withdraw(app, admin, people):
    enter(admin, people["ann"])
    ann = entry_ids(app)["Ann Lee"]
    post(admin, f"/entry/{ann}", do="level", level="gold")
    post(admin, f"/entry/{ann}", do="available", available="1")
    assert tuple(query(app, "SELECT level, available FROM entries")[0]) == ("gold", 1)
    assert "Withdrawn" in post(admin, f"/entry/{ann}", do="withdraw").text


def test_the_exports_are_csv_and_html_in_names_cannot_inject_a_formula_or_markup(app, admin, people):
    enter(admin, people["ann"]), enter(admin, people["jon"])
    ids = entry_ids(app)
    post(admin, "/partner", entry_id=ids["Ann Lee"], target=ids["Jon Smith"])
    r = admin.get(URL + "/export.csv?what=entries")
    assert r.status_code == 200 and r.mimetype == "text/csv" and "attachment" in r.headers["Content-Disposition"]
    assert "Ann Lee,Bronze" in r.text and "Jon Smith (Pending)" in r.text
    assert "Partner 1,Partner 2,Status,Events" in admin.get(URL + "/export.csv?what=partnerships").text
    assert "Event,Level,Starts" in admin.get(URL + "/export.csv?what=events").text
    with connection(app) as c:
        c.execute("UPDATE users SET full_name = '=HYPERLINK(1)' WHERE id = ?", (people["jon"],))
    assert "'=HYPERLINK(1)" in admin.get(URL + "/export.csv?what=entries").text
    with connection(app) as c:
        c.execute("UPDATE users SET full_name = '<script>alert(1)</script>' WHERE id = ?", (people["kim"],))
        cmd.create_entry(c, None, q.competition(c)["id"], people["kim"])
    html = admin.get(URL).text
    assert "<script>alert(1)</script>" not in html and "&lt;script&gt;" in html


# ---- /admin/medals/entries: search, filter, sort (htmx) --------------------------------------------------------------

def names_in(html):
    return re.findall(r"<tr[^>]*>\s*<td>([A-Z][a-z]+ [A-Z][a-z]+)", html)


def test_the_entries_page_filters_sorts_and_swaps_just_the_table(app, admin, people):
    for who in ("ann", "jon", "kim"):
        enter(admin, people[who])
    page = admin.get(URL + "/entries")
    assert names_in(page.text) == ["Ann Lee", "Jon Smith", "Kim Park"] and 'id="filters"' in page.text
    assert names_in(admin.get(URL + "/entries?q=smi").text) == ["Jon Smith"]
    assert names_in(admin.get(URL + "/entries?role=follow").text) == ["Ann Lee", "Kim Park"]
    assert names_in(admin.get(URL + "/entries?level=silver").text) == ["Kim Park"]
    assert names_in(admin.get(URL + "/entries?status=Confirmed").text) == []
    assert names_in(admin.get(URL + "/entries?sort=name&dir=desc").text) == ["Kim Park", "Jon Smith", "Ann Lee"]
    assert names_in(admin.get(URL + "/entries?sort=nonsense&q=%25").text) == []  # no wildcard surprises, a bad sort is ignored
    swapped = admin.get(URL + "/entries?q=ann", headers={"HX-Request": "true"}).text
    assert "<html" not in swapped and names_in(swapped) == ["Ann Lee"] and 'id="sort-state"' in swapped


def test_a_form_on_the_entries_page_comes_back_to_it_with_the_filters(app, admin, people):
    enter(admin, people["ann"])
    entry = entry_ids(app)["Ann Lee"]
    back = URL + "/entries?q=ann&level=bronze"
    r = admin.post(URL + f"/entry/{entry}", data={"csrf": csrf(admin), "do": "available", "available": "1", "back": back})
    assert r.status_code == 302 and r.headers["Location"].startswith(back + "&msg=")
    r = admin.post(URL + f"/entry/{entry}", data={"csrf": csrf(admin), "do": "available", "available": "1", "back": "https://evil.example/"})
    assert r.headers["Location"].startswith(URL + "?msg=")  # only the medal pages are allowed
    r = admin.post(URL + f"/entry/{entry}", data={"csrf": csrf(admin), "do": "available", "available": "1", "back": "/admin/medals//evil.example"})
    assert r.headers["Location"].startswith(URL + "?msg=")
    assert f'name="back" value="{URL}/entries/{entry}"' in admin.get(URL + f"/entries/{entry}").text


def test_only_admins_see_the_entries_page(app, client, people):
    assert client.get(URL + "/entries").status_code == 404


def test_the_entry_page_has_everything_for_one_entry_and_the_table_has_no_forms(app, admin, people):
    enter(admin, people["ann"])
    enter(admin, people["jon"])
    ids = entry_ids(app)
    post(admin, "/partner", entry_id=ids["Ann Lee"], target=ids["Jon Smith"])
    table = admin.get(URL + "/entries").text
    assert f'href="{URL}/entries/{ids["Ann Lee"]}"' in table and "<form" not in table.split('id="entries-area"')[1]
    page = admin.get(URL + f"/entries/{ids['Ann Lee']}").text
    assert "Jon Smith" in page and "Add a partner" in page and "Set level" in page and "Withdraw" in page
    assert "Confirm the pair" in page  # Jon has not named Ann back: Pending
    assert admin.get(URL + "/entries/999").status_code == 404


def test_the_edit_button_opens_the_editor_in_the_drawer_and_a_plain_request_gets_the_whole_page(app, admin, people):
    enter(admin, people["ann"])
    entry = entry_ids(app)["Ann Lee"]
    table = admin.get(URL + "/entries").text
    assert f'hx-get="{URL}/entries/{entry}"' in table and 'id="edit-drawer"' in table and ">Edit</a>" in table
    fragment = admin.get(URL + f"/entries/{entry}", headers={"HX-Request": "true"}).text
    assert "<html" not in fragment and 'hx-boost="true"' in fragment and "Close" in fragment and "Withdraw" in fragment
    whole = admin.get(URL + f"/entries/{entry}").text
    assert "<html" in whole and 'hx-boost' not in whole and "All entries" in whole
