import base64

import httpx
import pytest

from exhibit_dock.backend import gmail_client

CLIENT = ("cid", "secret")


def _mailbox(handler) -> gmail_client.GmailMailbox:
    return gmail_client.GmailMailbox(
        httpx.Client(transport=httpx.MockTransport(handler)), CLIENT, "refresh"
    )


def _token_or(handler):
    def wrapped(request: httpx.Request) -> httpx.Response:
        if request.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})
        assert request.headers["Authorization"] == "Bearer tok"
        return handler(request)

    return wrapped


def test_search_pages_through_results_including_spam_and_trash() -> None:
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/profile"):
            return httpx.Response(
                200, json={"emailAddress": "a@x.example", "historyId": "77"}
            )
        seen.append(dict(request.url.params))
        if "pageToken" not in request.url.params:
            return httpx.Response(
                200,
                json={"messages": [{"id": "1"}, {"id": "2"}], "nextPageToken": "p2"},
            )
        return httpx.Response(200, json={"messages": [{"id": "3"}]})

    result = _mailbox(_token_or(handler)).search("from:b@x.example", 100)
    assert result.ids == ["1", "2", "3"] and result.history_id == "77"
    assert seen[0]["includeSpamTrash"] == "true" and seen[0]["q"] == "from:b@x.example"


def test_fetch_decodes_raw_without_changing_a_byte() -> None:
    raw = b"From: a@x.example\r\nSubject: hi\r\n\r\nbody \xe2\x82\xac\r\n"
    encoded = base64.urlsafe_b64encode(raw).rstrip(b"=").decode()

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["format"] == "raw"
        return httpx.Response(
            200,
            json={
                "id": "9",
                "threadId": "t",
                "internalDate": "1700000000123",
                "raw": encoded,
                "labelIds": ["INBOX"],
            },
        )

    message = _mailbox(_token_or(handler)).fetch("9")
    assert (
        message.raw == raw
        and message.internal_ms == 1700000000123
        and message.thread_id == "t"
    )


def test_rate_limits_are_retried_then_reported(monkeypatch) -> None:
    monkeypatch.setattr(gmail_client.time, "sleep", lambda _s: None)
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(429)

    with pytest.raises(gmail_client.GmailError):
        _mailbox(_token_or(handler)).address()
    assert len(calls) == 6


def test_a_refused_refresh_says_to_reconnect() -> None:
    mailbox = _mailbox(
        lambda request: httpx.Response(400, json={"error": "invalid_grant"})
    )
    with pytest.raises(gmail_client.GmailError, match="Connect the account again"):
        mailbox.address()


def test_exchange_requires_the_read_only_scope() -> None:
    pending = gmail_client.begin_auth("cid", "http://127.0.0.1:8070/api/oauth/callback")
    http = httpx.Client(
        transport=httpx.MockTransport(
            lambda r: httpx.Response(
                200, json={"refresh_token": "r", "scope": "openid"}
            )
        )
    )
    with pytest.raises(gmail_client.GmailError, match="Read-only Gmail access"):
        gmail_client.exchange_code(http, CLIENT, pending, "code")


def test_a_dropped_connection_is_a_gmail_error_not_a_crash(monkeypatch) -> None:
    monkeypatch.setattr(gmail_client.time, "sleep", lambda _s: None)

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=request)

    with pytest.raises(gmail_client.GmailError):
        _mailbox(handler).address()
    with pytest.raises(gmail_client.GmailError):
        _mailbox(_token_or(handler)).address()


def test_a_reply_that_is_not_json_is_a_gmail_error() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"<html>proxy</html>")

    with pytest.raises(gmail_client.GmailError):
        _mailbox(_token_or(handler)).address()


def test_a_message_gone_or_garbled_is_unavailable_for_that_message_only() -> None:
    def gone(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"error": "not found"})

    def garbled(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"id": "1", "internalDate": "x", "raw": "@@"})

    for handler in (gone, garbled):
        with pytest.raises(gmail_client.MessageUnavailable):
            _mailbox(_token_or(handler)).fetch("1")


def test_revoke_reports_whether_google_confirmed() -> None:
    def ok(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200)

    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=request)

    assert gmail_client.revoke(httpx.Client(transport=httpx.MockTransport(ok)), "t")
    assert not gmail_client.revoke(
        httpx.Client(transport=httpx.MockTransport(down)), "t"
    )
