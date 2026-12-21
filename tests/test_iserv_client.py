"""Unit tests for IServ client — HTML parsing, session logic, no live calls."""

from __future__ import annotations

import time
from io import BytesIO
from unittest.mock import MagicMock

import pytest
import requests
from iserv_client import (
    DEFAULT_BASE_URL,
    SESSION_MAX_AGE_SECONDS,
    AuthenticationError,
    IServClient,
    IServError,
)
from pypdf import PdfWriter

# ---------------------------------------------------------------------------
# HTML fixtures — matching real IServ HTML structure (2026)
# ---------------------------------------------------------------------------

PARENT_LETTER_LIST_HTML = """
<html><body>
<table><tbody>
<tr class="unread">
  <td class="iserv-admin-list-field"><a href="/iserv/parentletter/parent/show/uuid-42/user-1">Schulausflug 5a</a></td>
  <td class="iserv-admin-list-field"><span class="badge text-bg-default text-normal p-1">Mia Thewes</span></td>
  <td class="iserv-admin-list-field">Frau Mueller</td>
  <td class="iserv-admin-list-field"><div class="parentletter-additional-authors"></div></td>
  <td class="iserv-admin-list-field"><span class="custom-badge">Klasse 02d</span></td>
  <td class="iserv-admin-list-field" data-sort="  1712900000">12.04.2026 10:00</td>
</tr>
<tr>
  <td class="iserv-admin-list-field"><a href="/iserv/parentletter/parent/show/uuid-41/user-1">Elternsprechtag</a></td>
  <td class="iserv-admin-list-field"><span class="badge text-bg-default text-normal p-1">Mia Thewes</span></td>
  <td class="iserv-admin-list-field">Herr Schmidt</td>
  <td class="iserv-admin-list-field"><div class="parentletter-additional-authors"></div></td>
  <td class="iserv-admin-list-field"><span class="custom-badge">Klasse 02d</span></td>
  <td class="iserv-admin-list-field" data-sort="  1712800000">11.04.2026 09:00</td>
</tr>
<tr class="unread">
  <td class="iserv-admin-list-field"><a href="/iserv/parentletter/parent/show/uuid-40/user-1">Sportfest</a></td>
  <td class="iserv-admin-list-field"><span class="badge text-bg-default text-normal p-1">Mia Thewes</span></td>
  <td class="iserv-admin-list-field">Frau Weber</td>
  <td class="iserv-admin-list-field"><div class="parentletter-additional-authors"></div></td>
  <td class="iserv-admin-list-field"><span class="custom-badge">Jahrgang 02</span></td>
  <td class="iserv-admin-list-field" data-sort="  1712700000">10.04.2026 08:00</td>
</tr>
</tbody></table>
</body></html>
"""

PARENT_LETTER_DETAIL_WITH_CONFIRM_HTML = """
<html><body>
<div class="parent-letter-body top-border translatable-content">
  <p>Liebe Eltern,</p>
  <p>am 20.04. findet der Schulausflug statt.</p>
</div>
<a href="/iserv/parentletter/attachment/abc-123">Elternbrief.pdf</a>
<a href="/iserv/file/download/def-456/info.docx">info.docx</a>
<form action="" class="form-horizontal" method="post" name="form" role="form">
<div class="top-border">
<button class="btn-success btn btn-primary" confirmation-type="SEEN" id="form_submit" name="form[submit]" type="submit"><span class="glyphicon glyphicon-check"></span> Gelesen</button>
<a class="btn btn-default" href="/iserv/parentletter/parent/index"><span class="fal fa-xmark"></span>Abbrechen</a>
</div>
<input class="form-control" id="form__token" name="form[_token]" type="hidden" value="test-token-789"/>
</form>
</body></html>
"""

PARENT_LETTER_DETAIL_NO_CONFIRM_HTML = """
<html><body>
<div class="parent-letter-body top-border translatable-content">
  <p>Keine Bestaetigung noetig.</p>
</div>
<form action="" class="form-horizontal" method="post" name="form" role="form">
<h3 class="mt-0 top-border">Antwort</h3>
<input class="form-control" id="form__token" name="form[_token]" type="hidden" value="token-xyz"/>
</form>
</body></html>
"""

