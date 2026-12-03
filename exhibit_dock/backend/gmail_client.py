"""The ONLY module that talks to Google.

* OAuth for an installed ("Desktop app") client: authorization-code flow with
  PKCE, a loopback redirect, scope ``gmail.readonly``. Read-only, so collecting
  can never change the mailbox.
* The Gmail REST calls the tool needs: profile, messages.list (Gmail search
  syntax, spam and trash included) and messages.get (``format=raw``).

``Mailbox`` is the seam: ``GmailMailbox`` is the real one, ``demo_mailbox``
provides a fictional one so the tool runs with no Google account at all.
"""

import base64
import binascii
import dataclasses
import hashlib
import secrets
import time
import typing
from urllib import parse

import httpx

from exhibit_dock.backend import config

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"  # noqa: S105 (a URL, not a secret)
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
API = "https://gmail.googleapis.com/gmail/v1/users/me"
_RETRY_STATUSES = {429, 500, 502, 503, 504}


class GmailError(Exception):
    """A Google call failed in a way the person must see."""


class MessageUnavailable(GmailError):
    """One message could not be fetched or decoded; the rest of the run goes on."""


def _json(response: httpx.Response) -> dict:
    try:
        body = response.json()
    except ValueError as error:
        raise GmailError("Google sent a reply that could not be read.") from error
    if not isinstance(body, dict):
        raise GmailError("Google sent a reply that could not be read.")
    return body


def _post(http: httpx.Client, data: dict[str, str]) -> httpx.Response:
    try:
        return http.post(TOKEN_URL, data=data)
    except httpx.HTTPError as error:
        raise GmailError(
            "Could not reach Google. Check the connection and try again."
        ) from error


@dataclasses.dataclass(frozen=True)
class RawMessage:
    gmail_id: str
    thread_id: str
    internal_ms: int
    label_ids: list[str]
    raw: bytes


@dataclasses.dataclass(frozen=True)
class ListResult:
    ids: list[str]
    history_id: str


class Mailbox(typing.Protocol):
    def address(self) -> str: ...

    def search(self, query: str, limit: int) -> ListResult: ...

    def fetch(self, gmail_id: str) -> RawMessage: ...


@dataclasses.dataclass(frozen=True)
class PendingAuth:
    state: str
    verifier: str
    redirect_uri: str
    url: str


