"""Shared fixtures: a fresh data directory per test, and the demo mailbox in place of Google."""

import pytest
from fastapi import testclient

from exhibit_dock.backend import api
from exhibit_dock.backend import config
from exhibit_dock.backend import door_auth
from exhibit_dock.backend import main
from exhibit_dock.backend import sealing

WRITE = {"X-Exhibit-Dock": "1"}
# The address a local run is served on (``testserver`` is not a loopback host).
LOCAL = "http://127.0.0.1:8070"

BRIEF = {
    "time_zone": "America/Los_Angeles",
    "domains": "harbor-capital.example, whitfield-law.example, acme-retail.example",
    "keywords": "vesting, NDA",
    "issues": [{"name": "Deck dispute", "terms": ["deck"]}],
    "privileged_domains": "whitfield-law.example",
    "sensitive_words": "revenue",
    "aliases": "avery@northwind-labs.example = FounderA\ncasey@harbor-capital.example = Investor",
}


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("EXHIBIT_DOCK_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("EXHIBIT_DOCK_KEYRING", raising=False)
    monkeypatch.delenv("EXHIBIT_DOCK_GOOGLE_CLIENT_ID", raising=False)
    monkeypatch.delenv("EXHIBIT_DOCK_GOOGLE_CLIENT_SECRET", raising=False)
    monkeypatch.setenv("EXHIBIT_DOCK_FRONTEND_DIST", str(tmp_path / "no_dist"))
    for name in (
        "PERM_WEAVER_DOOR_URL",
        "PERM_WEAVER_DOOR_CLIENT_ID",
        "EXHIBIT_DOCK_PUBLIC_URL",
        "EXHIBIT_DOCK_SESSION_SECRET",
        "EXHIBIT_DOCK_MEMBERS",
        "EXHIBIT_DOCK_ALLOWED_HOSTS",
        "SECRET_BACKEND_URI",
    ):
        monkeypatch.delenv(name, raising=False)
    config.load_vault_secrets()
    sealing.forget_keys()
    door_auth.reset_client()


@pytest.fixture
def client() -> testclient.TestClient:
    return testclient.TestClient(main.build_app(api.Deps()), base_url=LOCAL)


def collected_matter(client: testclient.TestClient) -> str:
    """A matter with both demo mailboxes collected."""
    matter = client.post(
        "/api/matters", json={"name": "Sample matter", "brief": BRIEF}, headers=WRITE
    ).json()
    for mailbox in ("avery", "blake"):
        account = client.post(
            f"/api/matters/{matter['id']}/accounts/demo",
            json={"mailbox": mailbox},
            headers=WRITE,
        ).json()
        response = client.post(
            f"/api/matters/{matter['id']}/accounts/{account['id']}/collect",
            headers=WRITE,
        )
        assert response.status_code == 200, response.text
    return matter["id"]
