"""The coordinator's screen (app/medal/views.py): who can see it, that each action does what it says and is recorded with who did it, and
that a refused action says why and changes nothing."""
import re

import pytest
from members_helpers import query
from programme_helpers import connection, make_user
from test_admin import sign_in

from app.programme import commands as cmd
from app.programme import queries as q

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
    return {r["full_name"]: r["id"] for r in query(app, "SELECT e.id, u.full_name FROM programme_entries e JOIN users u ON u.id = e.user_id")}


def audit(app, prefix="programme."):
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
    assert "Nobody is entered yet" in html and "Ann Lee" in html and "Jon Smith" in html


def test_entering_a_member_shows_them_audited_with_who_did_it(app, admin, people):
    html = enter(admin, people["ann"]).text
    assert "Ann Lee" in html and "Bronze" in html and "Ann Lee" in html
    [row] = query(app, "SELECT u.full_name AS who, a.type FROM actions a JOIN users u ON u.id = a.user_id WHERE a.type = 'programme.entry_created'")
    assert row["who"] != "Ann Lee" and "Entered a member in the programme" in admin.get(URL).text  # the admin did it, and the page says so
    assert "already entered" in enter(admin, people["ann"]).text


def test_a_name_nobody_returns_is_flagged_and_naming_back_makes_the_event_by_itself(app, admin, people):
    enter(admin, people["ann"]), enter(admin, people["jon"])
    ids = entry_ids(app)
    html = post(admin, "/partner", entry_id=ids["Jon Smith"], target=ids["Ann Lee"]).text
    assert "has nobody" in html and "has Ann Lee" in html and "Bronze Medal Test" not in html  # Ann said nobody; Jon said Ann
    enter(admin, people["kim"])
    kim = entry_ids(app)["Kim Park"]
    html = post(admin, "/partner", entry_id=ids["Ann Lee"], target=kim).text
    assert "also has Kim Park" in plain(html)  # Jon's line says who Ann really named
    post(admin, "/partner", entry_id=ids["Ann Lee"], text="Zoë")
    assert "also has Kim Park, Zoë" in plain(admin.get(URL + "/entries").text)  # typed names count too, in the order they were named
    for n in query(app, "SELECT id FROM programme_namings WHERE entry_id = ?", ids["Ann Lee"]):
        post(admin, "/unname", naming_id=n["id"])
    post(admin, "/partner", entry_id=ids["Ann Lee"], target=ids["Jon Smith"])
    assert "they listed Ann Lee" not in admin.get(URL + "/entries").text  # both named each other: no one-way line
    assert [r["name"] for r in query(app, "SELECT name FROM programme_events")] == ["Bronze Medal Test 1"]  # and nobody confirmed anything
    assert "Bronze Medal Test 1" in admin.get(URL + "/entries").text and "Bronze Medal Test 1" in admin.get(URL + "/events").text


def test_a_typed_name_waits_in_the_queue_with_suggestions_and_can_be_linked_or_turned_down(app, admin, people):
    enter(admin, people["ann"]), enter(admin, people["jon"])
    ids = entry_ids(app)
    html = post(admin, "/partner", entry_id=ids["Ann Lee"], text="Jon Smith").text
    assert "waiting to be matched (1)" in html and "That is them" in html and "name+level" in html
    with connection(app) as c:
        naming = q.unresolved_namings(c, 1)[0]["id"]
    html = post(admin, "/link", naming_id=naming, entry_id=ids["Jon Smith"], do="link", evidence="name+level").text
    assert "waiting to be matched (0)" in html and "programme.partner_linked" in audit(app)


