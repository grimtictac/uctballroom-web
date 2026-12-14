"""The medal sign-up form (app/signup.py): validation, the bot checks, what is written to the sheet, and what happens when Google fails.
Google is faked: the fake sheet keeps the rows it is sent."""
import logging
import re

import pytest
from test_sheets import FakeResponse, FakeSession

from app import signup
from app.sheets import Sheets

URL = "/test/medals/signup/old"


class FakeSheet(FakeSession):
    """A fake Google sheet that really keeps the rows appended to it, so a test can ask what is in the sheet."""

    def __init__(self, rows=(), tabs=("Sheet1",), fail_append=None):
        super().__init__(tabs=tabs)
        self.rows, self.fail_append = [list(r) for r in rows], fail_append

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        if self.fail:
            raise self.fail
        if method == "POST":
            if self.fail_append:
                return self.fail_append
            self.rows.append(kwargs["json"]["values"][0])
            return FakeResponse(200, {"updates": {"updatedRange": "x"}})
        if "/values/" in url:
            return FakeResponse(200, {"values": self.rows[:1]} if self.rows else {})
        return FakeResponse(200, {"properties": {"title": "Medal Signups Test 2026"}, "sheets": [{"properties": {"title": t}} for t in self.tabs]})

    def count(self, method, needle=""):
        return sum(1 for m, u, _ in self.calls if m == method and needle in u)

    def tab_lookups(self):
        """How many times the sheet's tab list was asked for (not its values)."""
        return sum(1 for m, u, _ in self.calls if m == "GET" and u.endswith("/spreadsheets/SHEET"))


@pytest.fixture
def sheet(app):
    app.config["SIGNUP_FORM_ENABLED"] = True
    s = FakeSheet()
    app.extensions["sheets"] = Sheets(None, "SHEET", session=s)
    return s


def token(client):
    return re.search(r'name="form_token" value="([^"]+)"', client.get(URL).text).group(1)


def post(client, name="Ann Smith", level="Bronze", **extra):
    return client.post(URL, data={"name": name, "level": level, "form_token": token(client), **extra})


# ---- the switch and the page -----------------------------------------------------------------------------------------------------------

def test_while_the_switch_is_off_the_address_is_not_found_and_nothing_is_written(app, client):
    app.config["SIGNUP_FORM_ENABLED"] = False
    s = FakeSheet()
    app.extensions["sheets"] = Sheets(None, "SHEET", session=s)
    assert client.get(URL).status_code == 404
    assert client.post(URL, data={"name": "Ann", "level": "Bronze"}).status_code == 404
    assert client.get(URL + "?thanks=1").status_code == 404 and s.calls == []


def test_the_form_shows_the_heading_the_levels_a_hidden_field_and_sets_no_cookie(sheet, client):
    r = client.get(URL)
    assert r.status_code == 200 and "<h1>Medal Test Signup Test</h1>" in r.text and "Set-Cookie" not in r.headers
    assert 'name="website"' in r.text and 'class="hp"' in r.text and 'name="form_token"' in r.text
    assert all(f">{level}</option>" in r.text for level in ("Beginner", "Intermediate", "Advanced", "Pre-bronze", "Bronze", "Silver", "Gold", "Novice"))
    assert sheet.calls == []  # looking at the form never talks to Google


# ---- a good sign-up --------------------------------------------------------------------------------------------------------------------

def test_a_sign_up_adds_a_row_to_an_empty_sheet_after_writing_the_header(sheet, client):
    r = post(client)
    assert r.status_code == 302 and r.headers["Location"].endswith(URL + "?thanks=1") and "Set-Cookie" not in r.headers
    assert sheet.rows == [["Name", "Level"], ["Ann Smith", "Bronze"]]
    assert "Thanks, you're signed up." in client.get(URL + "?thanks=1").text


def test_a_sheet_that_already_has_a_header_is_left_alone(app, client):
    app.config["SIGNUP_FORM_ENABLED"] = True
    s = FakeSheet(rows=[["Name", "Level"], ["Bob", "Gold"]])
    app.extensions["sheets"] = Sheets(None, "SHEET", session=s)
    post(client)
    assert s.rows == [["Name", "Level"], ["Bob", "Gold"], ["Ann Smith", "Bronze"]]


def test_the_tab_and_header_are_looked_up_once_not_for_every_sign_up(sheet, client):
    for i in range(3):
        assert post(client, name=f"Person {i}").status_code == 302
    assert sheet.tab_lookups() == 1 and sheet.count("GET", "/values/") == 1  # tabs once, header check once
    assert sheet.count("POST") == 4  # the header, then three rows
    assert [r[0] for r in sheet.rows] == ["Name", "Person 0", "Person 1", "Person 2"]


def test_a_name_is_tidied_and_a_formula_is_only_ever_text(sheet, client):
    post(client, name="  Ann    Smith  ")
    post(client, name='=HYPERLINK("http://evil.example","x")')
    assert sheet.rows[1] == ["Ann Smith", "Bronze"] and sheet.rows[2][0] == '=HYPERLINK("http://evil.example","x")'
    appends = [c for c in sheet.calls if c[0] == "POST"]
    assert all(c[2]["params"]["valueInputOption"] == "RAW" for c in appends)  # RAW: the sheet never evaluates it


