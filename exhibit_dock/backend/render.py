"""Bates-ready PDFs: full pages, text-searchable, Letter size, clear bottom margin.

* An email or thread renders every message in full: the complete header block
  (full addresses, the Date header as sent, Gmail's receipt time with zone,
  Message-ID) and the whole body. Nothing is cropped, highlighted or annotated.
* Nothing is drawn in the bottom 1 inch of any page we render, so the firm's
  software can stamp Bates numbers (bottom right) and designations (bottom left).
* A PDF attachment is passed through byte for byte. Images and text files get a
  page each; office files are converted with LibreOffice when it is installed,
  and otherwise listed as needing conversion (the native is always kept).
"""

import dataclasses
import io
import os
import shutil
import subprocess
import tempfile
import pathlib
from xml.sax import saxutils

import pypdf
from PIL import Image
from reportlab.lib import colors
from reportlab.lib import pagesizes
from reportlab.lib import styles
from reportlab.lib import units
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase import ttfonts
from reportlab.platypus import doctemplate
from reportlab.platypus import flowables
from reportlab.platypus import paragraph
from reportlab.platypus import tables

from exhibit_dock.backend import config
from exhibit_dock.backend import documents as documents_module
from exhibit_dock.backend import mime_parse

PAGE = pagesizes.LETTER
# Only neutral greys on rendered emails: a production images a page without colour as
# black-and-white G4 TIFF (``imaging.page_images``); a tinted rule would make every
# email page a colour JPEG.
SIDE_MARGIN = 0.75 * units.inch
TOP_MARGIN = 0.75 * units.inch
BOTTOM_CLEAR = 1.0 * units.inch  # reserved for the firm's Bates stamp and designation
_OFFICE_TYPES = (
    "msword",
    "officedocument",
    "ms-excel",
    "ms-powerpoint",
    "opendocument",
    "rtf",
)


@dataclasses.dataclass(frozen=True)
class Rendered:
    pdf: bytes
    pages: int
    searchable: bool
    note: str = ""


@dataclasses.dataclass(frozen=True)
class _Fonts:
    regular: str
    bold: str
    mono: str
    unicode: bool


_fonts: _Fonts | None = None


def fonts() -> _Fonts:
    global _fonts
    if _fonts is not None:
        return _fonts
    for folder in config.pdf_font_dirs():
        regular, bold, mono = (
            folder / n
            for n in (
                "NotoSans-Regular.ttf",
                "NotoSans-Bold.ttf",
                "NotoSansMono-Regular.ttf",
            )
        )
        if regular.exists() and bold.exists() and mono.exists():
            pdfmetrics.registerFont(ttfonts.TTFont("ExhibitSans", str(regular)))
            pdfmetrics.registerFont(ttfonts.TTFont("ExhibitSans-Bold", str(bold)))
            pdfmetrics.registerFont(ttfonts.TTFont("ExhibitMono", str(mono)))
            _fonts = _Fonts(
                "ExhibitSans", "ExhibitSans-Bold", "ExhibitMono", unicode=True
            )
            return _fonts
    _fonts = _Fonts("Helvetica", "Helvetica-Bold", "Courier", unicode=False)
    return _fonts


def _safe(text: str) -> str:
    if fonts().unicode:
        return text
    return text.encode("latin-1", errors="replace").decode("latin-1")


def _esc(text: str) -> str:
    return saxutils.escape(_safe(text))


def _styles() -> dict[str, styles.ParagraphStyle]:
    f = fonts()
    return {
        "title": styles.ParagraphStyle(
            "title", fontName=f.bold, fontSize=12, leading=15, spaceAfter=6
        ),
        "label": styles.ParagraphStyle(
            "label", fontName=f.bold, fontSize=9, leading=12
        ),
        "value": styles.ParagraphStyle(
            "value", fontName=f.regular, fontSize=9, leading=12
        ),
        "mono": styles.ParagraphStyle("mono", fontName=f.mono, fontSize=8, leading=11),
        "body": styles.ParagraphStyle(
            "body", fontName=f.regular, fontSize=10, leading=14, spaceAfter=4
        ),
        "small": styles.ParagraphStyle(
            "small",
            fontName=f.regular,
            fontSize=8,
            leading=11,
            textColor=colors.HexColor("#555555"),
        ),
    }


def _doc(buffer: io.BytesIO, title: str) -> doctemplate.SimpleDocTemplate:
    return doctemplate.SimpleDocTemplate(
        buffer,
        pagesize=PAGE,
        leftMargin=SIDE_MARGIN,
        rightMargin=SIDE_MARGIN,
        topMargin=TOP_MARGIN,
        bottomMargin=BOTTOM_CLEAR,
        title=_safe(title),
        invariant=1,
    )