NOTIFICATION_HTML = """
<html><body>
<ul>
<li class="list-group-item notification-item" data-id="100" data-unread="">
  <div class="media"><div class="media-body">
    <span class="notification-message">Neuer Elternbrief betreffend: Mia</span>
    <p class="notification-title"><a href="/iserv/notification/goto/100">Ostergruesse</a></p>
  </div></div>
  <time data-date="2026-04-12T08:30:00+02:00">12.04.2026 08:30</time>
</li>
<li class="list-group-item notification-item" data-id="99">
  <div class="media"><div class="media-body">
    <span class="notification-message">Vertretungsplan</span>
    <p class="notification-title"><a href="/iserv/notification/goto/99">Plan aktualisiert</a></p>
  </div></div>
  <time data-date="2026-04-11T14:00:00+02:00">11.04.2026 14:00</time>
</li>
</ul>
</body></html>
"""


# ---------------------------------------------------------------------------
# Parsing tests
# ---------------------------------------------------------------------------

class TestParseParentLetterRow:
    def test_parse_letter_list(self):
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(PARENT_LETTER_LIST_HTML, "lxml")
        rows = soup.select("tbody tr")

        letters = []
        for row in rows:
            letter = IServClient._parse_parent_letter_row(row)
            if letter:
                letters.append(letter)

        assert len(letters) == 3

        assert letters[0]["title"] == "Schulausflug 5a"
        assert letters[0]["href"] == "/iserv/parentletter/parent/show/uuid-42/user-1"
        assert letters[0]["date"] == "12.04.2026 10:00"
        assert letters[0]["date_sort"] == 1712900000
        assert letters[0]["read"] is False
        assert letters[0]["child"] == "Mia Thewes"
        assert letters[0]["sender"] == "Frau Mueller"

        assert letters[1]["title"] == "Elternsprechtag"
        assert letters[1]["read"] is True

        assert letters[2]["title"] == "Sportfest"
        assert letters[2]["read"] is False

    def test_parse_empty_row(self):
        from bs4 import BeautifulSoup
        soup = BeautifulSoup("<tr><td>no class</td></tr>", "lxml")
        row = soup.select_one("tr")
        assert IServClient._parse_parent_letter_row(row) is None


class TestParseParentLetterDetail:
    def test_parse_detail_with_attachments_and_confirmation(self):
        client = IServClient()
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(PARENT_LETTER_DETAIL_WITH_CONFIRM_HTML, "lxml")
        client._get_page = MagicMock(return_value=soup)

        result = client.get_parent_letter_content("/iserv/parentletter/parent/show/42")

        assert "Schulausflug" in result["body_text"]
        assert result["needs_confirmation"] is True
        assert len(result["attachments"]) == 2
        assert result["attachments"][0]["filename"] == "Elternbrief.pdf"
        assert "/parentletter/attachment/" in result["attachments"][0]["href"]
        assert result["attachments"][1]["filename"] == "info.docx"

    def test_parse_detail_no_confirmation(self):
        client = IServClient()
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(PARENT_LETTER_DETAIL_NO_CONFIRM_HTML, "lxml")
        client._get_page = MagicMock(return_value=soup)

        result = client.get_parent_letter_content("/iserv/parentletter/parent/show/99")

        assert result["needs_confirmation"] is False
        assert result["attachments"] == []
        assert "Keine Bestaetigung" in result["body_text"]


class TestParseNotifications:
    def test_parse_notifications(self):
        client = IServClient()
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(NOTIFICATION_HTML, "lxml")
        client._get_page = MagicMock(return_value=soup)

        result = client.get_notifications(limit=10)

        assert len(result["notifications"]) == 2
        n0 = result["notifications"][0]
        assert n0["title"] == "Ostergruesse"
        assert n0["read"] is False
        assert n0["message"] == "Neuer Elternbrief betreffend: Mia"
        assert n0["date_iso"] == "2026-04-12T08:30:00+02:00"

        n1 = result["notifications"][1]
        assert n1["title"] == "Plan aktualisiert"
        assert n1["read"] is True

    def test_empty_notifications_page_is_valid(self):
        client = IServClient()
        from bs4 import BeautifulSoup
        client._get_page = MagicMock(return_value=BeautifulSoup(
            "<html><head><title>Benachrichtigungen</title></head><body><ul></ul></body></html>",
            "lxml",
        ))
        assert client.get_notifications() == {
            "notifications": [], "total": 0, "limit": 20, "returned": 0, "has_more": False,
        }


# ---------------------------------------------------------------------------
# Session / auth tests
# ---------------------------------------------------------------------------

