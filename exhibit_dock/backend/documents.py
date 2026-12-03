"""Collected messages -> review documents. Pure apart from reading natives.

* **Dedupe**: copies of one message held by several custodians become one
  message (``doc_key``), with every custodian recorded.
* **Threads**: messages linked by In-Reply-To / References (or one mailbox's
  Gmail thread id) form one document, so a thread is one PDF with every message
  printed in full, never a pile of partial replies.
* **Names**: ``YYYY-MM-DD_HHMM_Sender_ShortDescription.pdf``, a thread spanning days
  ``YYYY-MM-DD_HHMM_to_DD_...`` (``_to_MM-DD`` across months), in the matter's zone.
"""

import dataclasses
import datetime
import hashlib
import pathlib
import re
import zoneinfo
from email import utils as email_utils

from exhibit_dock.backend import brief as brief_module
from exhibit_dock.backend import mime_parse

DECISIONS = ("unreviewed", "produce", "privileged", "redact", "not_relevant", "unsure")
DATE_DRIFT_MS = 10 * 60 * 1000
_STOP = {"re", "fw", "fwd", "the", "a", "an", "of", "for", "and", "to", "on", "in"}


@dataclasses.dataclass
class Message:
    doc_key: str
    internal_ms: int
    parsed: mime_parse.ParsedMessage
    native_path: str
    sha256: str
    custodians: list[str]
    gmail_ids: list[str]
    thread_ids: list[str]

    @property
    def participants(self) -> list[str]:
        return sorted(
            set(
                mime_parse.addresses(self.parsed.sender)
                + mime_parse.addresses(self.parsed.to)
                + mime_parse.addresses(self.parsed.cc)
                + mime_parse.addresses(self.parsed.bcc)
            )
        )

    @property
    def date_drift(self) -> bool:
        claimed = self.parsed.date_header_ms
        return claimed is None or abs(claimed - self.internal_ms) > DATE_DRIFT_MS


@dataclasses.dataclass
class Document:
    id: str
    messages: list[Message]
    decision: str = "unreviewed"
    title: str = ""
    note: str = ""
    file_stem: str = ""
    hints: list[brief_module.Hint] = dataclasses.field(default_factory=list)
    # Messages collected after the last decision on this thread: it needs review again.
    new_since_decision: int = 0

    @property
    def first(self) -> Message:
        return self.messages[0]

    @property
    def doc_keys(self) -> list[str]:
        return [m.doc_key for m in self.messages]

    @property
    def custodians(self) -> list[str]:
        return sorted({c for m in self.messages for c in m.custodians})

    @property
    def attachment_count(self) -> int:
        return sum(len(m.parsed.attachments) for m in self.messages)


# -- time --------------------------------------------------------------------


def local_time(ms: int, zone: str) -> datetime.datetime:
    return datetime.datetime.fromtimestamp(ms / 1000, tz=zoneinfo.ZoneInfo(zone))


def full_timestamp(ms: int, zone: str) -> str:
    """'2025-03-04 09:12:07 PST (UTC-08:00), 17:12:07 UTC': date, exact time, zone."""
    local = local_time(ms, zone)
    utc = local.astimezone(datetime.timezone.utc)
    offset = local.strftime("%z")
    return f"{local:%Y-%m-%d %H:%M:%S} {local:%Z} (UTC{offset[:3]}:{offset[3:]}), {utc:%H:%M:%S} UTC"


# -- grouping ----------------------------------------------------------------


class _Union:
    def __init__(self) -> None:
        self.parent: dict[str, str] = {}

    def find(self, key: str) -> str:
        self.parent.setdefault(key, key)
        while self.parent[key] != key:
            self.parent[key] = self.parent[self.parent[key]]
            key = self.parent[key]
        return key

    def join(self, a: str, b: str) -> None:
        root_a, root_b = self.find(a), self.find(b)
        if root_a != root_b:
            self.parent[max(root_a, root_b)] = min(root_a, root_b)


def dedupe(rows: list[dict], read_native) -> list[Message]:
    """``rows``: store message rows (with custodian). ``read_native(path) -> bytes``."""
    by_key: dict[str, Message] = {}
    for row in rows:
        existing = by_key.get(row["doc_key"])
        if existing is None:
            parsed = mime_parse.parse(read_native(row["native_path"]))
            by_key[row["doc_key"]] = Message(
                doc_key=row["doc_key"],
                internal_ms=row["internal_ms"],
                parsed=parsed,
                native_path=row["native_path"],
                sha256=row["sha256"],
                custodians=[row["custodian"]],
                gmail_ids=[row["gmail_id"]],
                thread_ids=[f"{row['account_id']}:{row['thread_id']}"]
                if row.get("thread_id")
                else [],
            )
            continue
        if row["custodian"] not in existing.custodians:
            existing.custodians.append(row["custodian"])
        existing.gmail_ids.append(row["gmail_id"])
        # Gmail's earliest receipt across custodians is the one shown.
        existing.internal_ms = min(existing.internal_ms, row["internal_ms"])
        if row.get("thread_id"):
            existing.thread_ids.append(f"{row['account_id']}:{row['thread_id']}")
    return sorted(by_key.values(), key=lambda m: (m.internal_ms, m.doc_key))