def test_the_events_page_edits_an_event_and_requests_wait_for_approval_or_decline(app, admin, people):
    for who in ("ann", "jon", "kim"):
        enter(admin, people[who])
    ids = entry_ids(app)
    post(admin, "/partner", entry_id=ids["Ann Lee"], target=ids["Jon Smith"])
    post(admin, "/partner", entry_id=ids["Jon Smith"], target=ids["Ann Lee"])
    post(admin, "/partner", entry_id=ids["Kim Park"], target=ids["Jon Smith"])
    post(admin, "/partner", entry_id=ids["Jon Smith"], target=ids["Kim Park"])  # bronze and silver: nothing is made for them
    page = admin.get(URL + "/events").text
    assert "Bronze Medal Test 1" in page and "Requests (1)" in page and "Kim Park" in page
    [event] = query(app, "SELECT id FROM programme_events")
    [couple] = query(app, "SELECT id FROM programme_event_entries")
    assert "Both are evaluated" in admin.get(URL + f"/events/{event['id']}", headers={"HX-Request": "true"}).text
    assert "<html" in admin.get(URL + f"/events/{event['id']}").text and admin.get(URL + "/events/999").status_code == 404
    post(admin, f"/couple/{couple['id']}", do="evaluated", who="a")
    assert query(app, "SELECT evaluated FROM programme_event_entries")[0]["evaluated"] == "a"
    assert "09:30" in post(admin, "/event", event_id=event["id"], name="Bronze Medal Test 1", level="bronze", starts_at="09:30").text
    assert "Take them out" not in admin.get(URL + f"/events/{event['id']}").text  # the app's own couple stays while they qualify
    with connection(app) as c:
        pid = next(p["id"] for p in q.partnerships(c, 1) if not p["couples"] and p["mutual"])
    post(admin, "/approve", partnership_id=pid, who="a")
    assert len(query(app, "SELECT id FROM programme_events")) == 2 and "Requests (" not in admin.get(URL + "/events").text
    post(admin, f"/entry/{ids['Ann Lee']}", do="available", available="1")  # Ann is open to requests now
    post(admin, "/partner", entry_id=ids["Kim Park"], target=ids["Ann Lee"])
    html = admin.get(URL + "/events").text
    assert "Requests (1)" in html and "Kim Park asked" in html and "Kim Park asked; Ann Lee is available to partner" in admin.get(URL + "/entries").text
    assert "Decline" in html and "asked someone who is available to partner" in html
    post(admin, "/decline", partnership_id=query(app, "SELECT id FROM programme_partnerships WHERE entry_a = ? AND entry_b = ?", *sorted((ids["Ann Lee"], ids["Kim Park"])))[0]["id"])
    assert "Requests (" not in admin.get(URL + "/events").text and "programme.partner_unnamed" in audit(app)
    [mine] = query(app, "SELECT id FROM programme_event_entries WHERE made_by = 'organiser'")
    post(admin, f"/couple/{mine['id']}", do="remove")
    assert len(query(app, "SELECT id FROM programme_events")) == 1  # the event the person made goes with its only couple
    assert {"programme.event_created", "programme.couple_confirmed", "programme.couple_approved", "programme.evaluated_changed", "programme.event_changed", "programme.couple_removed",
            "programme.event_removed"} <= set(audit(app))


def test_a_refused_action_says_why_and_changes_nothing(app, admin, people):
    enter(admin, people["ann"])
    ids = entry_ids(app)
    before = len(audit(app))
    html = post(admin, "/partner", entry_id=ids["Ann Lee"], target=ids["Ann Lee"]).text
    assert "own partner" in html and 'class="form-error"' in html
    assert "Choose one of the levels" in post(admin, f"/entry/{ids['Ann Lee']}", do="level", level="made-up").text
    assert query(app, "SELECT level FROM programme_entries")[0]["level"] == "bronze" and len(audit(app)) == before


def test_level_open_to_more_and_withdraw(app, admin, people):
    enter(admin, people["ann"])
    ann = entry_ids(app)["Ann Lee"]
    post(admin, f"/entry/{ann}", do="level", level="gold")
    post(admin, f"/entry/{ann}", do="available", available="1")
    assert tuple(query(app, "SELECT level, available FROM programme_entries")[0]) == ("gold", 1)
    post(admin, f"/entry/{ann}", do="withdraw")
    assert query(app, "SELECT withdrawn FROM programme_entries")[0]["withdrawn"] == 1


