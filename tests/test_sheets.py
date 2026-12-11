"""The Google Sheets helper (app/sheets.py) and its two commands, against a fake Google: no key, network or real sheet is used."""
import json

import pytest
import requests

from app.sheets import Sheets, SheetsError, a1_tab

SHEET = "SHEET123"
FAKE_PRIVATE_KEY = "-----BEGIN PRIVATE KEY-----\nNOT-A-REAL-KEY-FOR-TESTS\n-----END PRIVATE KEY-----\n"


class FakeResponse:
    def __init__(self, status=200, body=None):
        self.status_code, self._body = status, body if body is not None else {}

    def json(self):
        if isinstance(self._body, Exception):
            raise self._body
        return self._body


class FakeSession:
    """Stands in for google-auth's authorised session: answers by URL and keeps every request it was sent."""

    def __init__(self, tabs=("Sign-ups", "Other"), first_row=("Name", "Level", "Submitted at"), column_a=("Name", "Ann"), fail=None):
        self.calls, self.tabs, self.first_row, self.column_a, self.fail = [], list(tabs), list(first_row), list(column_a), fail

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        if self.fail:
            if isinstance(self.fail, Exception):
                raise self.fail
            return self.fail
        if method == "POST":
            return FakeResponse(200, {"updates": {"updatedRange": "'Sign-ups'!A3:C3"}})
        if "/values/" in url:
            return FakeResponse(200, {"values": [self.first_row] if url.endswith("%211%3A1") else [[v] for v in self.column_a]})
        return FakeResponse(200, {"properties": {"title": "Medal Signups Test 2026"}, "sheets": [{"properties": {"title": t}} for t in self.tabs]})


@pytest.fixture
def key_file(tmp_path):
    path = tmp_path / "key.json"
    path.write_text(json.dumps({"type": "service_account", "client_email": "bot@proj.iam.gserviceaccount.com", "private_key": FAKE_PRIVATE_KEY}))
    return str(path)


def use(app, session, key_file=None):
    app.extensions["sheets"] = Sheets(key_file, SHEET, session=session)
    return session


def run(app, *args):
    return app.test_cli_runner().invoke(args=list(args))


# ---- the client --------------------------------------------------------------------------------------------------------------------

def test_a_tab_name_is_quoted_for_a_range_even_with_a_quote_in_it():
    assert a1_tab("Sign-ups") == "'Sign-ups'" and a1_tab("Ann's tab") == "'Ann''s tab'"


def test_info_gives_the_sheets_title_and_tabs_and_asks_for_nothing_else():
    s = FakeSession()
    assert Sheets(None, SHEET, session=s).info() == ("Medal Signups Test 2026", ["Sign-ups", "Other"])
    method, url, kwargs = s.calls[0]
    assert method == "GET" and url.endswith(f"/spreadsheets/{SHEET}") and kwargs["params"]["fields"] == "properties.title,sheets.properties.title"
    assert kwargs["timeout"] == 10


def test_read_encodes_the_range_into_the_address():
    s = FakeSession()
    assert Sheets(None, SHEET, session=s).read("'Sign-ups'!1:1") == [["Name", "Level", "Submitted at"]]
    assert s.calls[0][1].endswith("/values/%27Sign-ups%27%211%3A1")


def test_append_writes_plain_text_after_the_last_row_and_names_the_tab_safely():
    s = FakeSession()
    written = Sheets(None, SHEET, session=s).append("Ann's tab", ["=HYPERLINK(\"x\")", 5])
    method, url, kwargs = s.calls[0]
    assert method == "POST" and written == "'Sign-ups'!A3:C3"
    assert url.endswith("/values/%27Ann%27%27s%20tab%27%21A1:append")
    assert kwargs["params"] == {"valueInputOption": "RAW", "insertDataOption": "INSERT_ROWS"}  # RAW: a leading = stays text
    assert kwargs["json"] == {"values": [['=HYPERLINK("x")', "5"]]}  # everything is sent as text


@pytest.mark.parametrize("status, reason", [(403, "The caller does not have permission"), (404, "Requested entity was not found.")])
def test_google_errors_become_one_short_error_with_the_reason(status, reason):
    s = FakeSession(fail=FakeResponse(status, {"error": {"message": reason}}))
    with pytest.raises(SheetsError) as e:
        Sheets(None, SHEET, session=s).info()
    assert e.value.status == status and reason in str(e.value) and str(status) in str(e.value)


