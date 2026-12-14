"""The entrants' own sign-up (app/entry.py): the open/close switch, the account made from the email, the partner and available tick, the emailed
private link, and that nothing reveals whether an email was already known."""
import pytest
from programme_helpers import make_user

from app import db

URL = "/test/medals/signup"


@pytest.fixture
def app(app):
    app.config.update(SIGNUP_FORM_ENABLED=True, JOIN_MIN_SECONDS=0)
    app.extensions["sent"] = sent = []
    app.extensions["mailer"] = lambda to, subject, text: sent.append((to, subject, text))
    return app


def open_signups(app, on=True):
    conn = db.connect(app.config["DATABASE"])
    conn.execute("INSERT INTO settings (key, value) VALUES ('medal_signup_open', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value", ("1" if on else "0",))
    conn.commit()
    conn.close()


def fields(client, **kw):
    token = client.get(URL).get_data(as_text=True).split('name="form_token" value="')[1].split('"')[0]
    return {"form_token": token, "name": "Ann Dancer", "email": "ann@example.com", "phone": "082 123 4567", "level": "bronze", "role": "lead", **kw}


def rows(app, sql, *args):
    conn = db.connect(app.config["DATABASE"])
    try:
        return conn.execute(sql, args).fetchall()
    finally:
        conn.close()


def test_the_form_is_off_until_the_flag_and_closed_until_the_coordinator_opens_it(app, client):
    app.config["SIGNUP_FORM_ENABLED"] = False
    assert client.get(URL).status_code == 404
    app.config["SIGNUP_FORM_ENABLED"] = True
    assert "closed" in client.get(URL).get_data(as_text=True)
    open_signups(app)
    assert "Sign up" in client.get(URL).get_data(as_text=True)


def test_a_sign_up_makes_an_account_an_entry_and_emails_the_link(app, client):
    open_signups(app)
    r = client.post(URL, data=fields(client, available="1"))
    assert r.status_code == 302 and "sent=1" in r.headers["Location"]
    user = rows(app, "SELECT * FROM users WHERE email = 'ann@example.com'")[0]
    assert (user["full_name"], user["phone"], user["role"]) == ("Ann Dancer", "082 123 4567", "lead")
    entry = rows(app, "SELECT * FROM programme_entries WHERE user_id = ?", user["id"])[0]
    assert (entry["level"], entry["available"]) == ("bronze", 1)
    (to, _, text), = app.extensions["sent"]
    assert to == "ann@example.com" and "/test/medals/signup/entry/" in text
    link = text.split("http://localhost")[1].split()[0]
    page = client.get(link).get_data(as_text=True)
    assert "Ann Dancer" in page and "Bronze" in page


def test_a_partner_can_be_picked_or_typed(app, client):
    open_signups(app)
    client.post(URL, data=fields(client, name="Bob", email="bob@example.com"))
    bob = rows(app, "SELECT id FROM programme_entries")[0]["id"]
    client.post(URL, data=fields(client, partner_entry=str(bob)))
    client.post(URL, data=fields(client, name="Cy", email="cy@example.com", partner_text="Dee Someone"))
    namings = rows(app, "SELECT e.user_id, n.target_entry_id, n.text FROM programme_namings n JOIN programme_entries e ON e.id = n.entry_id ORDER BY n.id")
    assert [(n["target_entry_id"], n["text"]) for n in namings] == [(bob, ""), (None, "Dee Someone")]


def test_a_typed_name_is_only_a_suggestion_so_no_event_is_made(app, client):
    open_signups(app)
    client.post(URL, data=fields(client, name="Bob", email="bob@example.com", partner_text="Ann Dancer"))
    client.post(URL, data=fields(client, partner_text="Bob"))
    assert not rows(app, "SELECT * FROM programme_event_entries")  # the coordinator links typed names (/admin/medals)