def test_the_exports_are_csv_and_html_in_names_cannot_inject_a_formula_or_markup(app, admin, people):
    enter(admin, people["ann"]), enter(admin, people["jon"])
    ids = entry_ids(app)
    post(admin, "/partner", entry_id=ids["Ann Lee"], target=ids["Jon Smith"])
    r = admin.get(URL + "/export.csv?what=entries")
    assert r.status_code == 200 and r.mimetype == "text/csv" and "attachment" in r.headers["Content-Disposition"]
    assert "Ann Lee,Bronze" in r.text and "Jon Smith (has nobody)" in r.text
    assert "Event,Level,Time" in admin.get(URL + "/export.csv?what=events").text
    with connection(app) as c:
        c.execute("UPDATE users SET full_name = '=HYPERLINK(1)' WHERE id = ?", (people["jon"],))
    assert "'=HYPERLINK(1)" in admin.get(URL + "/export.csv?what=entries").text
    with connection(app) as c:
        c.execute("UPDATE users SET full_name = '<script>alert(1)</script>' WHERE id = ?", (people["kim"],))
        cmd.create_entry(c, None, q.programme(c)["id"], people["kim"])
    html = admin.get(URL).text
    assert "<script>alert(1)</script>" not in html and "&lt;script&gt;" in html


# ---- /admin/medals/entries: search, filter, sort (htmx) --------------------------------------------------------------

def plain(html):
    """The page's text: tags gone, white space squeezed (a name that is a link still reads in a line)."""
    return " ".join(re.sub(r"<[^>]+>", " ", html).split()).replace(" ,", ",")


def names_in(html):
    return re.findall(r'<tr id="entry-\d+"[^>]*>\s*<td data-col="name"><button.*?</button>\s*([A-Z][a-z]+ [A-Z][a-z]+)', html)


def test_the_entries_page_filters_sorts_and_swaps_just_the_table(app, admin, people):
    for who in ("ann", "jon", "kim"):
        enter(admin, people[who])
    page = admin.get(URL + "/entries")
    assert names_in(page.text) == ["Ann Lee", "Jon Smith", "Kim Park"] and 'id="filters"' in page.text
    assert names_in(admin.get(URL + "/entries?q=smi").text) == ["Jon Smith"]
    assert names_in(admin.get(URL + "/entries?role=follow").text) == ["Ann Lee", "Kim Park"]
    assert names_in(admin.get(URL + "/entries?level=silver").text) == ["Kim Park"]
    assert names_in(admin.get(URL + "/entries?confirmed=1").text) == []
    assert names_in(admin.get(URL + "/entries?looking=1").text) == ["Ann Lee", "Jon Smith", "Kim Park"]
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
    assert "has nobody" in page  # Ann named Jon and Jon has named nobody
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


def test_the_coordinator_opens_and_closes_the_entrants_sign_up(app, admin):
    app.config["SIGNUP_FORM_ENABLED"] = True
    assert "closed" in admin.get("/test/medals/signup").text
    assert "Sign-ups are open." in post(admin, "/signup", open="1").text
    assert "Sign up" in admin.get("/test/medals/signup").text
    post(admin, "/signup", open="0")
    assert "closed" in admin.get("/test/medals/signup").text
    with connection(app) as conn:
        assert [r["detail"] for r in conn.execute("SELECT detail FROM actions WHERE type = 'programme.signup_set' ORDER BY id")] == ['{"open": true}', '{"open": false}']


def test_the_yes_no_columns_filter_looking_against_available_and_withdrawn_are_hidden_until_asked(app, admin, people):
    for who in ("ann", "jon", "kim"):
        enter(admin, people[who])
    ids = entry_ids(app)
    post(admin, "/entry/" + str(ids["Kim Park"]), do="available", available="1")
    post(admin, "/partner", entry_id=ids["Ann Lee"], target=ids["Jon Smith"])
    assert names_in(admin.get(URL + "/entries?available=1").text) == ["Kim Park"]
    assert names_in(admin.get(URL + "/entries?looking=1").text) == ["Jon Smith", "Kim Park"]  # Ann has named someone
    assert names_in(admin.get(URL + "/entries?looking=1&available=1").text) == ["Kim Park"]
    assert names_in(admin.get(URL + "/entries?looking=0").text) == ["Ann Lee"]
    post(admin, "/entry/" + str(ids["Jon Smith"]), do="withdraw")
    assert "Jon Smith" not in names_in(admin.get(URL + "/entries").text)
    assert "Jon Smith" in names_in(admin.get(URL + "/entries?withdrawn=1").text)


