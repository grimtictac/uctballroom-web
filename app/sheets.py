"""Google Sheets, for the sign-up form: list a sheet's tabs, read a range and append a row, with a service-account key.

The Sheets REST API is called directly (v4) through google-auth's authorised session, so nothing else is needed. The key file is a
secret: it lives outside the repository (GOOGLE_SHEETS_KEY_FILE), is only ever opened by google-auth, and is never printed. Values are
written RAW, so a name that starts with = or + stays text and is never turned into a formula.

Two commands try the connection: `flask sheets-check` only reads; `flask sheets-test-row --write` appends one clearly labelled row.
"""
import json
from datetime import UTC, datetime
from urllib.parse import quote

import click
import requests
from flask import current_app
from flask.cli import with_appcontext
from google.auth.exceptions import GoogleAuthError

SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]
API = "https://sheets.googleapis.com/v4/spreadsheets"
TIMEOUT = 10  # seconds a request to Google may take


class SheetsError(Exception):
    """Something went wrong talking to Google; the message is safe to show (it never holds the key)."""

    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


def a1_tab(title):
    """A tab's name as it must appear in a range: in single quotes, with any quote inside doubled."""
    return "'" + title.replace("'", "''") + "'"


class Sheets:
    def __init__(self, key_file=None, sheet_id=None, session=None):
        self.key_file, self.sheet_id, self._session = key_file, sheet_id, session

    def configured(self):
        return bool(self.sheet_id and (self._session or self.key_file))

    def service_account_email(self):
        """Who to share the sheet with (the key's client_email, which is not secret). None if the key cannot be read."""
        try:
            with open(self.key_file, encoding="utf-8") as f:
                return json.load(f).get("client_email")
        except (OSError, TypeError, ValueError):
            return None

    @property
    def session(self):
        if self._session is None:
            from google.auth.transport.requests import AuthorizedSession
            from google.oauth2 import service_account
            try:
                credentials = service_account.Credentials.from_service_account_file(self.key_file, scopes=SCOPES)
            except (OSError, TypeError, ValueError) as e:
                raise SheetsError(f"The Google key file could not be read ({type(e).__name__}): {self.key_file}") from None
            self._session = AuthorizedSession(credentials)
        return self._session

    def _call(self, method, url, **kwargs):
        try:
            r = self.session.request(method, url, timeout=TIMEOUT, **kwargs)
        except SheetsError:
            raise
        except (requests.RequestException, GoogleAuthError) as e:  # network and token errors: a short message, free of anything secret
            raise SheetsError(f"Could not reach Google ({type(e).__name__}).") from None
        if r.status_code >= 400:
            try:
                reason = r.json()["error"]["message"]
            except (ValueError, KeyError, TypeError):
                reason = "no details"
            raise SheetsError(f"Google answered {r.status_code}: {reason}", r.status_code)
        return r.json()

    def info(self):
        """(the sheet's title, [tab titles])."""
        data = self._call("GET", f"{API}/{self.sheet_id}", params={"fields": "properties.title,sheets.properties.title"})
        return data["properties"]["title"], [s["properties"]["title"] for s in data.get("sheets", [])]

    def read(self, a1_range):
        """The rows of a range (a list of lists of text); empty cells at the end of a row are left off."""
        data = self._call("GET", f"{API}/{self.sheet_id}/values/{quote(a1_range, safe='')}")
        return data.get("values", [])

    def append(self, tab, row):
        """Add one row after the last used row of a tab, as plain text. Returns the range Google wrote."""
        url = f"{API}/{self.sheet_id}/values/{quote(a1_tab(tab) + '!A1', safe='')}:append"
        data = self._call("POST", url, params={"valueInputOption": "RAW", "insertDataOption": "INSERT_ROWS"},
                          json={"values": [[str(v) for v in row]]})
        return data.get("updates", {}).get("updatedRange", "")


def get_sheets():
    """The app's one Sheets client (made on first use from the config)."""
    if "sheets" not in current_app.extensions:
        current_app.extensions["sheets"] = Sheets(current_app.config.get("GOOGLE_SHEETS_KEY_FILE"), current_app.config.get("GOOGLE_SHEET_ID"))
    return current_app.extensions["sheets"]


def _ready():
    sheets = get_sheets()
    if not sheets.configured():
        raise click.ClickException("Set GOOGLE_SHEETS_KEY_FILE (the path to the key file) and GOOGLE_SHEET_ID in the environment or .env.")
    return sheets


def _explain(sheets, error):
    hint = ""
    if error.status == 403:
        hint = f"\nShare the sheet with {sheets.service_account_email() or 'the service account'} as Editor, and check the Sheets API is enabled."
    elif error.status == 404:
        hint = "\nCheck GOOGLE_SHEET_ID: it is the long text between /d/ and /edit in the sheet's address."
    return click.ClickException(f"{error}{hint}")


@click.command("sheets-check")
@with_appcontext
def sheets_check_cmd():
    """Try the Google connection without changing anything: the sheet's name and tabs, and the first row of the first tab."""
    sheets = _ready()
    try:
        title, tabs = sheets.info()
        first = sheets.read(f"{a1_tab(tabs[0])}!1:1") if tabs else []
        used = len(sheets.read(f"{a1_tab(tabs[0])}!A:A")) if tabs else 0
    except SheetsError as e:
        raise _explain(sheets, e) from None
    click.echo(f"Connected as {sheets.service_account_email() or '(a session)'}")
    click.echo(f"Sheet: {title}")
    click.echo(f"Tabs: {', '.join(tabs) or '(none)'}")
    if tabs:
        click.echo(f"First tab: {tabs[0]}, {used} row{'' if used == 1 else 's'} used in column A")
        click.echo(f"First row: {first[0] if first else '(empty)'}")


@click.command("sheets-test-row")
@with_appcontext
@click.option("--write", is_flag=True, help="Really add the row. Without this the command only says what it would add.")
def sheets_test_row_cmd(write):
    """Add one clearly labelled test row to the first tab (delete it by hand afterwards)."""
    sheets = _ready()
    stamp = datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S UTC")
    row = ["TEST ROW (safe to delete)", "-", stamp]
    try:
        tabs = sheets.info()[1]
        if not tabs:
            raise click.ClickException("The sheet has no tabs.")
        if not write:
            click.echo(f"Would add to '{tabs[0]}': {row}\nRun again with --write to add it.")
            return
        written = sheets.append(tabs[0], row)
    except SheetsError as e:
        raise _explain(sheets, e) from None
    click.echo(f"Added {row} at {written or '(unknown range)'}. Delete it by hand when you have looked.")
