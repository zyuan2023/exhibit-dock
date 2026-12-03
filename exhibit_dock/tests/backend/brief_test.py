import pytest

from exhibit_dock.backend import brief


def test_queries_use_epoch_boundaries_in_the_matter_zone() -> None:
    queries = brief.gmail_queries(
        brief.from_dict(
            {
                "time_zone": "America/New_York",
                "date_from": "2025-03-01",
                "date_to": "2025-03-31",
                "people": "a@x.example",
            }
        )
    )
    # 2025-03-01 00:00 EST = 05:00 UTC; the end is exclusive at 2025-04-01 00:00 EDT = 04:00 UTC.
    assert queries == [
        "{from:a@x.example to:a@x.example cc:a@x.example} after:1740805200 before:1743480000 -in:chats"
    ]


def test_terms_with_spaces_are_quoted_and_issue_terms_are_searched() -> None:
    queries = brief.gmail_queries(
        brief.from_dict(
            {
                "keywords": "term sheet",
                "issues": [{"name": "Vesting", "terms": ["cliff"]}],
            }
        )
    )
    assert queries == ['{"term sheet" cliff} -in:chats']


def test_an_empty_brief_still_produces_one_logged_query() -> None:
    assert brief.gmail_queries(brief.from_dict({})) == ["-in:chats"]


def test_unknown_zone_is_refused() -> None:
    with pytest.raises(Exception):
        brief.from_dict({"time_zone": "Mars/Olympus"})


def test_aliases_accept_lines_and_strip_symbols() -> None:
    parsed = brief.from_dict(
        {"aliases": "A@X.example = Founder A\nbad line\nb@x.example=Customer!"}
    )
    assert parsed.aliases == {"a@x.example": "FounderA", "b@x.example": "Customer"}


def test_every_hint_quote_is_verbatim_text_of_the_message() -> None:
    parsed = brief.from_dict(
        {"keywords": "cliff", "privileged_domains": "law.example", "sensitive_words": "revenue",
         "issues": [{"name": "Deck", "terms": ["deck"]}]}
    )  # fmt: skip
    message = {
        "subject": "Plan",
        "body_text": "Hello.\nThe one-year cliff stands. Revenue was low! The deck is late.",
        "participants": ["dana@law.example"],
    }
    hints = brief.hints(parsed, [message])
    kinds = {(h.kind, h.label) for h in hints}
    assert ("privileged", "Lawyer's address: dana@law.example") in kinds
    assert ("issue", "Deck") in kinds
    text = f"{message['subject']}\n{message['body_text']}"
    for hint in hints:
        assert hint.quote in text or hint.quote in message["participants"]
    cliff = next(h for h in hints if h.label == "Mentions cliff")
    assert cliff.quote == "The one-year cliff stands."