def begin_auth(client_id: str, redirect_uri: str) -> PendingAuth:
    verifier = secrets.token_urlsafe(64)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        .rstrip(b"=")
        .decode()
    )
    state = secrets.token_urlsafe(24)
    query = parse.urlencode(
        {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": config.GMAIL_SCOPE,
            "access_type": "offline",
            "prompt": "consent",
            "include_granted_scopes": "false",
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
    )
    return PendingAuth(
        state=state,
        verifier=verifier,
        redirect_uri=redirect_uri,
        url=f"{AUTH_URL}?{query}",
    )


def exchange_code(
    http: httpx.Client, client: tuple[str, str], pending: PendingAuth, code: str
) -> str:
    """Trade the authorization code for a refresh token (the only thing stored)."""
    response = _post(
        http,
        {
            "client_id": client[0],
            "client_secret": client[1],
            "code": code,
            "code_verifier": pending.verifier,
            "grant_type": "authorization_code",
            "redirect_uri": pending.redirect_uri,
        },
    )
    if response.status_code != 200:
        raise GmailError("Google did not accept the sign-in. Try connecting again.")
    body = _json(response)
    if config.GMAIL_SCOPE not in str(body.get("scope", "")).split():
        raise GmailError(
            "Read-only Gmail access was not granted. Tick the Gmail box and try again."
        )
    refresh = body.get("refresh_token")
    if not refresh:
        raise GmailError(
            "Google returned no long-lived token. Remove the app's access in your Google account and connect again."
        )
    return str(refresh)


def revoke(http: httpx.Client, refresh_token: str) -> bool:
    """Ask Google to withdraw the grant. True when Google confirmed it.

    Best effort: the stored token is wiped either way, and the person can also
    remove the app's access in their Google account.
    """
    try:
        response = http.post(REVOKE_URL, data={"token": refresh_token})
    except httpx.HTTPError:
        return False
    return response.status_code == 200


class GmailMailbox:
    """One connected account. Access tokens live in memory only."""

    def __init__(
        self, http: httpx.Client, client: tuple[str, str], refresh_token: str
    ) -> None:
        self._http = http
        self._client = client
        self._refresh = refresh_token
        self._access = ""
        self._expires = 0.0

    def _token(self) -> str:
        if self._access and time.monotonic() < self._expires - 60:
            return self._access
        response = _post(
            self._http,
            {
                "client_id": self._client[0],
                "client_secret": self._client[1],
                "refresh_token": self._refresh,
                "grant_type": "refresh_token",
            },
        )
        if response.status_code != 200:
            raise GmailError(
                "The Gmail connection has expired. Connect the account again."
            )
        body = _json(response)
        try:
            self._access = str(body["access_token"])
            self._expires = time.monotonic() + float(body.get("expires_in", 3600))
        except (KeyError, TypeError, ValueError) as error:
            raise GmailError("Google sent a reply that could not be read.") from error
        return self._access

    def _get(self, path: str, params: dict[str, str | int | bool]) -> dict:
        delay = 1.0
        for _attempt in range(6):
            try:
                response = self._http.get(
                    f"{API}{path}",
                    params=params,
                    headers={"Authorization": f"Bearer {self._token()}"},
                )
            except httpx.HTTPError:
                response = None  # a dropped connection is retried like a 503
            if response is not None:
                if response.status_code == 200:
                    return _json(response)
                if response.status_code == 404 and path.startswith("/messages/"):
                    raise MessageUnavailable(
                        "Gmail no longer has this message (deleted after the search)."
                    )
                rate_limited = (
                    response.status_code == 403 and "rateLimitExceeded" in response.text
                )
                if response.status_code not in _RETRY_STATUSES and not rate_limited:
                    raise GmailError(
                        f"Gmail refused the request (status {response.status_code})."
                    )
            time.sleep(delay)
            delay = min(delay * 2, 32.0)
        raise GmailError(
            "Gmail could not be reached or kept asking us to slow down. "
            "Try the collection again later."
        )

    def address(self) -> str:
        address = self._get("/profile", {}).get("emailAddress")
        if not address:
            raise GmailError("Google did not say which mailbox this is.")
        return str(address)

    def search(self, query: str, limit: int) -> ListResult:
        ids: list[str] = []
        page_token = ""
        history_id = str(self._get("/profile", {}).get("historyId", ""))
        while len(ids) < limit:
            params: dict[str, str | int | bool] = {
                "q": query,
                "maxResults": min(500, limit - len(ids)),
                "includeSpamTrash": True,
            }
            if page_token:
                params["pageToken"] = page_token
            body = self._get("/messages", params)
            ids.extend(
                str(item["id"])
                for item in body.get("messages") or []
                if isinstance(item, dict) and item.get("id")
            )
            page_token = str(body.get("nextPageToken", ""))
            if not page_token:
                break
        return ListResult(ids=ids[:limit], history_id=history_id)

    def fetch(self, gmail_id: str) -> RawMessage:
        body = self._get(f"/messages/{gmail_id}", {"format": "raw"})
        try:
            encoded = str(body["raw"])
            return RawMessage(
                gmail_id=str(body["id"]),
                thread_id=str(body.get("threadId", "")),
                internal_ms=int(body["internalDate"]),
                label_ids=[str(label) for label in body.get("labelIds") or []],
                raw=base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)),
            )
        except (KeyError, TypeError, ValueError, binascii.Error) as error:
            raise MessageUnavailable(
                "Gmail returned this message in a form that could not be read."
            ) from error
