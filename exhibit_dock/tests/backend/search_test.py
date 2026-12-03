"""Search (keywords and smart detectors) and redaction by search, with its guardrails."""

import pytest

from exhibit_dock.backend import brief as brief_module
from exhibit_dock.backend import collect
from exhibit_dock.backend import documents
from exhibit_dock.backend import production
from exhibit_dock.backend import redaction
from exhibit_dock.backend import search
from exhibit_dock.backend import store
from exhibit_dock.backend import synthetic_mailbox
from exhibit_dock.tests.backend import conftest

WRITE = conftest.WRITE


def _kinds(text: str, kinds: list[str]) -> list[tuple[str, str]]:
    return [(k, text[s:e]) for k, s, e in search.detect(text, kinds)]


# -- detectors -----------------------------------------------------------------------


def test_money_and_percent() -> None:
    text = "We paid $1,250,000.00 and EUR 3.5 million, a 12.5% stake (or 7 percent)."
    assert [t for _, t in _kinds(text, ["money"])] == ["$1,250,000.00", "EUR 3.5"]
    assert [t for _, t in _kinds(text, ["percent"])] == ["12.5%", "7 percent"]


def test_card_numbers_need_a_valid_checksum() -> None:
    assert _kinds("card 4111 1111 1111 1111 ok", ["card"]) == [
        ("card", "4111 1111 1111 1111")
    ]
    assert _kinds("card 4111 1111 1111 1112 no", ["card"]) == []


def test_routing_numbers_need_the_checksum_and_a_routing_word() -> None:
    assert _kinds("ABA routing 021000021", ["routing"]) == [("routing", "021000021")]
    assert _kinds("invoice 021000021", ["routing"]) == []  # no routing word
    assert _kinds("routing 021000022", ["routing"]) == []  # bad checksum


def test_iban_mod_97() -> None:
    assert _kinds("IBAN GB82 WEST 1234 5698 7654 32.", ["iban"]) == [
        ("iban", "GB82 WEST 1234 5698 7654 32")
    ]
    assert _kinds("IBAN GB83 WEST 1234 5698 7654 32.", ["iban"]) == []


def test_identity_numbers() -> None:
    assert _kinds("SSN 123-45-6789; bad 000-12-3456", ["ssn"]) == [
        ("ssn", "123-45-6789")
    ]
    assert _kinds("EIN 12-3456789", ["tax_id"]) == [("tax_id", "12-3456789")]
    assert _kinds("ref 12-3456789", ["tax_id"]) == []


def test_accounts_phones_emails_dates() -> None:
    text = (
        "Our account number is 1234-5678-9012-345. Call (415) 555-0134 or "
        "+44 207-946-0958, write to a.b@mail.example on March 3, 2024 or 2024-02-30."
    )
    assert [t for _, t in _kinds(text, ["account"])] == ["1234-5678-9012-345"]
    assert [t for _, t in _kinds(text, ["phone"])] == [
        "(415) 555-0134",
        "+44 207-946-0958",
    ]
    assert [t for _, t in _kinds(text, ["email"])] == ["a.b@mail.example"]
    assert [t for _, t in _kinds(text, ["date"])] == ["March 3, 2024"]  # not Feb 30


def test_keep_last_four_digits() -> None:
    text = "no 1234-5678-9012-345."
    start, end = 3, 21
    assert text[start:end] == "1234-5678-9012-345"
    assert text[start : search.keep_last_four(text, start, end)] == "1234-5678-901"
    assert search.keep_last_four("123", 0, 3) == 0


# -- queries -------------------------------------------------------------------------


def test_query_alternatives_phrases_prefixes_and_exclusions() -> None:
    alts = search.parse_query('term sheet -draft OR "go-to-market deck" OR pric*')
    assert [[t.label for t in a.include] for a in alts] == [
        ["term", "sheet"],
        ['"go-to-market deck"'],
        ["pric*"],
    ]
    assert [t.label for t in alts[0].exclude] == ["draft"]
    assert alts[2].include[0].pattern.search("the Pricing page")
    assert not alts[0].include[0].pattern.search("terms")  # whole words
    with pytest.raises(search.QueryError):
        search.parse_query("-only -exclusions")


