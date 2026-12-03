"""A generated, seeded mailbox corpus: the fixture for repeatable production testing.

``demo_mailbox`` is eight hand-written messages, enough to try the tool. A
production (Bates numbers, DAT/OPT load files, families, redaction burn-in,
hash checks) needs more: every awkward case a real mailbox throws at it, in
volume, and the SAME bytes on every run so a production built twice can be
compared file by file. So this module generates the corpus from ``(seed, size)``:

* Deterministic. Only ``random.Random(seed)`` drives choices; MIME boundaries,
  Message-IDs, Date headers, Gmail ids and receipt times are derived from the
  seed; office files are zips with fixed member dates and fixed docProps; PDFs
  use reportlab ``invariant=1``; images carry no metadata. No clock, no uuid.
* Invented. Every person and company comes from small name lists and lives on a
  ``*.example`` domain.
* Awkward on purpose, at every size: cross-custodian duplicates, threads that
  span months, a 13-attachment message, multi-page PDFs (one with text near the
  bottom edge), colour and greyscale images, docx/xlsx/csv, an attached email
  that carries its own attachment, HTML-only bodies, Unicode names and subjects,
  a formula-looking subject, an unparseable Date, no Message-ID, Bcc, counsel
  mail, and sensitive lines (account numbers, home addresses) for redaction.
* Matched to ``brief(seed)``: collecting with the brief's queries finds every
  message meant to be collected and none of the decoys (spam, and a relevant
  message dated before the window).

``expected(seed, size)`` summarises the corpus so tests can assert counts and
find each special case by its item key.
"""

import base64
import collections
import dataclasses
import datetime
import functools
import hashlib
import io
import random
import zipfile
import zoneinfo
from email import header as email_header
from email import utils as email_utils
from urllib import parse as url_parse
from xml.sax import saxutils

from PIL import Image
from PIL import ImageDraw
from reportlab.lib import pagesizes
from reportlab.pdfgen import canvas

from exhibit_dock.backend import demo_mailbox
from exhibit_dock.backend import gmail_client

SIZES = {"small": 14, "medium": 60, "large": 400}
CUSTODIANS = ("morgan", "riley", "sam")

# Tags of the cases a production must get right; every one is present at every size.
SPECIAL_CASES = (
    "cross_custodian_duplicate",
    "thread_spans_months",
    "many_attachments",
    "multipage_pdf",
    "pdf_text_near_bottom",
    "colour_image",
    "greyscale_scan",
    "docx",
    "xlsx",
    "csv",
    "nested_family",
    "html_only",
    "unicode_name",
    "unicode_subject",
    "formula_subject",
    "bad_date",
    "no_message_id",
    "bcc",
    "privileged_domain",
    "sensitive_body",
    "sensitive_attachment",
    "decoy",
    "outside_window",
)
# Present from "medium" up (a 12-message thread does not fit in "small").
LONG_THREAD = "long_thread"

SENSITIVE_WORDS = ("account number", "home address", "date of birth")

_FIRST = (
    "Avery", "Blake", "Casey", "Dana", "Emery", "Finley", "Harper", "Jordan",
    "Kendall", "Logan", "Parker", "Quinn", "Reese", "Rowan", "Skyler", "Tatum",
)  # fmt: skip
_LAST = (
    "Stone", "Rivera", "Moreau", "Okafor", "Lindqvist", "Haddad", "Novak",
    "Castellano", "Brennan", "Ashby", "Delacroix", "Pemberton", "Vasquez",
)  # fmt: skip
_COUNSEL_LAST = ("Whitcombe", "Hartwell", "Ainsley", "Thornbury", "Kessler", "Marlowe")
_COMPANY = (
    "north", "harbor", "cedar", "quarry", "lumen", "osprey", "tidal",
    "granite", "meadow", "juniper", "copper", "birch", "falcon", "willow",
)  # fmt: skip
_CODENAMES = (
    "Larkspur", "Bramblewood", "Quillon", "Tidewater",
    "Moonrail", "Thistledown", "Saltmarsh", "Kestrelwick",
)  # fmt: skip
_PHRASES = ("Saffron Gate", "Halcyon Key", "Amber Lantern", "Silver Fen")
_ISSUES = (
    ("Earn-out dispute", ("earn-out", "milestone payment")),
    ("Exclusivity breach", ("exclusivity", "side letter")),
    ("Delivery delays", ("shipment slip", "late delivery")),
    ("Price change", ("repricing", "price increase notice")),
)
_ZONES = ("America/Los_Angeles", "America/New_York", "America/Chicago", "Europe/London")
_STREETS = ("Larch Hollow Road", "Quince Terrace", "Old Mill Lane", "Fernbank Close")
_TOWNS = ("Fernvale", "Ashcombe", "Millbrook", "Stonecrest")
_SPAN_DAYS = 240
_ZIP_DATE = (2024, 1, 1, 0, 0, 0)
_CRLF = b"\r\n"

# Decoy text: no brief domain, keyword or issue term can appear in it (tests check).
_SPAM = (
    (
        "Weekend flash sale: garden chairs",
        "Flash sale on garden chairs this weekend only.",
    ),
    ("Your weekly recipe digest", "Five soups to try this week, plus a bread recipe."),
    (
        "Claim your loyalty points",
        "You have points waiting. Log in to see your rewards.",
    ),
    ("Webinar: tidy your inbox", "Join our free webinar on inbox habits next Tuesday."),
)


@dataclasses.dataclass(frozen=True)
class Person:
    name: str
    address: str
    custodian: str = ""  # the CUSTODIANS key when this person's mailbox is collected

    def header(self) -> str:
        return email_utils.formataddr((self.name, self.address), charset="utf-8")