def _body_paragraphs(
    text: str, style: styles.ParagraphStyle
) -> list[flowables.Flowable]:
    out: list[flowables.Flowable] = []
    for block in text.split("\n\n"):
        lines = [_esc(line) for line in block.split("\n")]
        out.append(paragraph.Paragraph("<br/>".join(lines) or "&nbsp;", style))
    return out


def _human_size(size: int) -> str:
    for unit in ("bytes", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size} {unit}" if unit == "bytes" else f"{size:.1f} {unit}"
        size /= 1024  # type: ignore[assignment]
    return str(size)


def _header_table(
    message: documents_module.Message, zone: str, st: dict
) -> tables.Table:
    parsed = message.parsed
    rows = [
        ("From", parsed.sender),
        ("To", parsed.to),
        ("Cc", parsed.cc),
        ("Bcc", parsed.bcc),
        ("Subject", parsed.subject or "(no subject)"),
        ("Date (as sent)", parsed.date_header or "(no Date header)"),
    ]
    if parsed.date_header_ms is not None:
        rows.append(
            (
                "Sent, in matter time",
                documents_module.full_timestamp(parsed.date_header_ms, zone),
            )
        )
    rows.append(
        (
            "Received by Gmail",
            documents_module.full_timestamp(message.internal_ms, zone),
        )
    )
    rows.append(("Message-ID", parsed.message_id or "(none)"))
    if parsed.attachments:
        rows.append(
            (
                "Attachments",
                "\n".join(
                    f"{a.filename} ({a.content_type}, {_human_size(a.size)})"
                    for a in parsed.attachments
                ),
            )
        )
    data = [
        [
            paragraph.Paragraph(_esc(k), st["label"]),
            paragraph.Paragraph(_esc(v).replace("\n", "<br/>"), st["value"]),
        ]
        for k, v in rows
        if v
    ]
    table = tables.Table(
        data,
        colWidths=[1.45 * units.inch, PAGE[0] - 2 * SIDE_MARGIN - 1.45 * units.inch],
    )
    table.setStyle(
        tables.TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LINEBELOW", (0, -1), (-1, -1), 0.6, colors.HexColor("#222222")),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
                ("TOPPADDING", (0, 0), (-1, -1), 2),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
            ]
        )
    )
    return table


def _page_count(pdf: bytes) -> int:
    return len(pypdf.PdfReader(io.BytesIO(pdf)).pages)


def lowest_text_heights(pdf: bytes) -> list[float]:
    """Per page, the height above the bottom edge of the lowest drawn text (points).

    The text matrix is combined with the current transformation matrix, so text
    placed inside translated blocks (tables, frames) is measured where it lands.
    """
    lows: list[float] = []
    for page in pypdf.PdfReader(io.BytesIO(pdf)).pages:
        bottom = float(page.mediabox.bottom)
        found: list[float] = []

        def visit(text, cm, tm, _font, _size, found=found):  # noqa: ANN001
            if text.strip():
                found.append(tm[4] * cm[1] + tm[5] * cm[3] + cm[5] - bottom)

        page.extract_text(visitor_text=visit)
        lows.append(min(found) if found else float("inf"))
    return lows


def is_searchable(pdf: bytes) -> bool:
    """Every page carries extractable text (not an image-only scan)."""
    reader = pypdf.PdfReader(io.BytesIO(pdf))
    return all((page.extract_text() or "").strip() for page in reader.pages)


def render_document(document: documents_module.Document, zone: str) -> Rendered:
    st = _styles()
    buffer = io.BytesIO()
    story: list[flowables.Flowable] = []
    for index, message in enumerate(document.messages):
        if index:
            story.append(flowables.Spacer(1, 10))
            story.append(
                flowables.HRFlowable(
                    width="100%", thickness=1.2, color=colors.HexColor("#333333")
                )
            )
            story.append(flowables.Spacer(1, 8))
        if len(document.messages) > 1:
            story.append(
                paragraph.Paragraph(
                    f"Message {index + 1} of {len(document.messages)}", st["small"]
                )
            )
        story.append(
            paragraph.Paragraph(
                _esc(message.parsed.subject or "(no subject)"), st["title"]
            )
        )
        story.append(_header_table(message, zone, st))
        story.append(flowables.Spacer(1, 8))
        if message.parsed.body_was_html:
            story.append(
                paragraph.Paragraph(
                    "This message was sent as HTML; its text is shown. Remote images were not loaded.",
                    st["small"],
                )
            )
        story.extend(
            _body_paragraphs(message.parsed.body_text or "(empty body)", st["body"])
        )
    _doc(buffer, document.file_stem).build(story)
    pdf = buffer.getvalue()
    return Rendered(pdf=pdf, pages=_page_count(pdf), searchable=True)


