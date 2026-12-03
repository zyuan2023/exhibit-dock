"""Bring-your-own AI: settings, per-matter consent, verbatim checking, and what is audited.

No real provider is called: a fake records what it was sent and answers as told.
"""

import json
import os
import socket

import pytest
from fastapi import testclient

from exhibit_dock.backend import ai_assist
from exhibit_dock.backend import api
from exhibit_dock.backend import config
from exhibit_dock.backend import door_auth
from exhibit_dock.backend import main
from exhibit_dock.backend import search
from exhibit_dock.tests.backend import conftest

WRITE = conftest.WRITE
KEY = "sk-test-0123456789abcdef"


class FakeProvider:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str]] = []
        self.answer: dict = {}

    def complete_json(self, system: str, user: str, schema: dict) -> dict:
        self.sent.append((system, user))
        return self.answer


@pytest.fixture
def fake() -> FakeProvider:
    return FakeProvider()


@pytest.fixture
def ai_client(fake) -> testclient.TestClient:
    deps = api.Deps(ai_provider=lambda settings: fake)
    return testclient.TestClient(main.build_app(deps), base_url=conftest.LOCAL)


def _setup(client, level: int) -> str:
    saved = client.put(
        "/api/ai/settings",
        json={"provider": "anthropic", "model": "claude-opus-5-5", "api_key": KEY},
        headers=WRITE,
    )
    assert saved.status_code == 200, saved.text
    matter_id = conftest.collected_matter(client)
    if level:
        consent = client.put(
            f"/api/matters/{matter_id}/ai/consent",
            json={"level": level, "acknowledged": True},
            headers=WRITE,
        )
        assert consent.status_code == 200, consent.text
    return matter_id


def test_settings_keep_the_key_on_this_computer_only(ai_client) -> None:
    view = ai_client.get("/api/ai/settings").json()
    assert view["configured"] is False and view["available"] is True
    assert set(view["warnings"]) == {"1", "2"}
    bad = ai_client.put(
        "/api/ai/settings", json={"provider": "anthropic", "model": "m"}, headers=WRITE
    )
    assert bad.status_code == 400 and "API key" in bad.json()["detail"]
    saved = ai_client.put(
        "/api/ai/settings",
        json={"provider": "anthropic", "model": "claude-opus-5-5", "api_key": KEY},
        headers=WRITE,
    ).json()
    assert saved["key_hint"] == "…cdef" and KEY not in json.dumps(saved)
    path = config.data_dir() / "ai_settings.json"
    assert oct(path.stat().st_mode & 0o777) == "0o600"
    # An empty key field keeps the saved key.
    ai_client.put(
        "/api/ai/settings",
        json={"provider": "anthropic", "model": "claude-sonnet-5-5"},
        headers=WRITE,
    )
    assert ai_assist.load_settings() == ai_assist.Settings(
        "anthropic", "claude-sonnet-5-5", KEY, ""
    )
    local = ai_client.put(
        "/api/ai/settings",
        json={
            "provider": "openai_compatible",
            "model": "llama3.1",
            "base_url": "http://127.0.0.1:11434/v1",
        },
        headers=WRITE,
    ).json()
    assert local["local"] is True
    assert (
        ai_client.delete("/api/ai/settings", headers=WRITE).json()["configured"]
        is False
    )
    assert not os.path.exists(path)


def test_nothing_is_sent_without_consent_at_the_right_level(ai_client, fake) -> None:
    matter_id = _setup(ai_client, 0)
    plan = ai_client.post(
        f"/api/matters/{matter_id}/ai/plan-search",
        json={"question": "Where did they promise a pilot?"},
        headers=WRITE,
    )
    assert plan.status_code == 409
    unacknowledged = ai_client.put(
        f"/api/matters/{matter_id}/ai/consent", json={"level": 2}, headers=WRITE
    )
    assert unacknowledged.status_code == 400
    ai_client.put(
        f"/api/matters/{matter_id}/ai/consent",
        json={"level": 1, "acknowledged": True},
        headers=WRITE,
    )
    doc = ai_client.get(f"/api/matters/{matter_id}/documents").json()[0]
    review = ai_client.post(
        f"/api/matters/{matter_id}/ai/review",
        json={"question": "Is this about the pilot?", "documents": [doc["id"]]},
        headers=WRITE,
    )
    assert review.status_code == 409 and "read documents" in review.json()["detail"]
    assert fake.sent == []