@dataclasses.dataclass(frozen=True)
class Item:
    """One unique message. Each holder has its own copy (same bytes, its own Gmail id)."""

    key: str  # stable within (seed, size): "deal-1", "t004-m02", ...
    thread: str  # the thread it belongs to (a key, not a Gmail thread id)
    message_id: str  # "" when the message has none
    internal_ms: int
    raw: bytes
    holders: tuple[str, ...]
    gmail_ids: dict[str, str]  # custodian -> Gmail message id
    thread_ids: dict[str, str]  # custodian -> Gmail thread id
    labels: dict[str, list[str]]  # custodian -> Gmail labels
    collect: bool  # meant to be found by brief(seed)'s queries
    attachments: tuple[str, ...]  # top-level attachment file names, in message order
    tags: tuple[str, ...]


@dataclasses.dataclass(frozen=True)
class _World:
    seed: int
    zone: zoneinfo.ZoneInfo
    start: datetime.datetime  # the window's first day, 00:00 in the zone
    home: str
    investor: str
    customer: str
    counsel: str
    custodians: dict[str, Person]
    investors: tuple[Person, ...]
    customers: tuple[Person, ...]
    lawyers: tuple[Person, ...]
    unicode_people: tuple[Person, ...]
    keywords: tuple[str, ...]
    issues: tuple[tuple[str, tuple[str, ...]], ...]

    @property
    def terms(self) -> tuple[str, ...]:
        return (*self.keywords, *(t for _name, terms in self.issues for t in terms))


def _digest(*parts: object) -> str:
    return hashlib.sha256(":".join(str(p) for p in parts).encode()).hexdigest()


@functools.lru_cache(maxsize=32)
def _world(seed: int) -> _World:
    rng = random.Random(f"world:{seed}")
    words = rng.sample(_COMPANY, 4)
    home = f"{words[0]}-works.example"
    investor = f"{words[1]}-capital.example"
    customer = f"{words[2]}-retail.example"
    counsel = f"{rng.choice(_COUNSEL_LAST).lower()}-law.example"
    firsts = rng.sample(_FIRST, 9)
    lasts = [rng.choice(_LAST) for _ in range(9)]

    def people(domain: str, start: int) -> tuple[Person, ...]:
        return tuple(
            Person(
                f"{firsts[i]} {lasts[i]}",
                f"{firsts[i].lower()}.{lasts[i].lower()}@{domain}",
            )
            for i in range(start, start + 2)
        )

    custodians = {
        key: Person(f"{key.title()} {lasts[6 + i]}", f"{key}@{home}", key)
        for i, key in enumerate(CUSTODIANS)
    }
    unicode_people = (
        Person("Zoë Núñez-Østergaard", f"zoe.nunez@{investor}"),
        Person("林美玲 (Mei-Ling Lin)", f"meiling.lin@{customer}"),
    )
    year = 2023 + rng.randrange(3)
    start = datetime.datetime(
        year,
        1 + rng.randrange(3),
        1 + rng.randrange(25),
        tzinfo=zoneinfo.ZoneInfo("UTC"),
    )
    zone = zoneinfo.ZoneInfo(rng.choice(_ZONES))
    issues = tuple(rng.sample(_ISSUES, 2))
    return _World(
        seed=seed,
        zone=zone,
        start=start.replace(tzinfo=zone),
        home=home,
        investor=investor,
        customer=customer,
        counsel=counsel,
        custodians=custodians,
        investors=people(investor, 0),
        customers=people(customer, 2),
        lawyers=people(counsel, 4),
        unicode_people=unicode_people,
        keywords=(rng.choice(_CODENAMES), rng.choice(_PHRASES)),
        issues=issues,
    )


def brief(seed: int) -> dict:
    """A matter brief (``brief.from_dict`` shape) whose queries collect this corpus."""
    world = _world(seed)
    aliases = {p.address: p.custodian.title() for p in world.custodians.values()}
    aliases[world.investors[0].address] = "Investor"
    aliases[world.customers[0].address] = "Customer"
    aliases[world.lawyers[0].address] = "Counsel"
    return {
        "time_zone": world.zone.key,
        "date_from": world.start.date().isoformat(),
        "date_to": (world.start + datetime.timedelta(days=_SPAN_DAYS))
        .date()
        .isoformat(),
        "domains": [world.investor, world.customer, world.counsel],
        "keywords": list(world.keywords),
        "issues": [
            {"name": name, "terms": list(terms)} for name, terms in world.issues
        ],
        "privileged_domains": [world.counsel],
        "sensitive_words": list(SENSITIVE_WORDS),
        "aliases": aliases,
    }


# -- attachments ------------------------------------------------------------------


def _pdf(title: str, pages: list[list[str]], bottom_line: str = "") -> bytes:
    """A text PDF; ``bottom_line`` goes 18 pt above the bottom edge of the last page."""
    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=pagesizes.LETTER, invariant=1)
    pdf.setTitle(title)
    for number, lines in enumerate(pages, start=1):
        pdf.setFont("Helvetica-Bold", 15)
        pdf.drawString(72, 720, title)
        pdf.setFont("Helvetica", 11)
        for index, line in enumerate(lines):
            pdf.drawString(72, 690 - 16 * index, line)
        pdf.drawString(500, 740, f"Page {number} of {len(pages)}")
        if bottom_line and number == len(pages):
            pdf.setFont("Helvetica", 8)
            pdf.drawString(72, 18, bottom_line)
        pdf.showPage()
    pdf.save()
    return buffer.getvalue()