def test_unusual_but_real_names_are_accepted(sheet, client):
    for name in ("Nokuthula Dlamini-Zulu", "Zoë O'Brien", "李小龍", "A"):
        assert post(client, name=name).status_code == 302
    assert [r[0] for r in sheet.rows[1:]] == ["Nokuthula Dlamini-Zulu", "Zoë O'Brien", "李小龍", "A"]


# ---- what is turned away ---------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("name, level, field", [
    ("", "Bronze", "name"), ("   ", "Bronze", "name"), ("x" * 101, "Bronze", "name"), ("Ann\x00Smith", "Bronze", "name"),
    ("Ann\nSmith\x07", "Bronze", "name"), ("Ann", "", "level"), ("Ann", "bronze", "level"), ("Ann", "Platinum", "level"),
])
def test_a_bad_name_or_level_is_refused_with_a_message_and_nothing_is_written(sheet, client, name, level, field):
    r = post(client, name=name, level=level)
    assert r.status_code == 400 and f'id="{field}-error"' in r.text
    assert sheet.rows == [] and sheet.count("POST") == 0


def test_a_refused_form_keeps_what_was_typed(sheet, client):
    r = post(client, name="Ann Smith", level="Platinum")
    assert 'value="Ann Smith"' in r.text and "Please choose your level." in r.text


def test_a_hundred_character_name_is_fine(sheet, client):
    assert post(client, name="x" * 100).status_code == 302


def test_a_filled_honeypot_a_missing_or_forged_token_is_turned_away(sheet, client):
    assert post(client, website="http://spam.example").status_code == 400
    assert client.post(URL, data={"name": "Ann", "level": "Bronze"}).status_code == 400  # no token
    assert client.post(URL, data={"name": "Ann", "level": "Bronze", "form_token": "forged"}).status_code == 400
    assert sheet.rows == []


def test_a_form_posted_faster_than_a_person_can_type_is_turned_away_but_a_slow_one_is_fine(app, sheet, client):
    app.config["JOIN_MIN_SECONDS"] = 60
    r = post(client)
    assert r.status_code == 400 and "That was quick!" in r.text and sheet.rows == []
    app.config["JOIN_MIN_SECONDS"] = 0
    assert post(client).status_code == 302


def test_a_form_older_than_the_limit_asks_to_be_sent_again(app, sheet, client):
    t = token(client)
    app.config["JOIN_FORM_MAX_AGE"] = -1
    r = client.post(URL, data={"name": "Ann", "level": "Bronze", "form_token": t})
    assert r.status_code == 400 and "expired" in r.text and sheet.rows == []


def test_one_address_can_only_sign_up_so_many_times_an_hour(sheet, client):
    codes = [post(client, name=f"P{i}").status_code for i in range(signup.ip_signups.limit + 2)]
    assert codes[:signup.ip_signups.limit] == [302] * signup.ip_signups.limit and codes[signup.ip_signups.limit:] == [429, 429]
    assert len(sheet.rows) == signup.ip_signups.limit + 1  # the header and each allowed sign-up


# ---- when Google fails -------------------------------------------------------------------------------------------------------------------

def test_a_failed_write_is_not_thanked_keeps_the_form_and_does_not_log_the_persons_name(app, caplog, client):
    app.config["SIGNUP_FORM_ENABLED"] = True
    s = FakeSheet(fail_append=FakeResponse(500, {"error": {"message": "backend error"}}))
    app.extensions["sheets"] = Sheets(None, "SHEET", session=s)
    with caplog.at_level(logging.INFO):
        r = post(client, name="Secret Person", level="Gold")
    assert r.status_code == 503 and "Sorry, we couldn&#39;t save that" in r.text and "Thanks" not in r.text
    assert 'value="Secret Person"' in r.text  # they do not have to type it again
    assert "Google answered 500: backend error" in caplog.text and "Secret Person" not in caplog.text


def test_after_a_failure_the_next_try_looks_the_tab_up_again_so_a_renamed_tab_recovers(app, client):
    app.config["SIGNUP_FORM_ENABLED"] = True
    s = FakeSheet(rows=[["Name", "Level"]], fail_append=FakeResponse(400, {"error": {"message": "Unable to parse range"}}))
    app.extensions["sheets"] = Sheets(None, "SHEET", session=s)
    assert post(client).status_code == 503
    s.fail_append, s.tabs = None, ["Renamed"]
    assert post(client).status_code == 302
    assert s.tab_lookups() == 2 and s.rows[-1] == ["Ann Smith", "Bronze"]  # the tab was looked up again


def test_google_being_unreachable_is_also_a_try_again_message(app, client):
    import requests
    app.config["SIGNUP_FORM_ENABLED"] = True
    s = FakeSheet()
    s.fail = requests.ConnectionError("down")
    app.extensions["sheets"] = Sheets(None, "SHEET", session=s)
    r = post(client)
    assert r.status_code == 503 and "try again in a minute" in r.text


def test_a_sheet_with_no_tabs_is_a_try_again_message_not_a_crash(app, client):
    app.config["SIGNUP_FORM_ENABLED"] = True
    app.extensions["sheets"] = Sheets(None, "SHEET", session=FakeSheet(tabs=()))
    assert post(client).status_code == 503