def test_a_request_can_be_approved_or_declined_from_the_entries_table(app, admin, people):
    for who in ("ann", "kim"):
        enter(admin, people[who])
    ids = entry_ids(app)
    post(admin, "/entry/" + str(ids["Ann Lee"]), do="available", available="1")
    post(admin, "/partner", entry_id=ids["Kim Park"], target=ids["Ann Lee"])
    html = admin.get(URL + "/entries").text
    assert "Kim Park asked; Ann Lee is available to partner" in html and "Approve Ann Lee as Kim Park's partner" in html and "Decline Ann Lee as Kim Park's partner" in html
    html = post(admin, "/approve", partnership_id=query(app, "SELECT id FROM programme_partnerships")[0]["id"], back="/admin/medals/entries").text
    assert "Approve Ann Lee" not in html and "Medal Test" in html


def test_the_table_shows_icons_and_the_event_in_its_own_column(app, admin, people):
    for who in ("ann", "jon", "kim"):
        enter(admin, people[who])
    ids = entry_ids(app)
    post(admin, "/entry/" + str(ids["Kim Park"]), do="available", available="1")
    post(admin, "/partner", entry_id=ids["Ann Lee"], target=ids["Jon Smith"])
    post(admin, "/partner", entry_id=ids["Jon Smith"], target=ids["Ann Lee"])
    html = admin.get(URL + "/entries").text
    assert 'aria-label="Available to partner"' in html and 'aria-label="Looking for a partner"' in html and 'aria-label="In an event"' in html
    assert html.count("<strong>Bronze Medal Test 1</strong>") == 2  # in the details of both dancers


def test_every_table_cell_carries_its_column_key_in_the_same_order_so_the_browser_can_reorder_them(admin, people, app):
    enter(admin, people["ann"])
    html = admin.get(URL + "/entries").text
    keys = lambda part: re.findall(r'data-col="(\w+)"', part)
    head = html[html.index("<thead>"):html.index("</thead>")]
    body = html[html.index("<tbody>"):html.index("</tbody>")]
    cols = html[html.index("<colgroup>"):html.index("</colgroup>")]
    first, detail = body.split('<tr class="detail-row"')[0], body.split('<tr class="detail-row"')[1]
    assert len(keys(head)) == 10 and keys(head) == keys(first) == keys(detail) == keys(cols)  # the row and the details under it have a cell per column
    assert 'id="columns-list"' in html


def test_partner_names_link_to_their_rows_and_the_reason_names_both_people(app, admin, people):
    for who in ("ann", "kim"):
        enter(admin, people[who])
    ids = entry_ids(app)
    post(admin, "/entry/" + str(ids["Ann Lee"]), do="available", available="1")
    post(admin, "/partner", entry_id=ids["Kim Park"], target=ids["Ann Lee"])
    html = admin.get(URL + "/entries").text
    assert f'id="entry-{ids["Ann Lee"]}"' in html and f'href="#entry-{ids["Ann Lee"]}"' in html and f'href="#entry-{ids["Kim Park"]}"' in html
    assert html.count('title="Kim Park asked; Ann Lee is available to partner"') == 2  # an icon on the line, the whole sentence on hover, on both rows


def test_a_partner_who_also_has_someone_else_says_so_with_a_link_and_a_warning_at_the_end_of_the_line(app, admin, people):
    for who in ("ann", "jon", "kim"):
        enter(admin, people[who])
    ids = entry_ids(app)
    post(admin, "/partner", entry_id=ids["Ann Lee"], target=ids["Jon Smith"])
    post(admin, "/partner", entry_id=ids["Jon Smith"], target=ids["Kim Park"])
    html = admin.get(URL + "/entries").text
    assert f'also has <a class="jump" href="#entry-{ids["Kim Park"]}">Kim Park</a>' in html  # on Ann's row: Jon also has Kim, a link
    assert html.count('class="panel-item"') >= 4  # a line per partner in each person's details panel