# -- through the API -----------------------------------------------------------------


def _decide_all(client, matter_id: str, decision: str = "produce") -> list[dict]:
    docs = client.get(f"/api/matters/{matter_id}/documents").json()
    for doc in docs:
        client.put(
            f"/api/matters/{matter_id}/documents/{doc['id']}/decision",
            json={"decision": decision},
            headers=WRITE,
        )
    return docs


def test_keyword_search_finds_the_documents_with_verbatim_hits(client) -> None:
    matter_id = conftest.collected_matter(client)
    found = client.post(
        f"/api/matters/{matter_id}/search",
        json={"query": '"term sheet"'},
        headers=WRITE,
    ).json()
    assert found["searched"] == 5
    assert found["documents"]
    for doc in found["documents"]:
        assert doc["hits"]
        for hit in doc["hits"]:
            assert hit["text"].lower().split() == ["term", "sheet"]
            assert hit["kind"] == "keyword"
    none = client.post(
        f"/api/matters/{matter_id}/search",
        json={"query": '"term sheet" -term'},
        headers=WRITE,
    ).json()
    assert none["documents"] == []
    bad = client.post(f"/api/matters/{matter_id}/search", json={}, headers=WRITE)
    assert bad.status_code == 400


def test_redaction_by_keyword_covers_exactly_the_words(client) -> None:
    matter_id = conftest.collected_matter(client)
    _decide_all(client, matter_id)
    reason = "Confidential commercial information"
    proposed = client.post(
        f"/api/matters/{matter_id}/redactions/propose",
        json={"query": '"term sheet"', "reason": reason},
        headers=WRITE,
    ).json()
    assert proposed["boxes"] > 0
    # Nothing is saved by proposing.
    assert store.redactions(matter_id) == {}
    applied = client.post(
        f"/api/matters/{matter_id}/redactions/apply",
        json={
            "query": '"term sheet"',
            "reason": reason,
            "documents": [
                {"id": d["id"], "boxes": d["boxes"]} for d in proposed["documents"]
            ],
        },
        headers=WRITE,
    ).json()
    assert applied == {
        "documents": len(proposed["documents"]),
        "boxes": proposed["boxes"],
    }
    # Each box covers the words and nothing else, in the page that will be produced.
    doc = proposed["documents"][0]
    box = doc["boxes"][0]
    parts = _parts(client, matter_id, doc["id"])
    under = redaction.text_under(
        parts[box["part"]].pdf,
        [
            redaction.Box(
                box["page"], box["x0"], box["y0"], box["x1"], box["y1"], reason
            )
        ],
    )
    assert " ".join(under).lower().split() == ["term", "sheet"]
    # Applying again adds nothing.
    again = client.post(
        f"/api/matters/{matter_id}/redactions/apply",
        json={
            "query": '"term sheet"',
            "reason": reason,
            "documents": [
                {"id": d["id"], "boxes": d["boxes"]} for d in proposed["documents"]
            ],
        },
        headers=WRITE,
    ).json()
    assert again["boxes"] == 0
    # The audit trail (which ships with a production) never holds the words.
    log = client.get(f"/api/matters/{matter_id}/activity").json()
    entry = next(a for a in log if a["action"] == "redactions_applied_from_search")
    assert "term" not in str(entry["detail"]).lower()
    assert entry["detail"]["keyword_alternatives"] == 1


def _parts(client, matter_id: str, doc_id: str) -> list[production.Part]:
    """The document's parts, rendered as the production renders them."""
    matter = store.get_matter(matter_id, "local")
    brief = brief_module.from_dict(matter["brief"])

    def read(rel: str) -> bytes:
        return collect.read_native(matter_id, rel)

    docs = documents.build(
        store.list_messages(matter_id), store.decisions(matter_id), brief, read
    )
    document = next(d for d in docs if d.id == doc_id)
    return production.family_parts(document, brief.time_zone, read)