class TestSessionManagement:
    def test_not_authenticated_initially(self):
        client = IServClient()
        assert client.is_authenticated() is False

    def test_authenticated_after_login_timestamp(self):
        client = IServClient()
        client._authenticated_at = time.monotonic()
        assert client.is_authenticated() is True

    def test_session_expires_after_max_age(self):
        client = IServClient()
        client._authenticated_at = time.monotonic() - SESSION_MAX_AGE_SECONDS - 1
        assert client.is_authenticated() is False

    def test_credential_change_clears_session(self):
        client = IServClient()
        client.set_credentials("user1", "pass1")
        client._authenticated_at = time.monotonic()
        client.set_credentials("user2", "pass2")
        assert client._authenticated_at is None

    def test_same_credentials_keep_session(self):
        client = IServClient()
        client.set_credentials("user1", "pass1")
        client._authenticated_at = time.monotonic()
        client.set_credentials("user1", "pass1")
        assert client._authenticated_at is not None

    def test_login_requires_credentials(self):
        client = IServClient()
        with pytest.raises(AuthenticationError, match="Missing"):
            client.login()

    def test_set_base_url_normalizes_and_clears_session(self):
        client = IServClient()
        client._authenticated_at = time.monotonic()
        client.set_base_url("schule.example.de/")

        assert client._base_url == "https://schule.example.de"
        assert client._authenticated_at is None

    def test_set_same_base_url_keeps_session(self):
        client = IServClient()
        client._authenticated_at = time.monotonic()
        client.set_base_url(DEFAULT_BASE_URL)

        assert client._authenticated_at is not None

    def test_set_base_url_rejects_invalid_value(self):
        client = IServClient()
        with pytest.raises(IServError, match="Invalid ISERV_BASE_URL"):
            client.set_base_url("https:///broken")

    def test_set_base_url_requires_https_origin(self):
        client = IServClient()
        with pytest.raises(IServError, match="HTTPS origin"):
            client.set_base_url("http://schule.example.de")

    def test_login_collects_form_fields_and_requires_session_cookie(self):
        client = IServClient()
        client.set_credentials("parent@example", "secret")
        login = requests.Response()
        login.status_code, login.url = 200, "https://mags-greven.de/iserv/auth/login"
        login.headers["Content-Type"] = "text/html"
        login._content = b'<form><input name="_password"><input type="hidden" name="csrf" value="x"></form>'
        login.raw = BytesIO(login.content)
        home = requests.Response()
        home.status_code, home.url = 200, "https://mags-greven.de/iserv/"
        home.headers["Content-Type"] = "text/html"
        home._content = b"<html>logged in</html>"
        home.raw = BytesIO(home.content)
        home.cookies.set("IServSession", "opaque-session")
        responses = iter([login, home])
        def request(*args, **kwargs):
            response = next(responses)
            client.session.cookies.update(response.cookies)
            return response
        client.session.request = request

        client.login()

        assert client.is_authenticated() is True
        assert client.session.cookies.get("IServSession") == "opaque-session"

    @staticmethod
    def _login_pair(home_cookie: str | None):
        login = requests.Response()
        login.status_code, login.url = 200, "https://mags-greven.de/iserv/auth/login"
        login.headers["Content-Type"] = "text/html"
        login._content = b'<form><input name="_password"></form>'
        login.raw = BytesIO(login.content)
        # Real IServ (2026): the password POST 302s to /iserv/auth/home, which is
        # a meta-refresh page carrying only the identity-provider cookie.
        home = requests.Response()
        home.status_code, home.url = 200, "https://mags-greven.de/iserv/auth/home"
        home.headers["Content-Type"] = "text/html"
        home._content = (b'<html><head><meta http-equiv="refresh" content="0;url=https://mags-greven.de/iserv">'
                         b'</head><body></body></html>')
        home.raw = BytesIO(home.content)
        if home_cookie:
            home.cookies.set(home_cookie, "opaque-session")
        return login, home

    def _run_login(self, client, responses):
        responses = iter(responses)
        def request(*args, **kwargs):
            response = next(responses)
            client.session.cookies.update(response.cookies)
            return response
        client.session.request = request
        client.login()

    def test_login_accepts_identity_provider_session_cookie(self):
        client = IServClient()
        client.set_credentials("parent@example", "secret")

        self._run_login(client, self._login_pair("IServAuthSession"))

        assert client.is_authenticated() is True

    def test_login_without_any_session_cookie_fails(self):
        client = IServClient()
        client.set_credentials("parent@example", "secret")

        with pytest.raises(AuthenticationError, match="Login failed"):
            self._run_login(client, self._login_pair(None))
        assert client.is_authenticated() is False

    def test_login_rejects_unknown_cookie_name(self):
        client = IServClient()
        client.set_credentials("parent@example", "secret")

        with pytest.raises(AuthenticationError, match="Login failed"):
            self._run_login(client, self._login_pair("PHPSESSID"))