def test_the_reason_names_who_is_already_in_which_event_and_with_whom(app, admin, people):
    for who in ("ann", "jon", "kim"):
        enter(admin, people[who])
    ids = entry_ids(app)
    for a, b in (("Ann Lee", "Jon Smith"), ("Jon Smith", "Ann Lee"), ("Jon Smith", "Kim Park"), ("Kim Park", "Jon Smith")):
        post(admin, "/partner", entry_id=ids[a], target=ids[b])
    text = admin.get(URL + "/entries").text  # the full sentence is the line's tooltip; the line itself is short
    assert "Jon Smith is already doing Bronze Medal Test 1 with Ann Lee" in text and "Jon Smith (Bronze) and Kim Park (Silver) are at different levels" in text
    assert 'aria-label="Jon Smith (Bronze) and Kim Park (Silver) are at different levels"' in text and "#i-arrow-up-down" in text and "#i-lock" in text
    assert "⚠" not in plain(text)


def test_a_details_row_starts_closed_unless_something_waits_for_approval_and_the_row_counts_what_needs_a_look(app, admin, people):
    for who in ("ann", "jon", "kim"):
        enter(admin, people[who])
    ids = entry_ids(app)
    post(admin, "/entry/" + str(ids["Ann Lee"]), do="available", available="1")
    post(admin, "/partner", entry_id=ids["Kim Park"], target=ids["Ann Lee"])
    post(admin, "/partner", entry_id=ids["Jon Smith"], text="Somebody Else")
    html = admin.get(URL + "/entries").text
    for eid in ids.values():
        assert f'aria-controls="panel-{eid}"' in html
    assert f'id="panel-{ids["Jon Smith"]}" hidden>' in html  # nothing to approve: closed
    assert f'id="panel-{ids["Ann Lee"]}">' in html and f'id="panel-{ids["Kim Park"]}">' in html  # a request waits: open
    assert '<span class="badge"' in html
    assert "#i-circle-help" in html.split(f'id="entry-{ids["Jon Smith"]}"')[1].split("</tr>")[0] and "#i-user-plus" in html
    assert "⚠" not in plain(html)  # warnings are gone: each partner has a status dot instead


def test_each_partner_has_status_icons_and_one_way_information_is_not_a_decision(app, admin, people):
    for who in ("ann", "jon", "kim"):
        enter(admin, people[who])
    ids = entry_ids(app)
    post(admin, "/partner", entry_id=ids["Ann Lee"], target=ids["Jon Smith"])  # one-way, Jon is not available: nothing to do
    post(admin, "/partner", entry_id=ids["Kim Park"], text="Zed")  # unmatched
    html = admin.get(URL + "/entries").text
    ann_row = html.split(f'id="entry-{ids["Ann Lee"]}"')[1].split("</tr>")[0]
    assert "#i-info" in ann_row and "#i-user-plus" not in ann_row and "#i-split" not in ann_row  # Jon has nobody: just information
    assert "#i-circle-help" in html and "Typed name not matched yet" in html and 'id="queue"' in admin.get(URL).text


def test_the_details_split_the_partners_a_person_listed_from_the_people_who_listed_them(app, admin, people):
    for who in ("ann", "jon", "kim"):
        enter(admin, people[who])
    ids = entry_ids(app)
    post(admin, "/partner", entry_id=ids["Jon Smith"], target=ids["Ann Lee"])  # Jon lists Ann; she lists nobody
    post(admin, "/partner", entry_id=ids["Jon Smith"], target=ids["Kim Park"])
    html = admin.get(URL + "/entries").text
    ann = html.split(f'id="panel-{ids["Ann Lee"]}"')[1].split("</tr>")[0]
    assert "Nobody listed." in ann and "Jon Smith" in ann.split('data-col="listedby"')[1]  # she listed nobody; Jon is under Listed by
    assert "has Ann Lee" in ann and "#i-arrow-left" in ann and "+1" in plain(ann)  # Jon has her and one other
    jon = html.split(f'id="panel-{ids["Jon Smith"]}"')[1].split("</tr>")[0]
    assert "Kim Park" in jon.split('data-col="partner"')[1].split('data-col="listedby"')[0] and "Nobody else." in jon
    ann_row = html.split(f'id="entry-{ids["Ann Lee"]}"')[1].split("</tr>")[0]
    assert 'data-col="listedby"' in ann_row and "Jon Smith" in ann_row.split('data-col="listedby"')[1].split("</td>")[0]  # the Listed by column
    assert names_in(admin.get(URL + "/entries?listedby=1").text) == ["Ann Lee", "Kim Park"] and names_in(admin.get(URL + "/entries?listedby=0").text) == ["Jon Smith"]
    assert names_in(admin.get(URL + "/entries?partner=1").text) == ["Jon Smith"]
    assert names_in(admin.get(URL + "/entries?sort=listedby").text)[:2] == ["Ann Lee", "Kim Park"]  # those listed by someone first


