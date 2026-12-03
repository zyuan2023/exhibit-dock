"""The Production step: Bates-numbered images, load files and natives for a production.

The handoff folder (``export``) stays unstamped for counsel's own review. A production is
the opt-in step after privilege review, run only on documents decided Produce or Needs
redaction (never Privileged). It writes the volume a receiving party loads into its
review platform:

    <VOLUME>/
      DATA/<VOLUME>.dat            Concordance metadata, one row per produced document
      DATA/<VOLUME>.opt            Opticon image cross-reference, one row per page
      DATA/REDACTIONS.json         every redaction box: page, position, reason
      IMAGES/0001/<BATES>.tif|jpg  one image per page (1,000 per folder)
      TEXT/0001/<BEGBATES>.txt     the document's text; redacted text is never in it
      NATIVES/0001/<BEGBATES>.ext  natives of families with no redaction
      PDF/0001/<BEGBATES>.pdf      the stamped, searchable document
      Redaction_Log.xlsx           Bates page, reason and position per redaction
      AUDIT_TRAIL.jsonl            the matter's hash-chained audit entries
      MANIFEST.sha256              every file above
      VALIDATION.json              the independent checks (``verify_production``)
      PRODUCTION_LOG.json          settings, range, counts and the build time

* **Documents and families.** A review document (an email or a whole thread) is the
  parent; each attachment, in message order, is a child with its own Bates range.
  BEGATTACH/ENDATTACH span the family; PARENTBATES / ATTACHBATES link both ways.
* **Bates.** One number per page, contiguous across the volume, continuing after the
  matter's previous volume and never reused (``api`` checks the range against them).
  The label is stamped inside the bottom inch, bottom right; the designation bottom left.
* **Redactions are burned in** (``redaction.burn_in``): the page is rebuilt from a raster
  with the boxes painted solid, so nothing under a box survives in the page, its text,
  the TEXT file, the DAT row (a field holding redacted text reads ``[REDACTED]``) or a
  native: a family with any redaction produces no natives, since an email native
  carries its attachments.
* **Deterministic.** The same matter state and settings give byte-identical files, apart
  from PRODUCTION_LOG.json (build time) and AUDIT_TRAIL.jsonl (it grows with each build),
  so a production can be rebuilt and compared hash for hash.
"""

import dataclasses
import datetime
import hashlib
import io
import json
import pathlib
import re
import shutil
import zipfile

import openpyxl
from openpyxl import styles as xl_styles

from exhibit_dock.backend import documents as documents_module
from exhibit_dock.backend import export
from exhibit_dock.backend import imaging
from exhibit_dock.backend import loadfiles
from exhibit_dock.backend import redaction
from exhibit_dock.backend import render
from exhibit_dock.backend import verify_production

PREFIX_PATTERN = re.compile(r"[A-Z][A-Z0-9_-]{0,11}")
VOLUME_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,39}")
PER_FOLDER = 1000
MANIFEST = "MANIFEST.sha256"
VALIDATION = "VALIDATION.json"
LOG = "PRODUCTION_LOG.json"
AUDIT_TRAIL = "AUDIT_TRAIL.jsonl"
REDACTIONS = "DATA/REDACTIONS.json"
REDACTION_LOG = "Redaction_Log.xlsx"
# Files outside the manifest: written after it (the checks) or not content (the log).
UNMANIFESTED = (MANIFEST, VALIDATION, LOG)
REDACTED_VALUE = "[REDACTED]"
PRODUCIBLE = ("produce", "redact")
_ZIP_DATE = (1980, 1, 1, 0, 0, 0)
_FIXED_TIMES = re.compile(
    rb"(<dcterms:(?:created|modified)[^>]*)>[^<]*<(/dcterms:(?:created|modified))"
)


class ProductionError(ValueError):
    """The production cannot be built as asked; the message says what to fix."""


@dataclasses.dataclass(frozen=True)
class Settings:
    prefix: str
    start: int
    padding: int
    volume: str
    designation: str = ""

    def label(self, number: int) -> str:
        return f"{self.prefix}{number:0{self.padding}d}"