class TestConfirmParentLetter:
    def test_confirm_via_form(self):
        client = IServClient()
        from bs4 import BeautifulSoup

        soup = BeautifulSoup(PARENT_LETTER_DETAIL_WITH_CONFIRM_HTML, "lxml")
        post_soup = BeautifulSoup("<html><body>OK</body></html>", "lxml")

        verified = BeautifulSoup(PARENT_LETTER_DETAIL_WITH_CONFIRM_HTML, "lxml")
        verified.select_one('button[confirmation-type]').decompose()
        client._get_page = MagicMock(side_effect=[soup, verified])
        client._post_page = MagicMock(return_value=post_soup)

        result = client.confirm_parent_letter("/iserv/parentletter/parent/show/42")

        assert result["confirmed"] is True
        client._post_page.assert_called_once()
        call_args = client._post_page.call_args
        # Form data should include token and submit button
        form_data = call_args[1]["data"] if "data" in call_args[1] else call_args[0][1]
        assert "form[_token]" in form_data
        assert "form[submit]" in form_data

    def test_confirm_raises_when_no_button(self):
        client = IServClient()
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(PARENT_LETTER_DETAIL_NO_CONFIRM_HTML, "lxml")
        client._get_page = MagicMock(return_value=soup)

        with pytest.raises(IServError, match="does not require confirmation"):
            client.confirm_parent_letter("/iserv/parentletter/parent/show/99")


class TestGetParentLettersFiltering:
    def test_unread_only_filter(self):
        client = IServClient()
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(PARENT_LETTER_LIST_HTML, "lxml")
        client._get_page = MagicMock(return_value=soup)

        result = client.get_parent_letters(unread_only=True)

        assert result["total"] == 2
        for letter in result["letters"]:
            assert letter["read"] is False

    def test_pagination(self):
        client = IServClient()
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(PARENT_LETTER_LIST_HTML, "lxml")
        client._get_page = MagicMock(return_value=soup)

        result = client.get_parent_letters(limit=1, offset=0)
        assert result["returned"] == 1
        assert result["total"] == 3
        assert result["letters"][0]["title"] == "Schulausflug 5a"

        result2 = client.get_parent_letters(limit=1, offset=1)
        assert result2["returned"] == 1
        assert result2["letters"][0]["title"] == "Elternsprechtag"

    def test_offset_beyond_total(self):
        client = IServClient()
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(PARENT_LETTER_LIST_HTML, "lxml")
        client._get_page = MagicMock(return_value=soup)

        result = client.get_parent_letters(offset=100)
        assert result["returned"] == 0
        assert result["letters"] == []


class TestParsePdfAttachment:
    @staticmethod
    def _blank_pdf() -> bytes:
        writer = PdfWriter()
        writer.add_blank_page(width=200, height=200)
        output = BytesIO()
        writer.write(output)
        return output.getvalue()

    def test_parse_pdf_attachment(self):
        client = IServClient()
        pdf = self._blank_pdf()
        client.download_attachment = MagicMock(return_value={
            "data": pdf,
            "filename": "brief.pdf",
            "mime_type": "application/pdf",
            "size_bytes": len(pdf),
        })

        result = client.parse_pdf_attachment("/iserv/attachment/brief.pdf")

        assert result["filename"] == "brief.pdf"
        assert result["page_count"] == 1
        assert result["parsed_pages"] == 1
        assert result["pages"] == [{"page": 1, "text": ""}]
        assert result["has_extractable_text"] is False
        assert result["text_truncated"] is False

    def test_rejects_non_pdf_content(self):
        client = IServClient()
        client.download_attachment = MagicMock(return_value={
            "data": b"not a pdf",
            "filename": "fake.pdf",
            "mime_type": "application/pdf",
            "size_bytes": 9,
        })

        with pytest.raises(IServError, match="not a PDF"):
            client.parse_pdf_attachment("/iserv/attachment/fake.pdf")


class TestNewerThanDays:
    def test_rejects_what_is_not_a_small_whole_number(self):
        client = IServClient()
        for bad in (0, 366, "3", True):
            with pytest.raises(IServError):
                client.get_parent_letters(newer_than_days=bad)

    def test_server_accepts_the_argument_and_rejects_a_bad_one(self):
        from server import validate_args
        validate_args("check_parent_letters", {"newer_than_days": 3, "limit": 50})
        with pytest.raises(IServError):
            validate_args("check_parent_letters", {"newer_than_days": 0})