def _image_page(payload: bytes, title: str) -> bytes:
    buffer = io.BytesIO()
    image = ImageReader(io.BytesIO(payload))
    width, height = image.getSize()
    box_w, box_h = PAGE[0] - 2 * SIDE_MARGIN, PAGE[1] - TOP_MARGIN - BOTTOM_CLEAR
    scale = min(box_w / width, box_h / height, 1.0)
    doc = _doc(buffer, title)
    doc.build(
        [
            flowables.Image(
                io.BytesIO(payload), width=width * scale, height=height * scale
            )
        ]
    )
    return buffer.getvalue()


def _text_pages(payload: bytes, title: str) -> bytes:
    st = _styles()
    text = payload.decode("utf-8", errors="replace")
    buffer = io.BytesIO()
    _doc(buffer, title).build(
        [
            paragraph.Paragraph(_esc(line) or "&nbsp;", st["mono"])
            for line in text.splitlines()
        ]
        or [flowables.Spacer(1, 1)]
    )
    return buffer.getvalue()


def _placeholder(filename: str, content_type: str, reason: str) -> bytes:
    st = _styles()
    buffer = io.BytesIO()
    _doc(buffer, filename).build(
        [
            paragraph.Paragraph(_esc(filename), st["title"]),
            paragraph.Paragraph(_esc(f"File type: {content_type}"), st["value"]),
            flowables.Spacer(1, 6),
            paragraph.Paragraph(_esc(reason), st["body"]),
        ]
    )
    return buffer.getvalue()


# A fresh LibreOffice profile per conversion: macros off, links and remote content
# never updated, so a hostile attachment cannot run code or reach the network
# through the converter, and conversions never share state.
_OFFICE_PROFILE = """<?xml version="1.0" encoding="UTF-8"?>
<oor:items xmlns:oor="http://openoffice.org/2001/registry" xmlns:xs="http://www.w3.org/2001/XMLSchema" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
<item oor:path="/org.openoffice.Office.Common/Security/Scripting"><prop oor:name="MacroSecurityLevel" oor:op="fuse"><value>3</value></prop></item>
<item oor:path="/org.openoffice.Office.Common/Security/Scripting"><prop oor:name="DisableMacrosExecution" oor:op="fuse"><value>true</value></prop></item>
<item oor:path="/org.openoffice.Office.Common/Security"><prop oor:name="BlockUntrustedRefererLinks" oor:op="fuse"><value>true</value></prop></item>
<item oor:path="/org.openoffice.Office.Writer/Content/Update"><prop oor:name="Link" oor:op="fuse"><value>1</value></prop></item>
<item oor:path="/org.openoffice.Office.Calc/Content/Update"><prop oor:name="Link" oor:op="fuse"><value>1</value></prop></item>
<item oor:path="/org.openoffice.Office.Impress/Content/Update"><prop oor:name="Link" oor:op="fuse"><value>1</value></prop></item>
<item oor:path="/org.openoffice.Office.Common/Misc"><prop oor:name="UseOpenCL" oor:op="fuse"><value>false</value></prop></item>
</oor:items>
"""
_OFFICE_TIMEOUT = 180


def _office_argv(binary: str, work: pathlib.Path, source: pathlib.Path) -> list[str]:
    profile = work / "profile"
    (profile / "user").mkdir(parents=True)
    (profile / "user" / "registrymodifications.xcu").write_text(_OFFICE_PROFILE)
    argv = [
        binary,
        f"-env:UserInstallation={profile.as_uri()}",
        "--headless",
        "--norestore",
        "--nolockcheck",
        "--convert-to",
        "pdf",
        "--outdir",
        str(work / "out"),
        str(source),
    ]
    # No network for the converter where the kernel lets us drop it.
    sandbox = shutil.which("unshare")
    if sandbox and _can_drop_network(sandbox):
        argv = [sandbox, "--user", "--map-root-user", "--net", *argv]
    return argv


_net_drop: bool | None = None