def _zip(members: list[tuple[str, str]]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, text in members:
            info = zipfile.ZipInfo(name, date_time=_ZIP_DATE)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3
            info.external_attr = 0o644 << 16
            archive.writestr(info, text.encode("utf-8"))
    return buffer.getvalue()


_XML = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PKG_REL = "http://schemas.openxmlformats.org/package/2006/relationships"


def _core_props(title: str, author: str, when: str) -> str:
    return (
        f"{_XML}<cp:coreProperties "
        'xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" '
        'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
        f"<dc:title>{saxutils.escape(title)}</dc:title><dc:creator>{saxutils.escape(author)}</dc:creator>"
        f'<dcterms:created xsi:type="dcterms:W3CDTF">{when}</dcterms:created>'
        f'<dcterms:modified xsi:type="dcterms:W3CDTF">{when}</dcterms:modified>'
        "</cp:coreProperties>"
    )


def _content_types(overrides: dict[str, str]) -> str:
    parts = "".join(
        f'<Override PartName="{name}" ContentType="{kind}"/>'
        for name, kind in overrides.items()
    )
    return (
        f'{_XML}<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        f"{parts}"
        '<Override PartName="/docProps/core.xml" '
        'ContentType="application/vnd.openxmlformats-package.core-properties+xml"/></Types>'
    )


def _root_rels(main: str) -> str:
    return (
        f'{_XML}<Relationships xmlns="{_PKG_REL}">'
        f'<Relationship Id="rId1" Type="{_REL}/officeDocument" Target="{main}"/>'
        '<Relationship Id="rId2" '
        'Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" '
        'Target="docProps/core.xml"/></Relationships>'
    )


def _docx(title: str, author: str, when: str, paragraphs: list[str]) -> bytes:
    body = "".join(
        f'<w:p><w:r><w:t xml:space="preserve">{saxutils.escape(p)}</w:t></w:r></w:p>'
        for p in [title, *paragraphs]
    )
    document = (
        f'{_XML}<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{body}</w:body></w:document>"
    )
    main = "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"
    return _zip(
        [
            ("[Content_Types].xml", _content_types({"/word/document.xml": main})),
            ("_rels/.rels", _root_rels("word/document.xml")),
            ("word/document.xml", document),
            ("docProps/core.xml", _core_props(title, author, when)),
        ]
    )


def _column(index: int) -> str:
    letters = ""
    index += 1
    while index:
        index, rest = divmod(index - 1, 26)
        letters = chr(65 + rest) + letters
    return letters


def _xlsx(title: str, author: str, when: str, rows: list[list[str | int]]) -> bytes:
    cells = []
    for r, row in enumerate(rows, start=1):
        out = []
        for c, value in enumerate(row):
            ref = f"{_column(c)}{r}"
            if isinstance(value, int):
                out.append(f'<c r="{ref}"><v>{value}</v></c>')
            else:
                out.append(
                    f'<c r="{ref}" t="inlineStr"><is><t xml:space="preserve">'
                    f"{saxutils.escape(value)}</t></is></c>"
                )
        cells.append(f'<row r="{r}">{"".join(out)}</row>')
    main = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    sheet = f'{_XML}<worksheet xmlns="{main}"><sheetData>{"".join(cells)}</sheetData></worksheet>'
    workbook = (
        f'{_XML}<workbook xmlns="{main}" xmlns:r="{_REL}"><sheets>'
        '<sheet name="Sheet1" sheetId="1" r:id="rId1"/></sheets></workbook>'
    )
    workbook_rels = (
        f'{_XML}<Relationships xmlns="{_PKG_REL}">'
        f'<Relationship Id="rId1" Type="{_REL}/worksheet" Target="worksheets/sheet1.xml"/>'
        "</Relationships>"
    )
    kinds = {
        "/xl/workbook.xml": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml",
        "/xl/worksheets/sheet1.xml": "application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml",
    }
    return _zip(
        [
            ("[Content_Types].xml", _content_types(kinds)),
            ("_rels/.rels", _root_rels("xl/workbook.xml")),
            ("xl/workbook.xml", workbook),
            ("xl/_rels/workbook.xml.rels", workbook_rels),
            ("xl/worksheets/sheet1.xml", sheet),
            ("docProps/core.xml", _core_props(title, author, when)),
        ]
    )


def _png(rng: random.Random, size: tuple[int, int] = (240, 150)) -> bytes:
    image = Image.new("RGB", size, tuple(rng.randrange(150, 250) for _ in range(3)))
    draw = ImageDraw.Draw(image)
    for _ in range(4):
        x0, y0 = rng.randrange(size[0] - 40), rng.randrange(size[1] - 30)
        colour = tuple(rng.randrange(256) for _ in range(3))
        draw.rectangle(
            (x0, y0, x0 + rng.randrange(20, 40), y0 + rng.randrange(10, 30)),
            fill=colour,
        )
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _colour_photo(rng: random.Random) -> bytes:
    """A photo-like colour JPEG (gradients and shapes), no EXIF."""
    width, height = 640, 420
    ramp = Image.linear_gradient("L")
    red = ramp.resize((width, height))
    green = ramp.rotate(90).resize((width, height))
    blue = ramp.rotate(rng.choice((180, 270))).resize((width, height))
    image = Image.merge("RGB", (red, green, blue))
    draw = ImageDraw.Draw(image)
    for _ in range(6):
        x0, y0 = rng.randrange(width - 120), rng.randrange(height - 90)
        colour = tuple(rng.randrange(256) for _ in range(3))
        draw.ellipse(
            (x0, y0, x0 + rng.randrange(40, 120), y0 + rng.randrange(30, 90)),
            fill=colour,
        )
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=85)
    return buffer.getvalue()


