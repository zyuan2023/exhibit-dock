"""The matter brief: what to search for, and the review hints it produces.

Pure functions. The brief turns into logged Gmail searches, and into hints on
each document (relevant, possibly privileged, may need redaction, issue tags).
Every hint carries the exact sentence it relies on; a hint whose quote is not a
verbatim part of the message is dropped. Hints never decide anything: the
person reviewing does.
"""

import dataclasses
import datetime
import re
import typing
import zoneinfo

DEFAULT_PRIVILEGE_WORDS = ["privileged", "attorney-client", "legal advice", "counsel"]


@dataclasses.dataclass(frozen=True)
class Brief:
    time_zone: str = "America/Los_Angeles"
    date_from: str = ""
    date_to: str = ""
    people: list[str] = dataclasses.field(default_factory=list)
    domains: list[str] = dataclasses.field(default_factory=list)
    keywords: list[str] = dataclasses.field(default_factory=list)
    issues: list[dict] = dataclasses.field(default_factory=list)
    privileged_domains: list[str] = dataclasses.field(default_factory=list)
    privileged_words: list[str] = dataclasses.field(
        default_factory=lambda: list(DEFAULT_PRIVILEGE_WORDS)
    )
    sensitive_words: list[str] = dataclasses.field(default_factory=list)
    extra_query: str = ""
    # address -> the short label used in file names ("FounderA", "Customer").
    aliases: dict[str, str] = dataclasses.field(default_factory=dict)


def _clean_aliases(value: typing.Any) -> dict[str, str]:
    pairs: dict[str, str] = {}
    if isinstance(value, dict):
        items = list(value.items())
    elif isinstance(value, str):
        items = [
            tuple(line.split("=", 1)) for line in value.splitlines() if "=" in line
        ]
    else:
        items = []
    for address, label in items:
        label = re.sub(r"[^A-Za-z0-9]", "", str(label))
        if str(address).strip() and label:
            pairs[str(address).strip().lower()] = label
    return pairs


def _clean_list(value: typing.Any) -> list[str]:
    if isinstance(value, str):
        value = re.split(r"[,\n]", value)
    if not isinstance(value, list):
        return []
    return [str(item).strip() for item in value if str(item).strip()]


def from_dict(raw: dict) -> Brief:
    issues = []
    for item in raw.get("issues", []) or []:
        if isinstance(item, dict) and str(item.get("name", "")).strip():
            issues.append(
                {
                    "name": str(item["name"]).strip(),
                    "terms": _clean_list(item.get("terms", [])),
                }
            )
    zone = str(raw.get("time_zone") or "America/Los_Angeles")
    zoneinfo.ZoneInfo(zone)  # raises on an unknown zone
    return Brief(
        time_zone=zone,
        date_from=str(raw.get("date_from") or ""),
        date_to=str(raw.get("date_to") or ""),
        people=[p.lower() for p in _clean_list(raw.get("people"))],
        domains=[d.lower().lstrip("@") for d in _clean_list(raw.get("domains"))],
        keywords=_clean_list(raw.get("keywords")),
        issues=issues,
        privileged_domains=[
            d.lower().lstrip("@") for d in _clean_list(raw.get("privileged_domains"))
        ],
        privileged_words=_clean_list(
            raw.get("privileged_words", DEFAULT_PRIVILEGE_WORDS)
        ),
        sensitive_words=_clean_list(raw.get("sensitive_words")),
        extra_query=str(raw.get("extra_query") or "").strip(),
        aliases=_clean_aliases(raw.get("aliases")),
    )


def to_dict(brief: Brief) -> dict:
    return dataclasses.asdict(brief)


def _epoch(day: str, zone: str, end: bool) -> int | None:
    if not day:
        return None
    start = datetime.datetime.combine(
        datetime.date.fromisoformat(day),
        datetime.time(),
        tzinfo=zoneinfo.ZoneInfo(zone),
    )
    if end:
        start += datetime.timedelta(days=1)
    return int(start.timestamp())


def _quote_term(term: str) -> str:
    return f'"{term}"' if re.search(r"\s", term) else term


def gmail_queries(brief: Brief) -> list[str]:
    """The searches a collection runs, in Gmail's own syntax.

    Dates are epoch seconds (exact boundaries in the matter's time zone). Each
    query is logged with its result count, so a run can be repeated.
    """
    window = []
    after = _epoch(brief.date_from, brief.time_zone, end=False)
    before = _epoch(brief.date_to, brief.time_zone, end=True)
    if after is not None:
        window.append(f"after:{after}")
    if before is not None:
        window.append(f"before:{before}")
    tail = " ".join([*window, "-in:chats"])

    queries = []
    parties = [*brief.people, *(f"@{d}" for d in brief.domains)]
    if parties:
        ors = " ".join(f"from:{p} to:{p} cc:{p}" for p in parties)
        queries.append(f"{{{ors}}} {tail}")
    terms = [*brief.keywords, *(t for issue in brief.issues for t in issue["terms"])]
    if terms:
        queries.append(f"{{{' '.join(_quote_term(t) for t in terms)}}} {tail}")
    if brief.extra_query:
        queries.append(f"{brief.extra_query} {tail}")
    if not queries:
        queries.append(tail)
    return [" ".join(q.split()) for q in queries]


# -- hints -------------------------------------------------------------------

_SENTENCE = re.compile(r"[^.!?\n]*[.!?]?")


def _sentence_with(text: str, term: str) -> str | None:
    match = re.search(re.escape(term), text, flags=re.IGNORECASE)
    if not match:
        return None
    start = (
        max(text.rfind(".", 0, match.start()), text.rfind("\n", 0, match.start())) + 1
    )
    ends = [
        i
        for i in (text.find(".", match.end()), text.find("\n", match.end()))
        if i != -1
    ]
    end = min(ends) + 1 if ends else len(text)
    quote = text[start:end].strip()
    return quote if quote and quote in text else None


@dataclasses.dataclass(frozen=True)
class Hint:
    kind: str  # relevant | privileged | sensitive | issue
    label: str
    quote: str
    message_index: int


def _domain(address: str) -> str:
    return address.rsplit("@", 1)[-1] if "@" in address else ""


def hints(brief: Brief, messages: list[dict]) -> list[Hint]:
    """``messages``: dicts with ``body_text``, ``subject`` and ``participants``."""
    found: list[Hint] = []
    for index, message in enumerate(messages):
        text = f"{message['subject']}\n{message['body_text']}"
        participants = message["participants"]
        for address in participants:
            if address in brief.people or _domain(address) in brief.domains:
                found.append(Hint("relevant", f"Involves {address}", address, index))
            if _domain(address) in brief.privileged_domains:
                found.append(
                    Hint("privileged", f"Lawyer's address: {address}", address, index)
                )
        for term in brief.keywords:
            quote = _sentence_with(text, term)
            if quote:
                found.append(Hint("relevant", f"Mentions {term}", quote, index))
        for issue in brief.issues:
            for term in issue["terms"]:
                quote = _sentence_with(text, term)
                if quote:
                    found.append(Hint("issue", issue["name"], quote, index))
                    break
        for word in brief.privileged_words:
            quote = _sentence_with(message["body_text"], word)
            if quote:
                found.append(Hint("privileged", f"Says {word}", quote, index))
        for word in brief.sensitive_words:
            quote = _sentence_with(text, word)
            if quote:
                found.append(Hint("sensitive", f"Mentions {word}", quote, index))
    unique: dict[tuple[str, str, int], Hint] = {}
    for hint in found:
        unique.setdefault((hint.kind, hint.label, hint.message_index), hint)
    return list(unique.values())