def test_a_question_becomes_a_checked_search_without_any_mail(ai_client, fake) -> None:
    matter_id = _setup(ai_client, 1)
    fake.answer = {
        "query": '"term sheet" OR pilot',
        "detectors": ["money", "made_up"],
        "explanation": "Looks for the term sheet and amounts.",
    }
    plan = ai_client.post(
        f"/api/matters/{matter_id}/ai/plan-search",
        json={"question": "What did they say about money and the term sheet?"},
        headers=WRITE,
    ).json()
    assert plan == {
        "query": '"term sheet" OR pilot',
        "detectors": ["money"],
        "explanation": "Looks for the term sheet and amounts.",
        "dropped": ["detector: made_up"],
    }
    system, user = fake.sent[0]
    assert user == "What did they say about money and the term sheet?"
    assert "harbor-capital" not in system + user  # no mail, no brief
    fake.answer = {"query": "-only", "detectors": [], "explanation": ""}
    broken = ai_client.post(
        f"/api/matters/{matter_id}/ai/plan-search",
        json={"question": "anything"},
        headers=WRITE,
    ).json()
    assert broken["query"] == "" and broken["dropped"] == ["query: -only"]


def test_review_keeps_only_verbatim_quotes_and_audits_no_content(
    ai_client, fake
) -> None:
    matter_id = _setup(ai_client, 2)
    docs = ai_client.get(f"/api/matters/{matter_id}/documents").json()
    target = next(d for d in docs if "Term_Sheet" not in d["file_name"])
    sender = target["sender"].split("<")[-1].rstrip(">")
    fake.answer = {
        "documents": [
            {
                "id": target["id"],
                "assessment": "relevant",
                "reason": "It discusses the vesting schedule.",
                "quotes": ["Vesting", "They admitted everything in writing."],
                "redaction_phrases": [
                    "avery@northwind-labs.example",
                    "SSN 999-99-9999",
                ],
            },
            {
                "id": "not-a-document",
                "assessment": "relevant",
                "reason": "",
                "quotes": [],
                "redaction_phrases": [],
            },  # fmt: skip
        ]
    }
    result = ai_client.post(
        f"/api/matters/{matter_id}/ai/review",
        json={
            "question": "Which documents discuss vesting?",
            "documents": [target["id"]],
        },
        headers=WRITE,
    ).json()["documents"]
    assert len(result) == 1
    assert result[0]["assessment"] == "relevant"
    assert result[0]["quotes"] == ["Vesting"]
    assert result[0]["redaction_phrases"] == [sender]
    assert result[0]["unverified"] == 2
    # Only the chosen document's text was sent.
    sent = json.loads(fake.sent[0][1])
    assert [d["id"] for d in sent["documents"]] == [target["id"]]
    assert "--- Email, page 1 ---" in sent["documents"][0]["text"]
    # The audit names the request, never the question or the text.
    log = ai_client.get(f"/api/matters/{matter_id}/activity").json()
    entry = next(a for a in log if a["action"] == "ai_request")
    assert entry["detail"]["documents"] == 1 and entry["detail"]["characters_sent"] > 0
    assert "vesting" not in json.dumps(entry["detail"]).lower()


def test_privileged_documents_are_never_sent(ai_client, fake) -> None:
    matter_id = _setup(ai_client, 2)
    doc = ai_client.get(f"/api/matters/{matter_id}/documents").json()[0]
    ai_client.put(
        f"/api/matters/{matter_id}/documents/{doc['id']}/decision",
        json={"decision": "privileged"},
        headers=WRITE,
    )
    refused = ai_client.post(
        f"/api/matters/{matter_id}/ai/review",
        json={"question": "Anything?", "documents": [doc["id"]]},
        headers=WRITE,
    )
    assert refused.status_code == 409 and fake.sent == []


def test_ai_is_off_in_shared_mode(fake, monkeypatch) -> None:
    monkeypatch.setattr(config, "shared_mode", lambda: True)
    app = main.build_app(api.Deps(ai_provider=lambda settings: fake))
    app.dependency_overrides[door_auth.current_user] = lambda: "ann@example.test"
    browser = testclient.TestClient(app, base_url=conftest.LOCAL)
    assert browser.get("/api/ai/settings").json()["available"] is False
    refused = browser.put(
        "/api/ai/settings",
        json={"provider": "anthropic", "model": "claude-opus-5-5", "api_key": KEY},
        headers=WRITE,
    )
    assert refused.status_code == 403


def test_document_text_is_cut_and_says_so() -> None:
    long = search.PartText(
        0, "a.eml", "email", ("x" * (ai_assist.MAX_DOCUMENT_CHARS + 10),)
    )
    text = ai_assist.document_text("d", "a.pdf", (long,))
    assert text.truncated and len(text.text) == ai_assist.MAX_DOCUMENT_CHARS


# -- where the model runs -----------------------------------------------------------