def check_settings(settings: Settings) -> None:
    if not PREFIX_PATTERN.fullmatch(settings.prefix):
        raise ProductionError(
            "The Bates prefix is 1 to 12 capital letters, digits, _ or -, starting with a letter."
        )
    if not VOLUME_PATTERN.fullmatch(settings.volume):
        raise ProductionError(
            "The volume name is letters, digits, _ or - (up to 40 characters)."
        )
    if not 1 <= settings.start < 10**settings.padding:
        raise ProductionError("The start number does not fit the number of digits.")
    if not 6 <= settings.padding <= 10:
        raise ProductionError("Bates numbers have 6 to 10 digits.")
    if len(settings.designation) > 60 or "\n" in settings.designation:
        raise ProductionError("The designation is one line of up to 60 characters.")


# -- parts ----------------------------------------------------------------------


@dataclasses.dataclass
class Native:
    data: bytes
    ext: str
    sha256: str  # taken at capture (emails) or at parse (attachments)


@dataclasses.dataclass
class Part:
    document: documents_module.Document
    index: int  # 0 = the email or thread, 1.. = attachments in order
    filename: str
    content_type: str
    doc_type: str
    pdf: bytes
    message: documents_module.Message  # the message the part belongs to
    natives: list[Native]
    note: str = ""

    @property
    def is_parent(self) -> bool:
        return self.index == 0


def family_parts(
    document: documents_module.Document, zone: str, read_native
) -> list[Part]:
    """The document as parts: the email or thread first, then each attachment.

    The same order and the same renderings the redaction editor shows, so a box drawn
    on part ``i`` page ``p`` lands on the same page here.
    """
    natives = []
    for message in document.messages:
        raw = read_native(message.native_path)
        if hashlib.sha256(raw).hexdigest() != message.sha256:
            raise export.IntegrityError(
                f"a message of {document.file_stem} does not match the hash "
                "recorded when it was collected"
            )
        natives.append(Native(raw, ".eml", message.sha256))
    parts = [
        Part(
            document=document,
            index=0,
            filename=f"{document.file_stem}.eml",
            content_type="message/rfc822",
            doc_type=documents_module.document_type(document),
            pdf=render.render_document(document, zone).pdf,
            message=document.first,
            natives=natives,
        )
    ]
    for message in document.messages:
        for attachment in message.parsed.attachments:
            rendered = render.render_attachment(
                attachment.filename, attachment.content_type, attachment.payload
            )
            parts.append(
                Part(
                    document=document,
                    index=len(parts),
                    filename=attachment.filename,
                    content_type=attachment.content_type,
                    doc_type=documents_module.attachment_type(attachment.content_type),
                    pdf=rendered.pdf,
                    message=message,
                    natives=[
                        Native(
                            attachment.payload,
                            export.file_extension(
                                attachment.filename, attachment.content_type
                            ),
                            attachment.sha256,
                        )
                    ],
                    note=rendered.note,
                )
            )
    return parts


def part_sha256(part: Part) -> str:
    """The identity of the rendering a redaction was drawn on."""
    return hashlib.sha256(part.pdf).hexdigest()


def boxes_for(stored: list[dict], part: Part) -> list[redaction.Box]:
    boxes = []
    for box in stored:
        if int(box["part"]) != part.index:
            continue
        drawn_on = box.get("render_sha256", "")
        if drawn_on and drawn_on != part_sha256(part):
            raise ProductionError(
                f"The redactions on {part.document.file_stem} were drawn on a different "
                "rendering of the page. Open the document and check them again."
            )
        boxes.append(
            redaction.Box(
                page=int(box["page"]),
                x0=float(box["x0"]),
                y0=float(box["y0"]),
                x1=float(box["x1"]),
                y1=float(box["y1"]),
                reason=str(box["reason"]),
            )
        )
    return boxes


# -- metadata -------------------------------------------------------------------


def _date_time(ms: int | None, zone: str) -> tuple[str, str]:
    if ms is None:
        return "", ""
    local = documents_module.local_time(ms, zone)
    return f"{local:%m/%d/%Y}", f"{local:%H:%M:%S}"