def group_threads(messages: list[Message]) -> list[Document]:
    union = _Union()
    keys = {m.doc_key for m in messages}
    thread_owner: dict[str, str] = {}
    for message in messages:
        union.find(message.doc_key)
        links = [message.parsed.in_reply_to, *message.parsed.references]
        for link in links:
            linked = "mid:" + mime_parse.normalize_message_id(link) if link else ""
            if linked in keys:
                union.join(message.doc_key, linked)
        for thread in message.thread_ids:
            if thread in thread_owner:
                union.join(message.doc_key, thread_owner[thread])
            else:
                thread_owner[thread] = message.doc_key
    groups: dict[str, list[Message]] = {}
    for message in messages:
        groups.setdefault(union.find(message.doc_key), []).append(message)
    documents = []
    for members in groups.values():
        members.sort(key=lambda m: (m.internal_ms, m.doc_key))
        doc_id = hashlib.sha256(members[0].doc_key.encode()).hexdigest()[:12]
        documents.append(Document(id=doc_id, messages=members))
    documents.sort(key=lambda d: (d.first.internal_ms, d.id))
    return documents


def apply_decisions(documents: list[Document], decisions: dict[str, dict]) -> None:
    """A document takes the latest decision made on its messages, but only while
    that decision covers every message in it.

    A message collected after the thread was decided has never been reviewed, so the
    whole document goes back to unreviewed (title and note are kept for the
    reviewer); it never ships on the earlier decision.
    """
    for document in documents:
        found = [decisions[k] for k in document.doc_keys if k in decisions]
        if not found:
            continue
        latest = max(found, key=lambda d: d["updated_ms"])
        document.title = latest.get("title", "")
        document.note = latest.get("note", "")
        document.new_since_decision = len(document.doc_keys) - len(found)
        document.decision = (
            "unreviewed" if document.new_since_decision else latest["value"]
        )


# -- names -------------------------------------------------------------------


def sender_label(sender: str, aliases: dict[str, str]) -> str:
    name, address = email_utils.parseaddr(sender)
    if address.lower() in aliases:
        return aliases[address.lower()]
    words = re.findall(r"[A-Za-z0-9]+", name) or re.findall(
        r"[A-Za-z0-9]+", address.split("@")[0]
    )
    return "".join(w[:1].upper() + w[1:] for w in words)[:24] or "Unknown"


def short_description(subject: str, max_words: int = 6) -> str:
    text = re.sub(r"^\s*((re|fw|fwd)\s*:\s*)+", "", subject, flags=re.IGNORECASE)
    words = [w for w in re.findall(r"[A-Za-z0-9]+", text) if w.lower() not in _STOP]
    picked = [w[:1].upper() + w[1:] for w in words[:max_words]]
    return "_".join(picked) or "No_Subject"


def safe_component(text: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "_", text).strip("_")
    return re.sub(r"_+", "_", cleaned)[:80] or "Untitled"


def date_span(first_ms: int, last_ms: int, zone: str) -> str:
    """``YYYY-MM-DD_HHMM`` of the first message (matter zone), then the last day.

    The time is in the name so that a plain filename sort, which drives the firm's
    Bates order, is chronological within a day too.
    """
    first = local_time(first_ms, zone)
    start, end = first.date(), local_time(last_ms, zone).date()
    head = f"{start.isoformat()}_{first:%H%M}"
    if start == end:
        return head
    if (start.year, start.month) == (end.year, end.month):
        return f"{head}_to_{end:%d}"
    if start.year == end.year:
        return f"{head}_to_{end:%m-%d}"
    return f"{head}_to_{end.isoformat()}"


def assign_names(documents: list[Document], brief: brief_module.Brief) -> None:
    used: set[str] = set()
    for document in documents:
        sender = sender_label(document.first.parsed.sender, brief.aliases)
        if document.title:
            description = safe_component(document.title)
        else:
            description = short_description(document.first.parsed.subject)
            if len(document.messages) > 1:
                description += "_Thread"
        span = date_span(
            document.first.internal_ms,
            document.messages[-1].internal_ms,
            brief.time_zone,
        )
        stem = f"{span}_{sender}_{description}"
        candidate, suffix = stem, 2
        while candidate.lower() in used:
            candidate, suffix = f"{stem}_{suffix}", suffix + 1
        used.add(candidate.lower())
        document.file_stem = candidate


def attachment_stem(
    document_stem: str, index: int, filename: str, total: int = 1
) -> str:
    """``<document>_att01_<name>``: zero-padded (at least two digits, more when the
    document has 100+ attachments) so ``att10`` sorts after ``att09``."""
    base = pathlib.PurePath(filename).stem
    width = max(2, len(str(total)))
    return f"{document_stem}_att{index:0{width}d}_{safe_component(base)}"


def document_type(document: Document) -> str:
    if len(document.messages) == 1:
        return "Email"
    return f"Email thread ({len(document.messages)} messages)"


_TYPE_NAMES = {
    "application/pdf": "PDF document",
    "application/msword": "Word document",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "Word document",
    "application/vnd.ms-excel": "Spreadsheet",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "Spreadsheet",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": "Slide deck",
    "text/csv": "Spreadsheet (CSV)",
    "text/plain": "Text file",
}


def attachment_type(content_type: str) -> str:
    if content_type.startswith("image/"):
        return "Attachment: image"
    return f"Attachment: {_TYPE_NAMES.get(content_type, 'file')}"


def build(
    rows: list[dict], decisions: dict[str, dict], brief: brief_module.Brief, read_native
) -> list[Document]:
    documents = group_threads(dedupe(rows, read_native))
    apply_decisions(documents, decisions)
    assign_names(documents, brief)
    for document in documents:
        document.hints = brief_module.hints(
            brief,
            [
                {
                    "subject": m.parsed.subject,
                    "body_text": m.parsed.body_text,
                    "participants": m.participants,
                }
                for m in document.messages
            ],
        )
    return documents