def test_an_error_page_with_no_json_is_still_reported_cleanly():
    s = FakeSession(fail=FakeResponse(502, ValueError("not json")))
    with pytest.raises(SheetsError, match="502: no details"):
        Sheets(None, SHEET, session=s).read("A1")


def test_a_network_failure_is_reported_without_leaking_anything_from_it():
    s = FakeSession(fail=requests.ConnectionError("https://secret.example/?token=ABC123"))
    with pytest.raises(SheetsError) as e:
        Sheets(None, SHEET, session=s).info()
    assert str(e.value) == "Could not reach Google (ConnectionError)." and "ABC123" not in str(e.value)


def test_the_service_account_email_comes_from_the_key_without_exposing_the_rest(key_file):
    assert Sheets(key_file, SHEET, session=FakeSession()).service_account_email() == "bot@proj.iam.gserviceaccount.com"
    assert Sheets("/nonexistent/key.json", SHEET).service_account_email() is None


def test_a_missing_or_broken_key_file_is_a_plain_error(tmp_path):
    with pytest.raises(SheetsError, match="key file could not be read"):
        Sheets(str(tmp_path / "nope.json"), SHEET).info()
    broken = tmp_path / "broken.json"
    broken.write_text("{not json")
    with pytest.raises(SheetsError) as e:
        Sheets(str(broken), SHEET).info()
    assert "could not be read" in str(e.value) and "{not json" not in str(e.value)


def test_it_is_configured_only_with_a_sheet_and_a_key_or_session():
    assert not Sheets(None, None).configured() and not Sheets("/k.json", None).configured() and not Sheets(None, SHEET).configured()
    assert Sheets("/k.json", SHEET).configured() and Sheets(None, SHEET, session=FakeSession()).configured()


# ---- the commands --------------------------------------------------------------------------------------------------------------------

def test_the_check_command_reads_only_and_prints_no_secret(app, key_file):
    s = use(app, FakeSession(), key_file)
    r = run(app, "sheets-check")
    assert r.exit_code == 0, r.output
    for line in ("Connected as bot@proj.iam.gserviceaccount.com", "Sheet: Medal Signups Test 2026", "Tabs: Sign-ups, Other",
                 "First tab: Sign-ups, 2 rows used in column A", "First row: ['Name', 'Level', 'Submitted at']"):
        assert line in r.output
    assert all(c[0] == "GET" for c in s.calls)  # nothing was written
    assert "PRIVATE KEY" not in r.output and "NOT-A-REAL-KEY" not in r.output


def test_the_check_command_says_so_when_it_is_not_set_up(app):
    app.config["GOOGLE_SHEETS_KEY_FILE"] = app.config["GOOGLE_SHEET_ID"] = None
    app.extensions.pop("sheets", None)
    r = run(app, "sheets-check")
    assert r.exit_code != 0 and "GOOGLE_SHEETS_KEY_FILE" in r.output and "GOOGLE_SHEET_ID" in r.output


def test_a_permission_error_tells_you_who_to_share_with(app, key_file):
    use(app, FakeSession(fail=FakeResponse(403, {"error": {"message": "denied"}})), key_file)
    r = run(app, "sheets-check")
    assert r.exit_code != 0 and "Share the sheet with bot@proj.iam.gserviceaccount.com as Editor" in r.output


def test_a_wrong_sheet_id_says_where_to_find_it(app, key_file):
    use(app, FakeSession(fail=FakeResponse(404, {"error": {"message": "Requested entity was not found."}})), key_file)
    r = run(app, "sheets-check")
    assert r.exit_code != 0 and "between /d/ and /edit" in r.output


def test_the_test_row_command_only_says_what_it_would_do_without_write(app, key_file):
    s = use(app, FakeSession(), key_file)
    r = run(app, "sheets-test-row")
    assert r.exit_code == 0 and "Would add to 'Sign-ups'" in r.output and "--write" in r.output and "TEST ROW (safe to delete)" in r.output
    assert [c[0] for c in s.calls] == ["GET"]  # it looked at the tabs, and wrote nothing


def test_the_test_row_command_adds_one_labelled_row_with_write(app, key_file):
    s = use(app, FakeSession(), key_file)
    r = run(app, "sheets-test-row", "--write")
    assert r.exit_code == 0 and "A3:C3" in r.output and "Delete it by hand" in r.output
    posts = [c for c in s.calls if c[0] == "POST"]
    assert len(posts) == 1 and posts[0][2]["json"]["values"][0][0] == "TEST ROW (safe to delete)"
    assert posts[0][2]["json"]["values"][0][2].endswith("UTC")