@pytest.mark.parametrize(
    ("provider", "model", "base_url", "expected"),
    [
        ("anthropic", "claude-opus-5-5", "", ai_assist.INTERNET),
        ("openai", "a-model", "", ai_assist.INTERNET),
        ("openai_compatible", "llama3.1", "http://127.0.0.1:11434/v1", ai_assist.THIS_COMPUTER),
        ("openai_compatible", "llama3.1", "http://localhost:8000/v1", ai_assist.THIS_COMPUTER),
        ("openai_compatible", "llama3.1", "http://[::1]:8000/v1", ai_assist.THIS_COMPUTER),
        ("openai_compatible", "llama3.1", "http://192.168.1.20:8000/v1", ai_assist.LOCAL_NETWORK),
        ("openai_compatible", "llama3.1", "http://10.0.0.5:8000/v1", ai_assist.LOCAL_NETWORK),
        ("openai_compatible", "llama3.1", "http://gpu-box.local:8000/v1", ai_assist.LOCAL_NETWORK),
        ("openai_compatible", "llama3.1", "https://llm.example.com/v1", ai_assist.INTERNET),
        # A hosted ("cloud") model is served elsewhere even through a local server.
        ("openai_compatible", "gpt-oss:120b-cloud", "http://127.0.0.1:11434/v1", ai_assist.INTERNET),
    ],
)  # fmt: skip
def test_where_the_model_runs(provider, model, base_url, expected) -> None:
    assert (
        ai_assist.place(ai_assist.Settings(provider, model, "", base_url)) == expected
    )


def _listen(host: str) -> socket.socket:
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.bind((host, 0))
    server.listen()
    return server


def test_probe_sees_a_server_that_also_listens_on_the_network() -> None:
    loopback_only = _listen("127.0.0.1")
    port = loopback_only.getsockname()[1]
    found = ai_assist.probe(
        ai_assist.Settings(
            "openai_compatible", "llama3.1", "", f"http://127.0.0.1:{port}/v1"
        )
    )
    assert found["reachable"] and not found["network_exposed"]
    loopback_only.close()
    if ai_assist._lan_address() is None:
        pytest.skip("this machine has no network address")
    everywhere = _listen("0.0.0.0")  # noqa: S104 - what the probe must notice
    port = everywhere.getsockname()[1]
    exposed = ai_assist.probe(
        ai_assist.Settings(
            "openai_compatible", "llama3.1", "", f"http://127.0.0.1:{port}/v1"
        )
    )
    everywhere.close()
    assert exposed["network_exposed"] and "127.0.0.1 only" in exposed["notes"][0]
    down = ai_assist.probe(
        ai_assist.Settings(
            "openai_compatible", "x:cloud", "", f"http://127.0.0.1:{port}/v1"
        )
    )
    assert not down["reachable"] and any("hosted" in n for n in down["notes"])


def test_the_warning_follows_where_the_model_runs(ai_client) -> None:
    ai_client.put(
        "/api/ai/settings",
        json={"provider": "openai_compatible", "model": "llama3.1", "base_url": "http://127.0.0.1:11434/v1"},
        headers=WRITE,
    )  # fmt: skip
    view = ai_client.get("/api/ai/settings").json()
    assert view["place"] == ai_assist.THIS_COMPUTER and view["local"] is True
    local = view["warnings"]["2"][ai_assist.THIS_COMPUTER]
    assert "does not by itself disclose" in local and "forward" in local
    assert "waive" in view["warnings"]["2"][ai_assist.INTERNET]


def test_moving_the_ai_farther_away_needs_consent_again(ai_client, fake) -> None:
    ai_client.put(
        "/api/ai/settings",
        json={"provider": "openai_compatible", "model": "llama3.1", "base_url": "http://127.0.0.1:11434/v1"},
        headers=WRITE,
    )  # fmt: skip
    matter_id = conftest.collected_matter(ai_client)
    given = ai_client.put(
        f"/api/matters/{matter_id}/ai/consent",
        json={"level": 2, "acknowledged": True},
        headers=WRITE,
    ).json()
    assert given["place"] == ai_assist.THIS_COMPUTER
    fake.answer = {"query": "pilot", "detectors": [], "explanation": ""}
    ask = {"question": "Where is the pilot discussed?"}
    url = f"/api/matters/{matter_id}/ai/plan-search"
    assert ai_client.post(url, json=ask, headers=WRITE).status_code == 200
    # Now an outside provider: the consent given for this computer does not cover it.
    ai_client.put(
        "/api/ai/settings",
        json={"provider": "anthropic", "model": "claude-opus-5-5", "api_key": KEY},
        headers=WRITE,
    )
    refused = ai_client.post(url, json=ask, headers=WRITE)
    assert refused.status_code == 409 and "farther" in refused.json()["detail"]
    ai_client.put(
        f"/api/matters/{matter_id}/ai/consent",
        json={"level": 2, "acknowledged": True},
        headers=WRITE,
    )
    assert ai_client.post(url, json=ask, headers=WRITE).status_code == 200
    # A consent given for an outside provider covers a nearer one.
    ai_client.put(
        "/api/ai/settings",
        json={"provider": "openai_compatible", "model": "llama3.1", "base_url": "http://127.0.0.1:11434/v1"},
        headers=WRITE,
    )  # fmt: skip
    assert ai_client.post(url, json=ask, headers=WRITE).status_code == 200
    log = ai_client.get(f"/api/matters/{matter_id}/activity").json()
    places = [a["detail"].get("place") for a in log if a["action"] == "ai_request"]
    assert set(places) == {ai_assist.THIS_COMPUTER, ai_assist.INTERNET}