def _metadata(part: Part, zone: str, family_custodians: list[str]) -> dict[str, str]:
    message = part.message
    parsed = message.parsed
    sent = parsed.date_header_ms if parsed.date_header_ms is not None else None
    date_sent, time_sent = _date_time(sent, zone)
    date_rcvd, time_rcvd = _date_time(message.internal_ms, zone)
    row = {
        "DOCTYPE": part.doc_type,
        "CUSTODIAN": message.custodians[0] if message.custodians else "",
        "ALLCUSTODIANS": "; ".join(family_custodians),
        "DATESENT": date_sent,
        "TIMESENT": time_sent,
        "DATERCVD": date_rcvd,
        "TIMERCVD": time_rcvd,
        "TIMEZONE": zone,
        "MD5HASH": "; ".join(hashlib.md5(n.data).hexdigest() for n in part.natives),  # noqa: S324 (a load-file field, not security)
        "SHA256HASH": "; ".join(n.sha256 for n in part.natives),
    }
    if part.is_parent:
        row |= {
            "FROM": parsed.sender,
            "TO": parsed.to,
            "CC": parsed.cc,
            "BCC": parsed.bcc,
            "SUBJECT": parsed.subject,
            "MESSAGEID": "; ".join(m.parsed.message_id for m in part.document.messages),
            "MESSAGECOUNT": str(len(part.document.messages)),
            "FILEEXT": "eml",
        }
    else:
        row |= {
            "FILENAME": part.filename,
            "FILEEXT": part.natives[0].ext.lstrip("."),
        }
    return row


def _mask(row: dict[str, str], covered: list[str]) -> dict[str, str]:
    """Any metadata value holding redacted text reads [REDACTED]."""
    needles = [c.strip() for c in covered if len(c.strip()) >= 3]
    masked = dict(row)
    for field in ("FROM", "TO", "CC", "BCC", "SUBJECT", "FILENAME", "MESSAGEID"):
        value = masked.get(field, "")
        if value and any(n in value for n in needles):
            masked[field] = REDACTED_VALUE
    return masked


# -- building ---------------------------------------------------------------------


@dataclasses.dataclass
class _Built:
    part: Part
    begin: str
    end: str
    pages: int
    redacted_pages: int
    row: dict[str, str]


def _folder(index: int) -> str:
    return f"{index // PER_FOLDER + 1:04d}"


