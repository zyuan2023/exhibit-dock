"""Read one native RFC 822 message into what the rest of the tool needs.

The native bytes are never changed: this module only reads them. HTML bodies are
turned into text here (scripts, styles and remote images dropped), so rendering
never loads anything from the sender's servers.
"""

import dataclasses
import email
import hashlib
import html.parser
import re
from email import message as email_message
from email import policy
from email import utils as email_utils

_BLOCK_TAGS = {
    "p", "div", "br", "tr", "li", "h1", "h2", "h3", "h4", "h5", "h6",
    "blockquote", "table", "section", "article", "header", "footer", "pre", "hr",
}  # fmt: skip
_SKIP_TAGS = {"script", "style", "head", "title"}
# An attached email is written back out as the parser holds it, with CRLF line ends
# (the email parser keeps no copy of the part's original bytes).
_EMBEDDED = policy.compat32.clone(linesep="\r\n")


@dataclasses.dataclass(frozen=True)
class Attachment:
    filename: str
    content_type: str
    payload: bytes
    sha256: str

    @property
    def size(self) -> int:
        return len(self.payload)


@dataclasses.dataclass(frozen=True)
class ParsedMessage:
    message_id: str
    in_reply_to: str
    references: list[str]
    sender: str
    to: str
    cc: str
    bcc: str
    subject: str
    date_header: str
    date_header_ms: int | None
    body_text: str
    body_was_html: bool
    attachments: list[Attachment]


class _HtmlText(html.parser.HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _SKIP_TAGS:
            self._skip += 1
        elif tag == "img":
            alt = dict(attrs).get("alt") or ""
            self._parts.append(f"[image not loaded{': ' + alt if alt else ''}]")
        elif tag in _BLOCK_TAGS:
            self._parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIP_TAGS and self._skip:
            self._skip -= 1
        elif tag in _BLOCK_TAGS:
            self._parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self._parts.append(data)

    def text(self) -> str:
        joined = "".join(self._parts)
        lines = [re.sub(r"[ \t ]+", " ", line).strip() for line in joined.splitlines()]
        return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def html_to_text(markup: str) -> str:
    parser = _HtmlText()
    parser.feed(markup)
    parser.close()
    return parser.text()


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def normalize_message_id(value: str) -> str:
    return value.strip().strip("<>").strip().lower()


def _header(msg: email_message.EmailMessage, name: str) -> str:
    """The header's text. A value the email library cannot parse (a hostile Date that
    overflows, a broken address list) is returned as sent instead of failing."""
    try:
        value = msg.get(name)
        text = str(value) if value is not None else ""
    except Exception:  # noqa: BLE001 (hostile header: fall back to the raw text)
        text = next(
            (str(v) for k, v in msg.raw_items() if k.lower() == name.lower()), ""
        )
    return " ".join(text.split())


def _date_ms(value: str) -> int | None:
    if not value:
        return None
    try:
        parsed = email_utils.parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError, OverflowError):
        return None
    if parsed is None or parsed.tzinfo is None:
        return None
    try:
        return int(parsed.timestamp() * 1000)
    except (OverflowError, OSError, ValueError):
        return None


def _part_text(part: email_message.MIMEPart) -> str:
    try:
        content = part.get_content()
    except (LookupError, UnicodeDecodeError, AssertionError):
        raw = part.get_payload(decode=True) or b""
        content = (
            raw.decode("utf-8", errors="replace")
            if isinstance(raw, bytes)
            else str(raw)
        )
    return content if isinstance(content, str) else ""


def _attachment_bytes(part: email_message.MIMEPart) -> bytes | None:
    """The attachment's file. An attached email (``message/rfc822``) or other
    container part has no decoded payload: its file is the embedded message."""
    if part.is_multipart() or part.get_content_maintype() == "message":
        inner = part.get_payload()
        if isinstance(inner, list) and len(inner) == 1:
            return inner[0].as_bytes(policy=_EMBEDDED)
        return part.as_bytes(policy=_EMBEDDED)
    payload = part.get_payload(decode=True)
    return payload if isinstance(payload, bytes) else None


def _default_filename(part: email_message.MIMEPart) -> str:
    if part.get_content_type() == "message/rfc822":
        return "attached message.eml"
    return "unnamed attachment"


def parse(raw: bytes) -> ParsedMessage:
    msg = email.message_from_bytes(raw, policy=policy.default)
    assert isinstance(msg, email_message.EmailMessage)
    plain = msg.get_body(preferencelist=("plain",))
    rich = msg.get_body(preferencelist=("html",))
    if plain is not None:
        body, was_html = _part_text(plain), False
    elif rich is not None:
        body, was_html = html_to_text(_part_text(rich)), True
    else:
        body, was_html = "", False

    attachments: list[Attachment] = []
    for part in msg.iter_attachments():
        payload = _attachment_bytes(part)
        if payload is None:
            continue
        attachments.append(
            Attachment(
                filename=part.get_filename() or _default_filename(part),
                content_type=part.get_content_type(),
                payload=payload,
                sha256=sha256_hex(payload),
            )
        )

    date_header = _header(msg, "Date")
    return ParsedMessage(
        message_id=_header(msg, "Message-ID"),
        in_reply_to=_header(msg, "In-Reply-To"),
        references=_header(msg, "References").split(),
        sender=_header(msg, "From"),
        to=_header(msg, "To"),
        cc=_header(msg, "Cc"),
        bcc=_header(msg, "Bcc"),
        subject=_header(msg, "Subject"),
        date_header=date_header,
        date_header_ms=_date_ms(date_header),
        body_text=body.replace("\r\n", "\n").strip(),
        body_was_html=was_html,
        attachments=attachments,
    )


def addresses(header_value: str) -> list[str]:
    """The bare, lowercased email addresses in a From/To/Cc value."""
    return [
        addr.lower() for _name, addr in email_utils.getaddresses([header_value]) if addr
    ]


def doc_key(parsed: ParsedMessage) -> str:
    """The identity used to dedupe copies held by several custodians.

    Message-ID when present; otherwise a hash of who, when, what. Two messages
    with different Message-IDs are never merged, even when their text matches.
    """
    if parsed.message_id:
        return "mid:" + normalize_message_id(parsed.message_id)
    basis = "\x1f".join(
        [
            parsed.sender.lower(),
            parsed.to.lower(),
            parsed.date_header,
            parsed.subject,
            parsed.body_text,
        ]
    )
    return "hash:" + sha256_hex(basis.encode("utf-8"))