def _grey_scan(rng: random.Random) -> bytes:
    """A greyscale page as a scanner makes it: off-white paper, speckle, dark text bars."""
    width, height = 850, 1100  # Letter at 100 dpi
    noise = Image.frombytes("L", (170, 220), rng.randbytes(170 * 220))
    paper = noise.resize((width, height)).point(lambda v: 255 - v // 12)
    draw = ImageDraw.Draw(paper)
    y = 90
    while y < height - 120:
        draw.rectangle(
            (80, y, 80 + rng.randrange(400, 690), y + 9), fill=rng.randrange(20, 70)
        )
        y += rng.choice((22, 22, 22, 44))
    buffer = io.BytesIO()
    paper.save(buffer, format="PNG")
    return buffer.getvalue()


# -- MIME (written by hand, so every byte is fixed) ----------------------------------


@dataclasses.dataclass(frozen=True)
class _Attachment:
    filename: str
    content_type: str
    payload: bytes  # for message/rfc822: the embedded message's raw bytes


def _encode(value: str) -> str:
    if value.isascii():
        return value
    return email_header.Header(value, "utf-8").encode(linesep="\r\n")


def _crlf(text: str) -> bytes:
    return text.replace("\r\n", "\n").replace("\n", "\r\n").encode("utf-8")


def _leaf(headers: list[str], body: bytes) -> bytes:
    if not body.endswith(_CRLF):
        body += _CRLF
    return "\r\n".join(headers).encode("utf-8") + _CRLF + _CRLF + body


def _text_part(text: str, subtype: str) -> bytes:
    data = _crlf(text)
    encoding = "7bit" if data.isascii() else "8bit"
    return _leaf(
        [
            f'Content-Type: text/{subtype}; charset="utf-8"',
            f"Content-Transfer-Encoding: {encoding}",
        ],
        data,
    )


def _disposition(filename: str) -> str:
    if filename.isascii():
        return f'Content-Disposition: attachment; filename="{filename}"'
    return (
        f"Content-Disposition: attachment; filename*=utf-8''{url_parse.quote(filename)}"
    )


def _attachment_part(attachment: _Attachment) -> bytes:
    if attachment.content_type == "message/rfc822":
        return _leaf(
            ["Content-Type: message/rfc822", _disposition(attachment.filename)],
            attachment.payload,
        )
    encoded = base64.encodebytes(attachment.payload).replace(b"\n", _CRLF)
    name = attachment.filename if attachment.filename.isascii() else "attachment"
    return _leaf(
        [
            f'Content-Type: {attachment.content_type}; name="{name}"',
            "Content-Transfer-Encoding: base64",
            _disposition(attachment.filename),
        ],
        encoded,
    )


def _multipart(subtype: str, boundary: str, parts: list[bytes]) -> bytes:
    out = f'Content-Type: multipart/{subtype}; boundary="{boundary}"\r\n\r\n'.encode()
    for part in parts:
        out += f"--{boundary}\r\n".encode() + part
    return out + f"--{boundary}--\r\n".encode()


@dataclasses.dataclass
class _Draft:
    """One message before it is written out."""

    key: str
    thread: str
    sender: Person
    to: list[Person]
    subject: str
    when: datetime.datetime
    text: str = ""
    html: str = ""  # with no text: an HTML-only body
    cc: list[Person] = dataclasses.field(default_factory=list)
    bcc: list[Person] = dataclasses.field(default_factory=list)
    attachments: list[_Attachment] = dataclasses.field(default_factory=list)
    message_id: str | None = ""  # "" = derive one; None = the message has none
    in_reply_to: str = ""
    references: list[str] = dataclasses.field(default_factory=list)
    date_header: str = ""  # overrides the Date derived from ``when``
    sender_zone: zoneinfo.ZoneInfo | None = None
    collect: bool = True
    tags: list[str] = dataclasses.field(default_factory=list)
    holders: list[str] = dataclasses.field(default_factory=list)  # derived when empty


def _render(draft: _Draft, seed: int) -> bytes:
    token = _digest("boundary", seed, draft.key)[:24]
    headers = []
    if draft.message_id is not None:
        headers.append(f"Message-ID: <{draft.message_id}>")
    when = draft.when.astimezone(draft.sender_zone) if draft.sender_zone else draft.when
    headers.append(f"Date: {draft.date_header or email_utils.format_datetime(when)}")
    headers.append(f"From: {draft.sender.header()}")
    headers.append("To: " + ", ".join(p.header() for p in draft.to))
    if draft.cc:
        headers.append("Cc: " + ", ".join(p.header() for p in draft.cc))
    if draft.bcc:
        headers.append("Bcc: " + ", ".join(p.header() for p in draft.bcc))
    headers.append(f"Subject: {_encode(draft.subject)}")
    if draft.in_reply_to:
        headers.append(f"In-Reply-To: <{draft.in_reply_to}>")
        headers.append("References: " + " ".join(f"<{r}>" for r in draft.references))
    headers.append("MIME-Version: 1.0")

    if draft.text and draft.html:
        body = _multipart(
            "alternative",
            f"=_alt_{token}",
            [_text_part(draft.text, "plain"), _text_part(draft.html, "html")],
        )
    elif draft.html:
        body = _text_part(draft.html, "html")
    else:
        body = _text_part(draft.text, "plain")
    if draft.attachments:
        body = _multipart(
            "mixed",
            f"=_mix_{token}",
            [body, *(_attachment_part(a) for a in draft.attachments)],
        )
    return "\r\n".join(headers).encode("utf-8") + _CRLF + body


# -- the corpus --------------------------------------------------------------------


class _Builder:
    def __init__(self, seed: int, size: str) -> None:
        self.seed = seed
        self.size = size
        self.world = _world(seed)
        self.rng = random.Random(f"corpus:{seed}:{size}")
        self.drafts: list[_Draft] = []

    # dates -------------------------------------------------------------------
    def at(self, day: float, hour: int | None = None) -> datetime.datetime:
        """A business-hours time ``day`` days into the window, in the matter zone."""
        base = self.world.start + datetime.timedelta(days=int(day))
        hour = hour if hour is not None else self.rng.randrange(7, 19)
        return base.replace(
            hour=hour, minute=self.rng.randrange(60), second=self.rng.randrange(60)
        )

    def mid(self, key: str, person: Person) -> str:
        return f"{_digest('mid', self.seed, key)[:20]}@{person.address.split('@')[1]}"

    def iso(self, when: datetime.datetime) -> str:
        return when.astimezone(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

    # content -----------------------------------------------------------------
    def account_line(self) -> str:
        groups = [f"{self.rng.randrange(1000, 10000)}" for _ in range(3)]
        return (
            f"Our account number is {'-'.join(groups)}-{self.rng.randrange(100, 1000)}."
        )

    def address_line(self) -> str:
        number = self.rng.randrange(10, 400)
        street, town = self.rng.choice(_STREETS), self.rng.choice(_TOWNS)
        return f"My home address is {number} {street}, {town}, ST 00{self.rng.randrange(100, 1000)}."

    def birth_line(self) -> str:
        return f"Date of birth on file: {self.rng.randrange(1, 13):02d}/{self.rng.randrange(1, 29):02d}/19{self.rng.randrange(60, 99)}."

    def sentence(self) -> str:
        world = self.world
        term = self.rng.choice(world.terms)
        templates = (
            "Following up on {t} before the board meeting.",
            "Can we confirm where we landed on {t}?",
            "I have attached my notes on {t} for the file.",
            "The numbers on {t} still do not match what we agreed.",
            "Please hold any changes on {t} until we speak.",
            "We need a decision on {t} by the end of the week.",
        )
        return self.rng.choice(templates).format(t=term)

    def body(self, sender: Person, extra: list[str] | None = None) -> str:
        lines = [self.sentence() for _ in range(self.rng.randrange(1, 4))]
        lines += extra or []
        return "Hi,\n\n" + "\n".join(lines) + f"\n\nThanks,\n{sender.name.split()[0]}"

    def attachment(
        self, kind: str, stem: str, author: str, when: datetime.datetime
    ) -> _Attachment:
        rng = self.rng
        if kind == "pdf":
            pages = [
                [self.sentence() for _ in range(4)] for _ in range(rng.randrange(1, 3))
            ]
            return _Attachment(
                f"{stem}.pdf", "application/pdf", _pdf(stem.replace("_", " "), pages)
            )
        if kind == "docx":
            return _Attachment(
                f"{stem}.docx",
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                _docx(
                    stem, author, self.iso(when), [self.sentence() for _ in range(3)]
                ),
            )
        if kind == "xlsx":
            rows: list[list[str | int]] = [["Month", "Units", "Note"]]
            rows += [
                [f"M{i}", rng.randrange(50, 500), self.sentence()] for i in range(1, 5)
            ]
            return _Attachment(
                f"{stem}.xlsx",
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                _xlsx(stem, author, self.iso(when), rows),
            )
        if kind == "csv":
            data = "month,units\r\n" + "".join(
                f"M{i},{rng.randrange(50, 500)}\r\n" for i in range(1, 5)
            )
            return _Attachment(f"{stem}.csv", "text/csv", data.encode())
        if kind == "txt":
            return _Attachment(
                f"{stem}.txt", "text/plain", _crlf(self.sentence() + "\n")
            )
        return _Attachment(f"{stem}.png", "image/png", _png(rng))

    def add(self, draft: _Draft) -> _Draft:
        self.drafts.append(draft)
        return draft

    def reply(
        self,
        previous: _Draft,
        key: str,
        sender: Person,
        to: list[Person],
        when: datetime.datetime,
        **fields: object,
    ) -> _Draft:
        parent = previous.message_id or self.mid(previous.key, previous.sender)
        subject = (
            previous.subject
            if previous.subject.startswith("Re: ")
            else f"Re: {previous.subject}"
        )
        draft = _Draft(
            key=key,
            thread=previous.thread,
            sender=sender,
            to=to,
            subject=subject,
            when=when,
            in_reply_to=parent,
            references=[*previous.references, parent],
            **fields,  # type: ignore[arg-type]
        )
        return self.add(draft)

    # special cases -------------------------------------------------------------
    def special(self) -> None:
        w, rng = self.world, self.rng
        morgan, riley, sam = (w.custodians[c] for c in CUSTODIANS)
        investor, investor2 = w.investors
        customer, customer2 = w.customers
        lawyer, paralegal = w.lawyers
        keyword = w.keywords[0]

        # A deal thread spanning three months, copies in every mailbox.
        when = self.at(3)
        deal_pdf = _pdf(
            "Term Sheet Draft",
            [
                [
                    f"Project {keyword}: summary of terms.",
                    "Parties: as named in the cover email.",
                ],
                [
                    "Payment instructions:",
                    self.account_line(),
                    "Wire only after countersignature.",
                ],
                ["Schedule of milestones.", "Signature page follows."],
            ],
            bottom_line="Confidential draft: footer text sitting close to the bottom edge of the page.",
        )
        deal_docx = _docx(
            "Side notes",
            investor.name,
            self.iso(when),
            [
                f"Notes on {keyword}.",
                self.address_line(),
                "Please keep this between us.",
            ],
        )
        first = self.add(
            _Draft(
                key="deal-1",
                thread="deal",
                sender=investor,
                to=[morgan, riley],
                cc=[sam, investor2],
                subject=f"{keyword} term sheet",
                when=when,
                text=self.body(investor, [f"Attached is the {keyword} term sheet draft and my side notes."]),
                attachments=[
                    _Attachment("Term_Sheet_Draft.pdf", "application/pdf", deal_pdf),
                    _Attachment(
                        "Side_Notes.docx",
                        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                        deal_docx,
                    ),
                ],
                tags=["cross_custodian_duplicate", "thread_spans_months", "multipage_pdf",
                      "pdf_text_near_bottom", "docx", "sensitive_attachment"],
            )
        )  # fmt: skip
        second = self.reply(
            first,
            "deal-2",
            morgan,
            [investor],
            self.at(21),
            cc=[riley],
            text=self.body(morgan, ["Our model and the raw export are attached."]),
            attachments=[
                self.attachment("xlsx", "Model_v2", morgan.name, self.at(21, 9)),
                self.attachment("csv", "raw_export", morgan.name, self.at(21, 9)),
            ],
            tags=["cross_custodian_duplicate", "xlsx", "csv"],
        )
        self.reply(
            second,
            "deal-3",
            investor,
            [morgan],
            self.at(74),
            html=(
                f"<p>Morgan,</p><p>Photos from the site visit and the signed scan for <b>{keyword}</b>.</p>"
                '<img src="https://tracker.example/pixel.gif" alt="logo"><p>Regards</p>'
            ),
            attachments=[
                _Attachment("site_visit.jpg", "image/jpeg", _colour_photo(rng)),
                _Attachment("signed_scan.png", "image/png", _grey_scan(rng)),
            ],
            tags=["html_only", "colour_image", "greyscale_scan"],
        )

        # Thirteen attachments: order and number padding (1, 2, ..., 10, 11 sort apart).
        kinds = ("pdf", "txt", "png", "csv", "docx", "xlsx")
        when = self.at(30)
        many = [
            self.attachment(
                kinds[(i - 1) % len(kinds)], f"Schedule_{i}", morgan.name, when
            )
            for i in range(1, 14)
        ]
        many[0] = _Attachment(
            "Schedule_1.pdf",
            "application/pdf",
            _pdf(
                "Schedule 1", [[self.sentence()], [self.sentence()], [self.sentence()]]
            ),
        )
        self.add(
            _Draft(
                key="many-attachments",
                thread="many-attachments",
                sender=morgan,
                to=[customer],
                subject="Schedules 1 to 13",
                when=when,
                text=self.body(
                    morgan, ["All thirteen schedules are attached in order."]
                ),
                attachments=many,
                tags=["many_attachments", "multipage_pdf"],
            )
        )

        # An attached email that carries its own attachment (a nested family).
        when = self.at(40)
        inner = _Draft(
            key="nested-inner",
            thread="nested-inner",
            sender=customer2,
            to=[riley],
            subject="Signed delivery note",
            when=self.at(38),
            text=self.body(customer2, ["The signed delivery note is attached."]),
            attachments=[
                _Attachment("Delivery_Note.pdf", "application/pdf",
                            _pdf("Delivery Note", [[self.sentence(), self.sentence()]])),
            ],
        )  # fmt: skip
        self.add(
            _Draft(
                key="nested-forward",
                thread="nested-forward",
                sender=riley,
                to=[morgan],
                subject="Fwd: Signed delivery note",
                when=when,
                text=self.body(
                    riley,
                    [f"Forwarding for the {keyword} file, with the note attached."],
                ),
                attachments=[
                    _Attachment(
                        "Signed delivery note.eml",
                        "message/rfc822",
                        _render(inner, self.seed),
                    )
                ],
                tags=["nested_family", "cross_custodian_duplicate"],
            )
        )

        # Counsel: a question (with a Bcc, so only the sender's copy has it) and the answer.
        question = self.add(
            _Draft(
                key="counsel-1",
                thread="counsel",
                sender=morgan,
                to=[lawyer],
                bcc=[paralegal],
                subject=f"Advice on {keyword} exclusivity",
                when=self.at(50),
                text=self.body(
                    morgan, ["Privileged and confidential: request for legal advice."]
                ),
                tags=["bcc", "privileged_domain"],
            )
        )
        self.reply(
            question,
            "counsel-2",
            lawyer,
            [morgan],
            self.at(52),
            cc=[riley],
            text=self.body(
                lawyer, ["Privileged and confidential attorney-client communication."]
            ),
            tags=["privileged_domain", "cross_custodian_duplicate"],
        )

        # Sensitive lines a reviewer will redact, in the body and in an attachment.
        self.add(
            _Draft(
                key="sensitive",
                thread="sensitive",
                sender=customer,
                to=[sam],
                subject="Refund details",
                when=self.at(60),
                text=self.body(
                    customer,
                    [self.account_line(), self.address_line(), self.birth_line()],
                ),
                attachments=[
                    _Attachment("refund_form.txt", "text/plain",
                                _crlf(f"Refund form\n{self.account_line()}\n{self.address_line()}\n")),
                ],
                tags=["sensitive_body", "sensitive_attachment"],
            )
        )  # fmt: skip

        # Unicode display name, subject (accents and CJK) and attachment name.
        zoe, mei = w.unicode_people
        self.add(
            _Draft(
                key="unicode",
                thread="unicode",
                sender=zoe,
                to=[riley],
                cc=[mei],
                subject=f"Résumé of the {keyword} déjà-vu — 契約書の確認",
                when=self.at(65),
                sender_zone=zoneinfo.ZoneInfo("Asia/Tokyo"),
                text=self.body(
                    zoe, ["Voilà: the naïve draft is attached. 契約書を添付します。"]
                ),
                attachments=[
                    self.attachment("pdf", "contrat_révisé", zoe.name, self.at(65))
                ],
                tags=["unicode_name", "unicode_subject"],
            )
        )

        self.add(
            _Draft(
                key="formula-subject",
                thread="formula-subject",
                sender=customer,
                to=[morgan],
                subject="=SUM(1+1)",
                when=self.at(80),
                text=self.body(
                    customer, ["Spreadsheet-looking subject line on purpose."]
                ),
                tags=["formula_subject"],
            )
        )
        self.add(
            _Draft(
                key="bad-date",
                thread="bad-date",
                sender=investor2,
                to=[riley],
                subject="Quarterly update",
                when=self.at(90),
                date_header="Mon, 99 Foo 999999999999 25:61:61 +9999",
                text=self.body(investor2, ["Our mail server stamps odd dates."]),
                tags=["bad_date"],
            )
        )
        self.add(
            _Draft(
                key="no-message-id",
                thread="no-message-id",
                sender=morgan,
                to=[sam],
                subject=f"{keyword} checklist",
                when=self.at(95),
                message_id=None,
                text=self.body(morgan, [f"The {keyword} checklist, as discussed."]),
                tags=["no_message_id", "cross_custodian_duplicate"],
            )
        )

        # Decoys: spam, and a relevant message dated before the window.
        subject, text = _SPAM[self.seed % len(_SPAM)]
        self.add(
            _Draft(
                key="decoy-spam",
                thread="decoy-spam",
                sender=Person("Offers Desk", "offers@deal-digest.example"),
                to=[morgan],
                subject=subject,
                when=self.at(100),
                text=text + "\n\nUnsubscribe at any time.",
                collect=False,
                tags=["decoy"],
            )
        )
        self.add(
            _Draft(
                key="outside-window",
                thread="outside-window",
                sender=investor,
                to=[riley],
                subject=f"Early thoughts on {keyword}",
                when=self.at(-45),
                text=self.body(
                    investor, [f"Before anything is agreed on {keyword}, a first look."]
                ),
                collect=False,
                tags=["decoy", "outside_window"],
            )
        )

    # filler -------------------------------------------------------------------------
    def filler(self, target: int) -> None:
        rng, w = self.rng, self.world
        number = 0
        while len(self.drafts) < target:
            number += 1
            remaining = target - len(self.drafts)
            if number % 9 == 0 or remaining == 1:
                subject, text = rng.choice(_SPAM)
                self.add(
                    _Draft(
                        key=f"t{number:03d}-m01",
                        thread=f"t{number:03d}",
                        sender=Person(
                            "Offers Desk",
                            f"news@{rng.choice(('promo-hub', 'deal-digest'))}.example",
                        ),
                        to=[w.custodians[rng.choice(CUSTODIANS)]],
                        subject=subject,
                        when=self.at(rng.randrange(_SPAN_DAYS)),
                        text=text,
                        collect=False,
                        tags=["decoy"],
                    )
                )
                continue
            length = 12 if number == 1 else rng.choice((2, 2, 3, 3, 4, 5, 6, 8, 10))
            self.thread(number, min(length, remaining))
            continue

    def thread(self, number: int, length: int) -> None:
        rng, w = self.rng, self.world
        pattern = rng.choice(("external", "external", "internal", "counsel"))
        owner = w.custodians[rng.choice(CUSTODIANS)]
        others = [p for p in w.custodians.values() if p != owner]
        if pattern == "external":
            people = [owner, rng.choice(w.investors + w.customers)]
        elif pattern == "counsel":
            people = [owner, rng.choice(w.lawyers)]
        else:  # internal: found by its keywords (every sentence names a brief term)
            people = [owner, rng.choice(others)]
        watcher = [rng.choice(others)] if rng.random() < 0.4 else []
        if length == 12:
            gaps = [168.0] * 11  # a week apart: 77 days, so it spans months
        else:
            gaps = [
                rng.choice((0.5, 2, 6, 20, 50, 120, 300, 600))
                for _ in range(length - 1)
            ]
        first_day = rng.uniform(0, _SPAN_DAYS - 2 - sum(gaps) / 24)
        subject = (
            rng.choice(w.terms).capitalize()
            + " "
            + rng.choice(("follow-up", "question", "next steps", "update"))
        )
        thread = f"t{number:03d}"
        tags = [LONG_THREAD] if length == 12 else []
        when = self.at(first_day)
        previous: _Draft | None = None
        for index in range(length):
            if index:
                when += datetime.timedelta(
                    hours=gaps[index - 1], minutes=rng.randrange(60)
                )
            sender = people[index % 2]
            recipients = [people[(index + 1) % 2]]
            fields: dict = {
                "cc": [p for p in watcher if p not in (sender, *recipients)]
            }
            extra = []
            if rng.random() < 0.12:
                extra.append(
                    rng.choice(
                        (self.account_line, self.address_line, self.birth_line)
                    )()
                )
            text = self.body(sender, extra)
            if rng.random() < 0.12:
                fields["html"] = "<p>" + text.replace("\n", "<br>") + "</p>"
                if rng.random() < 0.5:
                    fields["text"] = text  # multipart/alternative
            else:
                fields["text"] = text
            if rng.random() < 0.22:
                kinds = rng.sample(
                    ("pdf", "docx", "xlsx", "csv", "png", "txt"), rng.randrange(1, 3)
                )
                fields["attachments"] = [
                    self.attachment(
                        kind, f"Doc_{number:03d}_{index + 1}_{n + 1}", sender.name, when
                    )
                    for n, kind in enumerate(kinds)
                ]
            key = f"{thread}-m{index + 1:02d}"
            if previous is None:
                draft = _Draft(key=key, thread=thread, sender=sender, to=recipients,
                               subject=subject, when=when, tags=list(tags), **fields)  # fmt: skip
                previous = self.add(draft)
            else:
                previous = self.reply(
                    previous, key, sender, recipients, when, tags=list(tags), **fields
                )

    # output -------------------------------------------------------------------------
    def items(self) -> tuple[Item, ...]:
        out = []
        for draft in self.drafts:
            if draft.message_id == "":
                draft.message_id = self.mid(draft.key, draft.sender)
            raw = _render(draft, self.seed)
            parties = [draft.sender, *draft.to, *draft.cc, *draft.bcc]
            holders = tuple(
                c for c in CUSTODIANS if any(p.custodian == c for p in parties)
            )
            receipt = (
                int(draft.when.timestamp() * 1000)
                + int(_digest("ms", self.seed, draft.key)[:4], 16) % 9000
                + 1000
            )
            spam = "decoy" in draft.tags and "outside_window" not in draft.tags
            labels = {
                c: ["SENT"]
                if draft.sender.custodian == c
                else ["SPAM"]
                if spam
                else ["INBOX"]
                for c in holders
            }
            out.append(
                Item(
                    key=draft.key,
                    thread=draft.thread,
                    message_id=draft.message_id or "",
                    internal_ms=receipt,
                    raw=raw,
                    holders=holders,
                    gmail_ids={
                        c: _digest("gmail", self.seed, self.size, c, draft.key)[:16]
                        for c in holders
                    },
                    thread_ids={
                        c: _digest("thread", self.seed, self.size, c, draft.thread)[:16]
                        for c in holders
                    },
                    labels=labels,
                    collect=draft.collect,
                    attachments=tuple(a.filename for a in draft.attachments),
                    tags=tuple(draft.tags),
                )
            )
        return tuple(sorted(out, key=lambda item: (item.internal_ms, item.key)))


@functools.lru_cache(maxsize=8)
def _build(seed: int, size: str) -> tuple[Item, ...]:
    if size not in SIZES:
        raise ValueError(f"size must be one of {', '.join(SIZES)}")
    builder = _Builder(seed, size)
    builder.special()
    builder.filler(SIZES[size])
    return builder.items()


def corpus(seed: int, size: str) -> list[Item]:
    """Every unique message once, oldest first. Same (seed, size) => same bytes."""
    return list(_build(seed, size))


def _extension(filename: str) -> str:
    return filename.rsplit(".", 1)[-1].lower() if "." in filename else ""


def expected(seed: int, size: str) -> dict:
    """What a test can assert about ``corpus(seed, size)``."""
    items = _build(seed, size)
    collected = [i for i in items if i.collect]
    attachments = collections.Counter(
        _extension(name) for item in collected for name in item.attachments
    )
    special: dict[str, list[dict]] = {tag: [] for tag in (*SPECIAL_CASES, LONG_THREAD)}
    for item in items:
        for tag in item.tags:
            entry = {
                "key": item.key,
                "message_id": item.message_id,
                "gmail_ids": dict(item.gmail_ids),
            }
            if entry not in special[tag]:
                special[tag].append(entry)
    return {
        "messages": len(items),
        "collected": len(collected),
        "decoys": len(items) - len(collected),
        "copies": sum(len(i.holders) for i in items),
        "duplicates": sum(1 for i in collected if len(i.holders) > 1),
        "threads": len({i.thread for i in collected}),
        "per_custodian": {
            c: sum(1 for i in items if c in i.holders) for c in CUSTODIANS
        },
        "collected_per_custodian": {
            c: sum(1 for i in collected if c in i.holders) for c in CUSTODIANS
        },
        "attachments": dict(sorted(attachments.items())),
        "special": special,
    }


class SyntheticMailbox:
    """One custodian's view of the generated corpus (a ``gmail_client.Mailbox``)."""

    def __init__(self, custodian: str, seed: int = 7, size: str = "small") -> None:
        if custodian not in CUSTODIANS:
            raise ValueError(f"custodian must be one of {', '.join(CUSTODIANS)}")
        self._custodian = custodian
        self._seed = seed
        self._items = {
            item.gmail_ids[custodian]: item
            for item in _build(seed, size)
            if custodian in item.holders
        }

    def address(self) -> str:
        return _world(self._seed).custodians[self._custodian].address

    def search(self, query: str, limit: int) -> gmail_client.ListResult:
        """Gmail order (newest first), with the demo mailbox's search subset."""
        found = sorted(
            (
                (item.internal_ms, gmail_id)
                for gmail_id, item in self._items.items()
                if demo_mailbox._matches(query, item.raw, item.internal_ms)  # noqa: SLF001
            ),
            reverse=True,
        )
        return gmail_client.ListResult(
            ids=[gmail_id for _ms, gmail_id in found][:limit],
            history_id=f"synthetic-{self._seed}",
        )

    def fetch(self, gmail_id: str) -> gmail_client.RawMessage:
        item = self._items.get(gmail_id)
        if item is None:
            raise gmail_client.MessageUnavailable(
                f"No message {gmail_id} in this mailbox."
            )
        return gmail_client.RawMessage(
            gmail_id=gmail_id,
            thread_id=item.thread_ids[self._custodian],
            internal_ms=item.internal_ms,
            label_ids=list(item.labels[self._custodian]),
            raw=item.raw,
        )
