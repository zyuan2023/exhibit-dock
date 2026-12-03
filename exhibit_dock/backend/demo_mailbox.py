"""A fictional mailbox, so the tool can be tried and tested with no Google account.

Every person, company and domain here is invented (``*.example``). Two
custodians hold overlapping copies of one thread, so dedupe, threading,
attachments, privilege and redaction flags all have something to act on.
"""

import datetime
import io
import re
import zoneinfo
from email import message as email_message
from email import utils as email_utils

from PIL import Image
from reportlab.lib import pagesizes
from reportlab.pdfgen import canvas

from exhibit_dock.backend import gmail_client
from exhibit_dock.backend import mime_parse

AVERY = "Avery Stone <avery@northwind-labs.example>"
BLAKE = "Blake Rivera <blake@northwind-labs.example>"
CASEY = "Casey Moreau <casey@harbor-capital.example>"
DANA = "Dana Whitfield <dana@whitfield-law.example>"
CUSTOMER = "Jordan Ellis <jordan@acme-retail.example>"

_ZONE = zoneinfo.ZoneInfo("America/Los_Angeles")


def _pdf_bytes(title: str, lines: list[str]) -> bytes:
    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=pagesizes.LETTER, invariant=1)
    pdf.setFont("Helvetica-Bold", 16)
    pdf.drawString(72, 720, title)
    pdf.setFont("Helvetica", 11)
    for index, line in enumerate(lines):
        pdf.drawString(72, 690 - 16 * index, line)
    pdf.showPage()
    pdf.save()
    return buffer.getvalue()


def _png_bytes() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (320, 200), (230, 232, 245)).save(buffer, format="PNG")
    return buffer.getvalue()


def _message(
    *,
    mid: str,
    sender: str,
    to: str,
    subject: str,
    when: datetime.datetime,
    body: str,
    cc: str = "",
    reply_to: str = "",
    references: str = "",
    html: bool = False,
    attachments: list[tuple[str, str, bytes]] | None = None,
) -> bytes:
    msg = email_message.EmailMessage()
    msg["Message-ID"] = f"<{mid}@mail.example>"
    msg["From"] = sender
    msg["To"] = to
    if cc:
        msg["Cc"] = cc
    msg["Subject"] = subject
    msg["Date"] = email_utils.format_datetime(when)
    if reply_to:
        msg["In-Reply-To"] = f"<{reply_to}@mail.example>"
        msg["References"] = " ".join(
            f"<{ref}@mail.example>" for ref in references.split()
        )
    if html:
        msg.set_content(mime_parse.html_to_text(body))
        msg.add_alternative(body, subtype="html")
    else:
        msg.set_content(body)
    for filename, mime, payload in attachments or []:
        maintype, subtype = mime.split("/", 1)
        msg.add_attachment(
            payload, maintype=maintype, subtype=subtype, filename=filename
        )
    return bytes(msg)


def _when(month: int, day: int, hour: int, minute: int) -> datetime.datetime:
    return datetime.datetime(2025, month, day, hour, minute, tzinfo=_ZONE)