def test_guardrails_on_bulk_redaction(client) -> None:
    matter_id = conftest.collected_matter(client)
    docs = _decide_all(client, matter_id, "not_relevant")
    url = f"/api/matters/{matter_id}/redactions/propose"
    refused = client.post(
        url, json={"query": "term", "reason": "Non-responsive"}, headers=WRITE
    )
    assert refused.status_code == 400 and "Non-responsive" in refused.json()["detail"]
    unknown = client.post(
        url, json={"query": "term", "reason": "Because"}, headers=WRITE
    )
    assert unknown.status_code == 400
    # Documents not marked for production get no proposals, and cannot take boxes.
    none = client.post(
        url, json={"query": "term", "reason": "Work product"}, headers=WRITE
    ).json()
    assert none == {"reason": "Work product", "boxes": 0, "documents": []}
    blocked = client.post(
        f"/api/matters/{matter_id}/redactions/apply",
        json={
            "query": "term",
            "reason": "Work product",
            "documents": [
                {
                    "id": docs[0]["id"],
                    "boxes": [
                        {"part": 0, "page": 0, "x0": 10, "y0": 10, "x1": 40, "y1": 30}
                    ],
                }  # fmt: skip
            ],
        },
        headers=WRITE,
    )
    assert blocked.status_code == 409


def test_account_numbers_keep_their_last_four_digits(client) -> None:
    matter = client.post(
        "/api/matters",
        json={"name": "Synthetic", "brief": synthetic_mailbox.brief(11)},
        headers=WRITE,
    ).json()
    for custodian in synthetic_mailbox.CUSTODIANS:
        account = client.post(
            f"/api/matters/{matter['id']}/accounts/synthetic",
            json={"custodian": custodian, "seed": 11, "size": "small"},
            headers=WRITE,
        ).json()
        client.post(
            f"/api/matters/{matter['id']}/accounts/{account['id']}/collect",
            headers=WRITE,
        )
    found = client.post(
        f"/api/matters/{matter['id']}/search",
        json={"detectors": ["account"]},
        headers=WRITE,
    ).json()["documents"]
    assert found
    _decide_all(client, matter["id"], "redact")
    proposed = client.post(
        f"/api/matters/{matter['id']}/redactions/propose",
        json={
            "detectors": ["account"],
            "reason": "Personal information",
            "keep_last_digits": True,
        },
        headers=WRITE,
    ).json()
    assert proposed["boxes"] > 0
    for doc in proposed["documents"]:
        for box in doc["boxes"]:
            # 15-digit account numbers: 11 digits covered, the last four left visible.
            digits = [c for c in box["text"] if c.isdigit()]
            assert box["kind"] == "account" and len(digits) == 11
    # What burning in would remove is those 11 digits: the last four stay on the page.
    doc = proposed["documents"][0]
    parts = _parts(client, matter["id"], doc["id"])
    for box in doc["boxes"]:
        under = redaction.text_under(
            parts[box["part"]].pdf,
            [
                redaction.Box(
                    box["page"], box["x0"], box["y0"], box["x1"], box["y1"], "x"
                )
            ],
        )
        assert sum(c.isdigit() for c in "".join(under)) == 11


def test_words_and_addresses_on_rendered_pages_are_found_whole(client) -> None:
    # Narrow letters (i, l, 1) must not split words: the text is pdfium's own reading.
    matter_id = conftest.collected_matter(client)
    found = client.post(
        f"/api/matters/{matter_id}/search",
        json={"query": '"vesting schedule"', "detectors": ["email"]},
        headers=WRITE,
    ).json()["documents"]
    hits = [h for d in found for h in d["hits"]]
    assert any(h["kind"] == "keyword" for h in hits)
    assert "avery@northwind-labs.example" in {h["text"] for h in hits}