def _write(path: pathlib.Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    path.write_bytes(data)


def build(
    root: pathlib.Path,
    documents: list[documents_module.Document],
    settings: Settings,
    zone: str,
    read_native,
    stored_boxes: dict[str, list[dict]],
    audit_entries: list[dict],
) -> dict:
    """Write ``root/<volume>`` and return its summary. Nothing is left on failure."""
    check_settings(settings)
    chosen = [d for d in documents if d.decision in PRODUCIBLE]
    if not chosen:
        raise ProductionError(
            "Nothing is decided Produce or Needs redaction, so there is nothing to produce."
        )
    unboxed = [
        d.file_stem
        for d in chosen
        if d.decision == "redact" and not stored_boxes.get(d.id)
    ]
    if unboxed:
        raise ProductionError(
            "Draw the redactions before producing: "
            + ", ".join(unboxed[:5])
            + (f" and {len(unboxed) - 5} more" if len(unboxed) > 5 else "")
        )
    folder = root / settings.volume
    if folder.exists():
        raise ProductionError(f"A volume named {settings.volume} already exists.")
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    folder.mkdir(mode=0o700)
    try:
        return _build(
            folder, chosen, settings, zone, read_native, stored_boxes, audit_entries
        )
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise


def _build(
    folder: pathlib.Path,
    chosen: list[documents_module.Document],
    settings: Settings,
    zone: str,
    read_native,
    stored_boxes: dict[str, list[dict]],
    audit_entries: list[dict],
) -> dict:
    number = settings.start
    image_index = 0
    doc_index = 0
    built: list[_Built] = []
    opt_rows: list[loadfiles.OptRow] = []
    redaction_records: list[dict] = []
    leaks: list[str] = []
    for document in chosen:
        parts = family_parts(document, zone, read_native)
        stored = stored_boxes.get(document.id, [])
        family_redacted = bool(stored)
        family: list[_Built] = []
        for part in parts:
            boxes = boxes_for(stored, part)
            pdf = part.pdf
            covered: list[str] = []
            if boxes:
                burned = redaction.burn_in(pdf, boxes)
                problems = redaction.verify(burned.pdf, boxes)
                if problems:
                    raise ProductionError(
                        f"A redaction on {document.file_stem} did not hold: {problems[0]}"
                    )
                covered = redaction.text_under(pdf, boxes)
                pdf, page_text = burned.pdf, burned.page_text
            else:
                page_text = imaging.page_text(pdf)
            pages = len(imaging.page_sizes(pdf))
            labels = [settings.label(number + i) for i in range(pages)]
            stamped = imaging.stamp(pdf, labels, settings.designation)
            images = imaging.page_images(stamped)
            if len(images) != pages:
                raise ProductionError(
                    f"{document.file_stem}: {len(images)} images for {pages} pages"
                )
            begin, end = labels[0], labels[-1]
            for page, (label, image) in enumerate(zip(labels, images, strict=True)):
                image_path = ("IMAGES", _folder(image_index), f"{label}.{image.ext}")
                _write(folder.joinpath(*image_path), image.data)
                opt_rows.append(
                    loadfiles.OptRow(
                        key=label,
                        volume=settings.volume,
                        path=loadfiles.windows_path(*image_path),
                        doc_break=page == 0,
                        pages=pages if page == 0 else 0,
                    )
                )
                image_index += 1
            sub = _folder(doc_index)
            doc_index += 1
            text = "\f".join(page_text)
            for needle in (c.strip() for c in covered if len(c.strip()) >= 3):
                if needle in text:
                    leaks.append(f"{begin}: redacted text found in the TEXT file")
            text_path = ("TEXT", sub, f"{begin}.txt")
            _write(folder.joinpath(*text_path), text.encode("utf-8"))
            _write(folder / "PDF" / sub / f"{begin}.pdf", stamped)
            native_link = ""
            if not family_redacted and len(part.natives) == 1:
                native = part.natives[0]
                native_path = ("NATIVES", sub, f"{begin}{native.ext}")
                _write(folder.joinpath(*native_path), native.data)
                native_link = loadfiles.windows_path(*native_path)
            row = _metadata(part, zone, document.custodians)
            row |= {
                "BEGBATES": begin,
                "ENDBATES": end,
                "PAGECOUNT": str(pages),
                "PRODVOL": settings.volume,
                "REDACTED": "Y" if boxes else "N",
                "CONFIDENTIALITY": settings.designation,
                "NATIVELINK": native_link,
                "TEXTLINK": loadfiles.windows_path(*text_path),
            }
            if boxes:
                row = _mask(row, covered)
                for box, under in zip(boxes, covered, strict=True):
                    redaction_records.append(
                        {
                            "document": begin,
                            "bates_page": labels[box.page],
                            "page": box.page,
                            "x0": box.x0,
                            "y0": box.y0,
                            "x1": box.x1,
                            "y1": box.y1,
                            "reason": box.reason,
                            "characters": len(under),
                        }
                    )
            family.append(
                _Built(part, begin, end, pages, len({b.page for b in boxes}), row)
            )
            number += pages
        # Family fields: the parent's range to the last child's, linked both ways.
        parent = family[0]
        children = family[1:]
        for item in family:
            item.row["BEGATTACH"] = parent.begin
            item.row["ENDATTACH"] = family[-1].end
            item.row["ATTACHCOUNT"] = str(len(children)) if item is parent else ""
            item.row["PARENTBATES"] = "" if item is parent else parent.begin
            item.row["ATTACHBATES"] = (
                "; ".join(c.begin for c in children) if item is parent else ""
            )
        built.extend(family)

    if leaks:
        raise ProductionError("Redacted text would be produced: " + "; ".join(leaks))

    dat = loadfiles.dat([b.row for b in built])
    _write(folder / "DATA" / f"{settings.volume}.dat", dat.data)
    _write(folder / "DATA" / f"{settings.volume}.opt", loadfiles.opt(opt_rows))
    _write(folder / REDACTIONS, _json(redaction_records))
    _write(folder / REDACTION_LOG, _redaction_log(redaction_records))
    _write(
        folder / AUDIT_TRAIL,
        "".join(
            json.dumps(entry, sort_keys=True, ensure_ascii=False) + "\n"
            for entry in audit_entries
        ).encode("utf-8"),
    )
    write_manifest(folder)

    checks = verify_production.verify(folder)
    _write(folder / VALIDATION, _json([dataclasses.asdict(c) for c in checks]))
    end_number = number - 1
    summary = {
        "volume": settings.volume,
        "prefix": settings.prefix,
        "begin_bates": settings.label(settings.start),
        "end_bates": settings.label(end_number),
        "begin_number": settings.start,
        "end_number": end_number,
        "padding": settings.padding,
        "designation": settings.designation,
        "documents": len(built),
        "families": len(chosen),
        "pages": end_number - settings.start + 1,
        "redacted_pages": sum(b.redacted_pages for b in built),
        "natives": sum(1 for b in built if b.row["NATIVELINK"]),
        "dat_values_replaced": dat.replaced,
        "manifest_sha256": hashlib.sha256((folder / MANIFEST).read_bytes()).hexdigest(),
        "checks": [dataclasses.asdict(c) for c in checks],
    }
    _write(
        folder / LOG,
        _json(
            summary
            | {"built_at": datetime.datetime.now(datetime.timezone.utc).isoformat()}
        ),
    )
    return summary


def _json(value: object) -> bytes:
    return (
        json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    ).encode("utf-8")


def _redaction_log(records: list[dict]) -> bytes:
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Redactions"
    export.append_row(
        sheet, ["Document (BEGBATES)", "Bates page", "Reason", "Position (points)"]
    )
    for r in records:
        export.append_row(
            sheet,
            [
                r["document"],
                r["bates_page"],
                r["reason"],
                f"x {r['x0']:.0f}-{r['x1']:.0f}, y {r['y0']:.0f}-{r['y1']:.0f}",
            ],
        )
    for cell in sheet[1]:
        cell.font = xl_styles.Font(bold=True)
    for column, width in zip("ABCD", (24, 18, 34, 30), strict=True):
        sheet.column_dimensions[column].width = width
    buffer = io.BytesIO()
    book.save(buffer)
    return _fixed_zip(buffer.getvalue())


def _fixed_zip(data: bytes) -> bytes:
    """An OOXML file rewritten with fixed member dates, so it is byte-stable."""
    source = zipfile.ZipFile(io.BytesIO(data))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as target:
        for info in source.infolist():
            fixed = zipfile.ZipInfo(info.filename, date_time=_ZIP_DATE)
            fixed.compress_type = zipfile.ZIP_DEFLATED
            fixed.external_attr = 0o644 << 16
            content = source.read(info.filename)
            if info.filename == "docProps/core.xml":
                # openpyxl stamps the save time into the document properties.
                content = _FIXED_TIMES.sub(rb"\1>2000-01-01T00:00:00Z<\2", content)
            target.writestr(fixed, content)
    return out.getvalue()


def manifest_lines(folder: pathlib.Path) -> list[str]:
    return [
        f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.relative_to(folder).as_posix()}"
        for path in sorted(p for p in folder.rglob("*") if p.is_file())
        if path.relative_to(folder).as_posix() not in UNMANIFESTED
    ]


def write_manifest(folder: pathlib.Path) -> None:
    _write(folder / MANIFEST, ("\n".join(manifest_lines(folder)) + "\n").encode())


def archive(folder: pathlib.Path) -> bytes:
    """The volume as a zip with fixed member dates (byte-stable for the same files)."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as zipped:
        for path in sorted(p for p in folder.rglob("*") if p.is_file()):
            info = zipfile.ZipInfo(
                f"{folder.name}/{path.relative_to(folder).as_posix()}",
                date_time=_ZIP_DATE,
            )
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            zipped.writestr(info, path.read_bytes())
    return out.getvalue()