def _can_drop_network(sandbox: str) -> bool:
    global _net_drop
    if _net_drop is None:
        try:
            probe = subprocess.run(  # noqa: S603 (fixed argv)
                [sandbox, "--user", "--map-root-user", "--net", "true"],
                capture_output=True,
                timeout=10,
                check=False,
            )
            _net_drop = probe.returncode == 0
        except (OSError, subprocess.SubprocessError):
            _net_drop = False
    return _net_drop


def _office_to_pdf(payload: bytes, filename: str) -> bytes | None:
    """The attachment as PDF, or None when LibreOffice is missing, fails, or hangs."""
    binary = shutil.which("soffice") or shutil.which("libreoffice")
    if not binary:
        return None
    with tempfile.TemporaryDirectory() as folder:
        work = pathlib.Path(folder)
        source = work / ("input" + pathlib.PurePath(filename).suffix[:10])
        source.write_bytes(payload)
        env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": str(work),
            "TMPDIR": str(work),
            "LANG": "C.UTF-8",
        }
        try:
            result = subprocess.run(  # noqa: S603 (fixed argv, our own temp files)
                _office_argv(binary, work, source),
                capture_output=True,
                timeout=_OFFICE_TIMEOUT,
                check=False,
                env=env,
                cwd=work,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        target = work / "out" / (source.stem + ".pdf")
        if result.returncode != 0 or not target.is_file():
            return None
        return target.read_bytes()


def _attached_email_text(payload: bytes) -> str:
    parsed = mime_parse.parse(payload)
    head = [
        f"{label}: {value}"
        for label, value in (
            ("From", parsed.sender),
            ("To", parsed.to),
            ("Cc", parsed.cc),
            ("Subject", parsed.subject),
            ("Date", parsed.date_header),
            ("Message-ID", parsed.message_id),
        )
        if value
    ]
    names = [a.filename for a in parsed.attachments]
    if names:
        head.append("Attachments: " + ", ".join(names))
    return "\n".join(head) + "\n\n" + parsed.body_text


def render_attachment(filename: str, content_type: str, payload: bytes) -> Rendered:
    """One attachment as PDF. Never raises: an attachment that cannot be rendered
    (damaged, hostile, a decompression bomb, a converter crash or hang) becomes a
    placeholder page, and its native is still in the master natives folder."""
    try:
        return _render_attachment(filename, content_type, payload)
    except Exception:  # noqa: BLE001 (hostile input: any failure becomes the placeholder)
        pdf = _placeholder(
            filename,
            content_type,
            "This file could not be rendered. The original file is in the master natives folder.",
        )
        return Rendered(
            pdf, _page_count(pdf), True, "Unreadable file: see the native file"
        )


def _render_attachment(filename: str, content_type: str, payload: bytes) -> Rendered:
    if content_type == "message/rfc822":
        pdf = _text_pages(_attached_email_text(payload).encode("utf-8"), filename)
        return Rendered(pdf, _page_count(pdf), True)
    if content_type == "application/pdf" or filename.lower().endswith(".pdf"):
        try:
            pages = _page_count(payload)
        except pypdf.errors.PdfReadError:
            pdf = _placeholder(
                filename,
                content_type,
                "This PDF could not be opened. The original file is in the master natives folder.",
            )
            return Rendered(
                pdf, _page_count(pdf), True, "Damaged PDF: see the native file"
            )
        searchable = is_searchable(payload)
        return Rendered(
            payload,
            pages,
            searchable,
            "" if searchable else "Not text-searchable: needs OCR",
        )
    if content_type.startswith("image/"):
        try:
            pdf = _image_page(payload, filename)
        except (OSError, ValueError, Image.DecompressionBombError):
            pdf = _placeholder(
                filename,
                content_type,
                "This image could not be read. The original file is in the master natives folder.",
            )
            return Rendered(
                pdf, _page_count(pdf), True, "Unreadable image: see the native file"
            )
        return Rendered(pdf, _page_count(pdf), False, "Image: not text-searchable")
    if content_type.startswith("text/") or content_type in (
        "application/json",
        "application/xml",
    ):
        pdf = _text_pages(payload, filename)
        return Rendered(pdf, _page_count(pdf), True)
    if any(marker in content_type for marker in _OFFICE_TYPES):
        converted = _office_to_pdf(payload, filename)
        if converted:
            return Rendered(converted, _page_count(converted), is_searchable(converted))
    pdf = _placeholder(
        filename,
        content_type,
        "This file has no PDF form yet. The original is in the master natives folder; "
        "convert it (or produce it natively) before stamping.",
    )
    return Rendered(
        pdf, _page_count(pdf), True, "Needs conversion: produce natively or convert"
    )