def test_the_key_explains_every_icon_the_lines_use(app, admin, people):
    enter(admin, people["ann"])
    html = admin.get(URL + "/entries").text
    key = html[html.index('class="key-menu"'):html.index('class="columns-menu"')]
    for icon in ("hand", "eye", "circle-check", "user-plus", "arrow-up-down", "lock", "circle-help", "split", "arrow-left", "ban", "check", "x"):
        assert f"#i-{icon}" in key


def test_the_issue_filter_finds_the_entries_with_that_kind_of_issue(app, admin, people):
    for who in ("ann", "jon", "kim"):
        enter(admin, people[who])
    ids = entry_ids(app)
    post(admin, "/entry/" + str(ids["Ann Lee"]), do="available", available="1")
    post(admin, "/partner", entry_id=ids["Kim Park"], target=ids["Ann Lee"])  # a request: asked
    post(admin, "/partner", entry_id=ids["Jon Smith"], text="Somebody Else")  # unmatched
    assert names_in(admin.get(URL + "/entries?issue=asked").text) == ["Ann Lee", "Kim Park"]
    assert names_in(admin.get(URL + "/entries?issue=unmatched").text) == ["Jon Smith"]
    assert names_in(admin.get(URL + "/entries?issue=asked&issue=unmatched").text) == ["Ann Lee", "Jon Smith", "Kim Park"]  # any of them
    assert names_in(admin.get(URL + "/entries?issue=nonsense").text) == ["Ann Lee", "Jon Smith", "Kim Park"]  # an unknown issue is ignored
    assert names_in(admin.get(URL + "/entries?issue=asked&level=silver").text) == ["Kim Park"]  # and it combines with the other filters


def test_the_yes_no_filters_can_match_all_or_any(app, admin, people):
    for who in ("ann", "jon", "kim"):
        enter(admin, people[who])
    ids = entry_ids(app)
    post(admin, "/entry/" + str(ids["Kim Park"]), do="available", available="1")
    post(admin, "/partner", entry_id=ids["Ann Lee"], target=ids["Jon Smith"])  # Ann has named someone: not looking
    assert names_in(admin.get(URL + "/entries?looking=1&available=1").text) == ["Jon Smith", "Kim Park"][1:]  # both: only Kim is looking and available
    assert names_in(admin.get(URL + "/entries?looking=1&available=1&match=any").text) == ["Jon Smith", "Kim Park"]  # looking, or available
    assert names_in(admin.get(URL + "/entries?looking=1&available=1&match=all").text) == names_in(admin.get(URL + "/entries?looking=1&available=1").text)
    assert names_in(admin.get(URL + "/entries?match=any").text) == ["Ann Lee", "Jon Smith", "Kim Park"]  # nothing chosen: nothing to match


def test_the_filters_and_sort_buttons_are_in_the_column_headings(app, admin, people):
    enter(admin, people["ann"])
    html = admin.get(URL + "/entries?level=bronze&sort=level").text
    head = html[html.index("<thead>"):html.index("</thead>")]
    assert 'class="th-filter" data-key="level"' in head and 'name="level" form="filters"' in head and 'name="issue" value="asked" form="filters"' in head
    assert 'aria-label="Sort by Level"' in head and 'aria-sort="ascending"' in head and "#i-arrow-up" in head and "#i-chevrons-up-down" in head
    assert 'th-btn is-active" aria-label="Filter by Level"' in head  # the filter that is on is marked
    bar = html[html.index('id="filters"'):html.index("</form>")]
    assert 'name="level"' not in bar and 'name="issue"' not in bar  # no longer in the bar above the table