def _corpus() -> list[tuple[str, int, bytes, set[str]]]:
    """(gmail-id stem, internal ms, raw, custodians holding it)."""
    both = {"avery", "blake"}
    items = [
        (
            "m01",
            _when(3, 4, 9, 12),
            _message(
                mid="m01",
                sender=AVERY,
                to=BLAKE,
                subject="Vesting schedule: one-year cliff",
                when=_when(3, 4, 9, 12),
                body=(
                    "Blake,\n\nConfirming what we agreed on the call: four-year vesting with a "
                    "one-year cliff for both of us, starting March 1.\n\nAvery"
                ),
            ),
            both,
        ),
        (
            "m02",
            _when(4, 10, 14, 30),
            _message(
                mid="m02",
                sender=CASEY,
                to=AVERY,
                cc=BLAKE,
                subject="Mutual NDA for the pilot",
                when=_when(4, 10, 14, 30),
                body="Avery, attached is the mutual NDA we discussed. Signed on our side.\n\nCasey",
                attachments=[
                    (
                        "Mutual_NDA_signed.pdf",
                        "application/pdf",
                        _pdf_bytes(
                            "Mutual Non-Disclosure Agreement",
                            [
                                "Between the parties named below.",
                                "Effective April 10, 2025.",
                            ],
                        ),
                    )
                ],
            ),
            both,
        ),
        (
            "m03",
            _when(5, 12, 16, 5),
            _message(
                mid="m03",
                sender=CASEY,
                to=f"{AVERY}, {BLAKE}",
                subject="Important next steps",
                when=_when(5, 12, 16, 5),
                html=True,
                body=(
                    "<p>Team,</p><p>Before the term sheet, we need the <b>go-to-market deck</b> "
                    "revised. The current plan does not work for us.</p>"
                    '<img src="https://tracker.example/pixel.gif" alt="logo"><p>Casey</p>'
                ),
            ),
            both,
        ),
        (
            "m04",
            _when(5, 12, 18, 40),
            _message(
                mid="m04",
                sender=AVERY,
                to=CASEY,
                cc=BLAKE,
                subject="Re: Important next steps",
                when=_when(5, 12, 18, 40),
                reply_to="m03",
                references="m03",
                body="Casey, we disagree with the pushback on the deck. Revised slides attached.\n\nAvery",
                attachments=[("GTM_slides.png", "image/png", _png_bytes())],
            ),
            {"avery"},
        ),
        (
            "m05",
            _when(5, 13, 8, 15),
            _message(
                mid="m05",
                sender=CASEY,
                to=AVERY,
                cc=BLAKE,
                subject="Re: Important next steps",
                when=_when(5, 13, 8, 15),
                reply_to="m04",
                references="m03 m04",
                body="Avery, noted. We will hold off until we talk on Friday.\n\nCasey",
            ),
            both,
        ),
        (
            "m06",
            _when(5, 14, 11, 0),
            _message(
                mid="m06",
                sender=BLAKE,
                to=DANA,
                cc=AVERY,
                subject="Question on the term sheet",
                when=_when(5, 14, 11, 0),
                body="Dana, can you advise on whether the hold-off email changes our position? Privileged.\n\nBlake",
            ),
            {"blake"},
        ),
        (
            "m07",
            _when(6, 2, 10, 20),
            _message(
                mid="m07",
                sender=CUSTOMER,
                to=AVERY,
                subject="Pilot results and pricing",
                when=_when(6, 2, 10, 20),
                body="Avery, the pilot went well. Our annual revenue figures are in the attached sheet.\n\nJordan",
                attachments=[
                    (
                        "pilot_numbers.csv",
                        "text/csv",
                        b"month,units\nApril,120\nMay,180\n",
                    )
                ],
            ),
            {"avery"},
        ),
        (
            "m08",
            _when(6, 20, 9, 0),
            _message(
                mid="m08",
                sender="Team Lunch <events@office-club.example>",
                to=AVERY,
                subject="Friday lunch menu",
                when=_when(6, 20, 9, 0),
                body="This week: tacos.",
            ),
            {"avery"},
        ),
    ]
    out = []
    for stem, when, raw, holders in items:
        # Gmail's internal date sits a few seconds after the sender's Date header.
        out.append((stem, int(when.timestamp() * 1000) + 4000, raw, holders))
    return out


_TOKEN = re.compile(r'(-?)\{([^}]*)\}|(-?)(\w+:)?("[^"]*"|\S+)')


def _term_ok(prefix: str, value: str, text: str, internal_ms: int) -> bool | None:
    """One search term against one message; None when the term does not filter."""
    value = value.strip('"').lower()
    if prefix in ("after:", "before:"):
        try:
            seconds = int(value)
        except ValueError:
            return None
        return (
            internal_ms >= seconds * 1000
            if prefix == "after:"
            else internal_ms < seconds * 1000
        )
    if prefix == "in:" or value in ("or", "and", ""):
        return None
    return value.lstrip("@") in text


def _matches(query: str, raw: bytes, internal_ms: int) -> bool:
    """A small subset of Gmail search: words, phrases, {OR groups}, from/to/cc, after/before."""
    text = raw.decode("utf-8", errors="replace").lower()
    for group_neg, group, neg, prefix, value in _TOKEN.findall(query):
        if group or group_neg:
            inner = [
                _term_ok(p, v, text, internal_ms)
                for _n, _g, _m, p, v in _TOKEN.findall(group)
                if v
            ]
            decided = [r for r in inner if r is not None]
            if not decided:
                continue
            ok = any(decided)
            negate = bool(group_neg)
        else:
            result = _term_ok(prefix, value, text, internal_ms)
            if result is None:
                continue
            ok, negate = result, bool(neg)
        if ok == negate:
            return False
    return True


class DemoMailbox:
    def __init__(self, custodian: str) -> None:
        self._custodian = custodian
        self._items = {
            f"{custodian}-{stem}": (internal, raw)
            for stem, internal, raw, holders in _corpus()
            if custodian in holders
        }

    def address(self) -> str:
        return f"{self._custodian}@northwind-labs.example"

    def search(self, query: str, limit: int) -> gmail_client.ListResult:
        ids = [
            gid
            for gid, (internal, raw) in self._items.items()
            if _matches(query, raw, internal)
        ]
        return gmail_client.ListResult(ids=ids[:limit], history_id="demo")

    def fetch(self, gmail_id: str) -> gmail_client.RawMessage:
        internal, raw = self._items[gmail_id]
        return gmail_client.RawMessage(
            gmail_id=gmail_id,
            thread_id="",
            internal_ms=internal,
            label_ids=["INBOX"],
            raw=raw,
        )


DEMO_CUSTODIANS = ("avery", "blake")