def test_a_known_email_gets_the_same_answer_and_its_account_is_not_changed(app, client):
    open_signups(app)
    make_user(app, "Real Ann", email="ann@example.com", level="gold")
    r = client.post(URL, data=fields(client))
    assert r.status_code == 302 and "sent=1" in r.headers["Location"]
    assert rows(app, "SELECT full_name FROM users WHERE email = 'ann@example.com'")[0]["full_name"] == "Real Ann"
    assert len(rows(app, "SELECT * FROM programme_entries")) == 1 and len(app.extensions["sent"]) == 1
    client.post(URL, data=fields(client))  # again: still one entry
    assert len(rows(app, "SELECT * FROM programme_entries")) == 1


def test_bad_details_are_refused_and_nothing_is_made(app, client):
    open_signups(app)
    for bad in ({"email": "nope"}, {"phone": "12"}, {"level": ""}, {"role": "x"}, {"name": ""}):
        assert client.post(URL, data=fields(client, **bad)).status_code == 400
    assert not rows(app, "SELECT * FROM users WHERE email = 'ann@example.com'")


def test_the_bot_checks_apply(app, client):
    open_signups(app)
    assert client.post(URL, data=fields(client, website="x")).status_code == 400
    assert client.post(URL, data={**fields(client), "form_token": "junk"}).status_code == 400


def test_a_bad_link_is_not_found(app, client):
    assert client.get(URL + "/entry/junk").status_code == 404



def my_page(app, client, email="ann@example.com"):
    """The entrant's private link, as emailed."""
    text = [m for m in app.extensions["sent"] if m[0] == email][-1][2]
    return text.split("http://localhost")[1].split()[0]


def test_an_entrant_changes_and_takes_back_their_partner_and_withdraws_on_their_own_page(app, client):
    open_signups(app)
    client.post(URL, data=fields(client, name="Bob", email="bob@example.com"))
    client.post(URL, data=fields(client))
    link = my_page(app, client)
    bob = rows(app, "SELECT id FROM programme_entries ORDER BY id")[0]["id"]
    ann = rows(app, "SELECT id FROM programme_entries ORDER BY id")[1]["id"]

    client.post(link, data={"do": "partner", "partner_entry": str(bob)})
    assert [r["target_entry_id"] for r in rows(app, "SELECT * FROM programme_namings WHERE entry_id = ?", ann)] == [bob]
    assert "Bob" in client.get(link).get_data(as_text=True)
    client.post(link, data={"do": "partner", "partner_text": "Dee"})  # replaces: still one
    assert [r["text"] for r in rows(app, "SELECT * FROM programme_namings WHERE entry_id = ?", ann)] == ["Dee"]
    client.post(link, data={"do": "remove"})
    assert not rows(app, "SELECT * FROM programme_namings WHERE entry_id = ?", ann)
    client.post(link, data={"do": "available", "available": "1"})
    assert rows(app, "SELECT available FROM programme_entries WHERE id = ?", ann)[0]["available"] == 1
    client.post(link, data={"do": "withdraw"})
    assert rows(app, "SELECT withdrawn FROM programme_entries WHERE id = ?", ann)[0]["withdrawn"] == 1
    assert "not entered" in client.get(link).get_data(as_text=True)


def test_naming_each_other_on_their_own_pages_makes_the_event(app, client):
    open_signups(app)
    client.post(URL, data=fields(client, name="Bob", email="bob@example.com"))
    client.post(URL, data=fields(client))
    bob, ann = [r["id"] for r in rows(app, "SELECT id FROM programme_entries ORDER BY id")]
    client.post(my_page(app, client), data={"do": "partner", "partner_entry": str(bob)})
    client.post(my_page(app, client, "bob@example.com"), data={"do": "partner", "partner_entry": str(ann)})
    assert len(rows(app, "SELECT * FROM programme_event_entries")) == 1
    assert "Bronze Medal Test" in client.get(my_page(app, client)).get_data(as_text=True)


def test_a_withdrawn_entrant_can_come_back_through_the_form(app, client):
    open_signups(app)
    client.post(URL, data=fields(client))
    client.post(my_page(app, client), data={"do": "withdraw"})
    client.post(URL, data=fields(client))
    assert len(rows(app, "SELECT * FROM programme_entries WHERE withdrawn = 0")) == 1
