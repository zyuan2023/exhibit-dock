"""The handoff folder for counsel, and the privileged set kept apart from it.

No Bates numbers are applied here.

    <export>/                           the handoff: safe to pass to a production team
      01_MASTER_NATIVES_DO_NOT_TOUCH/   exact natives (.eml, original attachments), read-only
      02_BATES_READY_PDFs/              one PDF per document, chronological file names;
                                        each attachment right after its parent (_att01, _att02)
      Exhibit_Index.xlsx                Filename | Date | Document Type | Relevance / Privilege Flag
                                        (+ Detail, Review notes and Checks sheets)
      HASHES.sha256                     every file in the handoff
      COLLECTION_LOG.json               the searches, their counts, accounts and run times

    <export>_PRIVILEGED/                a separate set, downloaded on its own and only on request
      03_DO_NOT_PRODUCE_PRIVILEGED/     privileged documents (PDFs + natives/)
      Privilege_Log.xlsx                the same sheets, for the privileged documents only
      HASHES.sha256

Only documents marked Produce or Needs redaction go to 02; Privileged goes to the
separate set; Not relevant, Unsure and unreviewed documents are left out (the checks
report how many are still unreviewed). Nothing of a privileged document (its name,
sender, subject, quotes or notes) is written into the handoff: the handoff index says
only how many were held back.

Every spreadsheet cell holding text is stored as text (``_append``): sender-controlled
text that starts like a formula is never evaluated by the reader's Excel.
"""

import dataclasses
import datetime
import hashlib
import io
import json
import os
import pathlib
import re
import shutil
import zipfile

import openpyxl
import pypdf
from openpyxl import styles as xl_styles

from exhibit_dock.backend import brief as brief_module
from exhibit_dock.backend import documents as documents_module
from exhibit_dock.backend import mime_parse
from exhibit_dock.backend import render

NATIVES = "01_MASTER_NATIVES_DO_NOT_TOUCH"
READY = "02_BATES_READY_PDFs"
PRIVILEGED = "03_DO_NOT_PRODUCE_PRIVILEGED"
INDEX = "Exhibit_Index.xlsx"
PRIVILEGE_LOG = "Privilege_Log.xlsx"
PRIVILEGED_SUFFIX = "_PRIVILEGED"
_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")
BOTTOM_BAND_POINTS = 54.0  # text this close to the bottom edge may collide with a stamp


@dataclasses.dataclass
class Entry:
    filename: str
    folder: str
    date: str
    doc_type: str
    flag: str
    detail: dict
    pdf_bytes: bytes = b""
    pages: int = 0
    searchable: bool = True
    note: str = ""
    passthrough: bool = False


@dataclasses.dataclass
class Check:
    name: str
    passed: bool
    detail: str


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _flag(document: documents_module.Document) -> str:
    issues = sorted({h.label for h in document.hints if h.kind == "issue"})
    if document.decision == "privileged":
        return "Privileged: withheld, do not produce"
    parts = ["Relevant"]
    if issues:
        parts.append("issues: " + ", ".join(issues))
    if document.decision == "redact":
        parts.append(
            "needs redaction by counsel"
            + (f" ({document.note})" if document.note else "")
        )
    return "; ".join(parts)


def _date(document: documents_module.Document, zone: str) -> str:
    first = documents_module.local_time(document.first.internal_ms, zone)
    last = documents_module.local_time(document.messages[-1].internal_ms, zone)
    text = f"{first:%Y-%m-%d %H:%M} {first:%Z}"
    if last.date() != first.date():
        text += f" to {last:%Y-%m-%d %H:%M} {last:%Z}"
    return text


def _ext(filename: str, content_type: str) -> str:
    suffix = pathlib.PurePath(filename).suffix.lower()
    if re.fullmatch(r"\.[a-z0-9]{1,8}", suffix):
        return suffix
    return ".bin" if "/" not in content_type else "." + content_type.split("/")[1][:8]


def file_extension(filename: str, content_type: str) -> str:
    """The native's extension: its own when sane, else one from its content type."""
    return _ext(filename, content_type)


def _write(path: pathlib.Path, data: bytes, read_only: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    path.write_bytes(data)
    if read_only:
        os.chmod(path, 0o444)


Native = tuple[str, bytes, str]  # file name, bytes, the SHA-256 taken at capture


def _entries(
    document: documents_module.Document, zone: str, read_native
) -> tuple[list[Entry], list[Native]]:
    """The PDFs for one document (parent then attachments) and its natives."""
    folder = PRIVILEGED if document.decision == "privileged" else READY
    rendered = render.render_document(document, zone)
    flag = _flag(document)
    parent = Entry(
        filename=f"{document.file_stem}.pdf",
        folder=folder,
        date=_date(document, zone),
        doc_type=documents_module.document_type(document),
        flag=flag,
        pdf_bytes=rendered.pdf,
        pages=rendered.pages,
        searchable=rendered.searchable,
        detail={
            "from": document.first.parsed.sender,
            "subject": document.first.parsed.subject,
            "custodians": ", ".join(document.custodians),
            "message_ids": " ".join(m.parsed.message_id for m in document.messages),
            "received": "; ".join(
                documents_module.full_timestamp(m.internal_ms, zone)
                for m in document.messages
            ),
            "native_sha256": " ".join(m.sha256 for m in document.messages),
            "messages": len(document.messages),
        },
    )
    out = [parent]
    natives: list[Native] = []
    for position, message in enumerate(document.messages, start=1):
        raw = read_native(message.native_path)
        name = (
            f"{document.file_stem}.eml"
            if len(document.messages) == 1
            else f"{document.file_stem}_msg{position}.eml"
        )
        natives.append((name, raw, message.sha256))
    index = 0
    total = document.attachment_count
    for message in document.messages:
        for attachment in message.parsed.attachments:
            index += 1
            stem = documents_module.attachment_stem(
                document.file_stem, index, attachment.filename, total
            )
            result = render.render_attachment(
                attachment.filename, attachment.content_type, attachment.payload
            )
            natives.append(
                (
                    stem + _ext(attachment.filename, attachment.content_type),
                    attachment.payload,
                    attachment.sha256,
                )
            )
            out.append(
                Entry(
                    filename=f"{stem}.pdf",
                    folder=folder,
                    date=parent.date,
                    doc_type=documents_module.attachment_type(attachment.content_type),
                    flag=f"{flag}; attachment to {parent.filename}",
                    pdf_bytes=result.pdf,
                    pages=result.pages,
                    searchable=result.searchable,
                    note=result.note,
                    passthrough=result.pdf is attachment.payload,
                    detail={
                        "from": message.parsed.sender,
                        "subject": attachment.filename,
                        "custodians": ", ".join(message.custodians),
                        "message_ids": message.parsed.message_id,
                        "received": documents_module.full_timestamp(
                            message.internal_ms, zone
                        ),
                        "native_sha256": attachment.sha256,
                        "messages": 0,
                    },
                )
            )
    return out, natives


def _squash(text: str) -> str:
    return re.sub(r"\s+", "", text)


def _bottom_text(pdf: bytes) -> bool:
    """True when any page has text inside the bottom stamp band."""
    return any(low < BOTTOM_BAND_POINTS for low in render.lowest_text_heights(pdf))


def _has_annotations(pdf: bytes) -> bool:
    reader = pypdf.PdfReader(io.BytesIO(pdf))
    return any(page.get("/Annots") for page in reader.pages)


def checks(
    entries: list[Entry],
    documents: list[documents_module.Document],
    all_documents: list[documents_module.Document],
    zone: str,
) -> list[Check]:
    results: list[Check] = []

    missing: list[str] = []
    for document in documents:
        entry = next(e for e in entries if e.filename == f"{document.file_stem}.pdf")
        text = _squash(
            "".join(
                p.extract_text() or ""
                for p in pypdf.PdfReader(io.BytesIO(entry.pdf_bytes)).pages
            )
        )
        for message in document.messages:
            needed = [
                "ReceivedbyGmail",
                *mime_parse.addresses(message.parsed.sender),
                f"{documents_module.local_time(message.internal_ms, zone):%Y-%m-%d%H:%M:%S}",
            ]
            if not all(_squash(n) in text for n in needed):
                missing.append(entry.filename)
                break
    results.append(
        Check(
            "Timestamps visible",
            not missing,
            "Every email shows its full date, exact time with time zone, and full addresses."
            if not missing
            else "Missing on: " + ", ".join(missing),
        )
    )

    seen: dict[str, str] = {}
    dupes = []
    for document in documents:
        for key in document.doc_keys:
            if key in seen and seen[key] != document.id:
                dupes.append(document.file_stem)
            seen[key] = document.id
    results.append(
        Check(
            "No duplicate threads",
            not dupes,
            "Each message appears in exactly one document; copies from both mailboxes are merged."
            if not dupes
            else "Repeated in: " + ", ".join(dupes),
        )
    )

    annotated = [e.filename for e in entries if _has_annotations(e.pdf_bytes)]
    results.append(
        Check(
            "No notes or comments on pages",
            not annotated,
            "No page carries comments, highlights or sticky notes."
            if not annotated
            else "The original file carries comments: " + ", ".join(annotated),
        )
    )

    crowded = [
        e.filename for e in entries if e.passthrough and _bottom_text(e.pdf_bytes)
    ]
    results.append(
        Check(
            "Bottom margins clear",
            not crowded,
            "Nothing sits in the bottom stamp area of any page."
            if not crowded
            else "An original PDF has text near the bottom edge (a stamp may overlap): "
            + ", ".join(crowded),
        )
    )

    flat = [e.filename for e in entries if not e.searchable]
    results.append(
        Check(
            "Text-searchable",
            not flat,
            "Every page has searchable text."
            if not flat
            else "Needs OCR: " + ", ".join(flat),
        )
    )

    unconverted = [
        e.filename
        for e in entries
        if e.note.startswith(("Needs conversion", "Damaged", "Unreadable"))
    ]
    results.append(
        Check(
            "Every file has a PDF form",
            not unconverted,
            "Every attachment was rendered or passed through as PDF."
            if not unconverted
            else "Convert or produce natively: " + ", ".join(unconverted),
        )
    )

    open_items = [d for d in all_documents if d.decision in ("unreviewed", "unsure")]
    results.append(
        Check(
            "Everything reviewed",
            not open_items,
            "Every collected document has a decision."
            if not open_items
            else f"{len(open_items)} documents are unreviewed or marked Unsure and were left out.",
        )
    )
    return results


def _looks_like_formula(value: object) -> bool:
    return isinstance(value, str) and value.startswith(_FORMULA_START)


def _append(sheet, values: list) -> None:  # noqa: ANN001
    """One row, every text cell stored as text.

    openpyxl stores a string starting with ``=`` as a formula. Sender-controlled text
    (From, Subject, file names, quotes, notes) must never run in counsel's Excel, so
    every string is typed as a string and a formula-looking one gets Excel's quote
    prefix too (it stays text when edited). The text itself is kept verbatim: it is
    evidence.
    """
    sheet.append(values)
    for cell in sheet[sheet.max_row]:
        if isinstance(cell.value, str):
            cell.data_type = "s"
            if _looks_like_formula(cell.value):
                cell.quotePrefix = True


def append_row(sheet, values: list) -> None:  # noqa: ANN001
    """``_append`` for other modules' workbooks: every text cell stored as text."""
    _append(sheet, values)


def _index_workbook(
    entries: list[Entry],
    documents: list[documents_module.Document],
    results: list[Check],
    held_back: int = 0,
) -> bytes:
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Index"
    bold = xl_styles.Font(bold=True)
    _append(sheet, ["Filename", "Date", "Document Type", "Relevance / Privilege Flag"])
    for entry in entries:
        name = (
            entry.filename
            if entry.folder == READY
            else f"{entry.folder}/{entry.filename}"
        )
        _append(sheet, [name, entry.date, entry.doc_type, entry.flag])
    for column, width in zip("ABCD", (70, 34, 30, 70), strict=True):
        sheet.column_dimensions[column].width = width

    detail = book.create_sheet("Detail")
    _append(detail, 
        ["Filename", "Folder", "Pages", "Text-searchable", "From", "Subject", "Custodians",
         "Received by Gmail", "Message-ID", "Native SHA-256", "PDF SHA-256", "Note"]
    )  # fmt: skip
    for entry in entries:
        d = entry.detail
        _append(detail, 
            [entry.filename, entry.folder, entry.pages, "Yes" if entry.searchable else "No", d["from"], d["subject"],
             d["custodians"], d["received"], d["message_ids"], d["native_sha256"], _sha(entry.pdf_bytes), entry.note]
        )  # fmt: skip

    notes = book.create_sheet("Review notes")
    _append(notes, ["Filename", "Hint", "Exact text it relies on", "Reviewer note"])
    for document in documents:
        for hint in document.hints:
            _append(
                notes,
                [
                    f"{document.file_stem}.pdf",
                    f"{hint.kind}: {hint.label}",
                    hint.quote,
                    document.note,
                ],
            )
        if not document.hints and document.note:
            _append(notes, [f"{document.file_stem}.pdf", "", "", document.note])

    check_sheet = book.create_sheet("Checks")
    _append(check_sheet, ["Check", "Result", "Detail"])
    for result in results:
        _append(
            check_sheet,
            [result.name, "Pass" if result.passed else "Attention", result.detail],
        )

    if held_back:
        _append(
            check_sheet,
            ["Privileged documents", "Held back",
             f"{held_back} privileged documents are not in this folder; they are delivered separately."],
        )  # fmt: skip

    for ws in book.worksheets:
        for cell in ws[1]:
            cell.font = bold
        ws.freeze_panes = "A2"
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


class IntegrityError(RuntimeError):
    """A native no longer matches the hash taken when it was collected."""


def _write_natives(native_folder: pathlib.Path, natives: list[Native]) -> None:
    """Copy each native and prove the copy is the file captured at collection:
    the bytes written must hash to the SHA-256 recorded at capture, not merely
    to what was read back from the store a moment ago."""
    for name, data, captured in natives:
        _write(native_folder / name, data, read_only=True)
        if _sha((native_folder / name).read_bytes()) != captured:
            raise IntegrityError(
                f"{name} does not match the hash recorded when it was collected"
            )


def _write_hashes(folder: pathlib.Path) -> None:
    hashes = [
        f"{_sha(path.read_bytes())}  {path.relative_to(folder).as_posix()}"
        for path in sorted(p for p in folder.rglob("*") if p.is_file())
    ]
    _write(folder / "HASHES.sha256", ("\n".join(hashes) + "\n").encode())


def _claim_folder(root: pathlib.Path) -> pathlib.Path:
    """A new, empty ``handoff_<UTC stamp>`` folder; ``_2``, ``_3`` when an export
    in the same second (or its sealed archive) already holds the name."""
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d-%H%M%S")
    base, suffix = f"handoff_{stamp}", 1
    while True:
        name = base if suffix == 1 else f"{base}_{suffix}"
        taken = any(
            (root / f"{name}{extra}").exists()
            for extra in ("", PRIVILEGED_SUFFIX, ".zip.sealed")
        )
        if not taken:
            try:
                (root / name).mkdir(mode=0o700)
                return root / name
            except FileExistsError:
                pass
        suffix += 1


def build(
    root: pathlib.Path,
    all_documents: list[documents_module.Document],
    brief: brief_module.Brief,
    read_native,
    collection_log: list[dict],
) -> dict:
    """Write the handoff folder and, when anything is privileged, the separate set."""
    folder = _claim_folder(root)
    held = root / f"{folder.name}{PRIVILEGED_SUFFIX}"
    try:
        return _build(folder, held, all_documents, brief, read_native, collection_log)
    except BaseException:
        # A failed build leaves nothing in the clear on disk.
        shutil.rmtree(folder, ignore_errors=True)
        shutil.rmtree(held, ignore_errors=True)
        raise


def _build(
    folder: pathlib.Path,
    held: pathlib.Path,
    all_documents: list[documents_module.Document],
    brief: brief_module.Brief,
    read_native,
    collection_log: list[dict],
) -> dict:
    produce = [d for d in all_documents if d.decision in ("produce", "redact")]
    privileged = [d for d in all_documents if d.decision == "privileged"]

    entries: list[Entry] = []
    for document in produce:
        doc_entries, natives = _entries(document, brief.time_zone, read_native)
        entries.extend(doc_entries)
        _write_natives(folder / NATIVES, natives)
    held_entries: list[Entry] = []
    for document in privileged:
        doc_entries, natives = _entries(document, brief.time_zone, read_native)
        held_entries.extend(doc_entries)
        _write_natives(held / PRIVILEGED / "natives", natives)
    for entry in [*entries, *held_entries]:
        target = folder if entry.folder == READY else held
        _write(target / entry.folder / entry.filename, entry.pdf_bytes)

    results = checks(entries, produce, all_documents, brief.time_zone)
    _write(
        folder / INDEX,
        _index_workbook(entries, produce, results, held_back=len(privileged)),
    )
    _write(
        folder / "COLLECTION_LOG.json", json.dumps(collection_log, indent=2).encode()
    )
    (folder / READY).mkdir(parents=True, exist_ok=True, mode=0o700)
    _write_hashes(folder)

    held_results: list[Check] = []
    if privileged:
        held_results = checks(held_entries, privileged, all_documents, brief.time_zone)
        _write(
            held / PRIVILEGE_LOG,
            _index_workbook(held_entries, privileged, held_results),
        )
        _write_hashes(held)

    return {
        "folder": folder.name,
        "privileged_folder": held.name if privileged else "",
        "documents": len(produce),
        "privileged": len(privileged),
        "redaction": sum(1 for d in produce if d.decision == "redact"),
        "files": [
            {
                "name": e.filename,
                "folder": e.folder,
                "date": e.date,
                "type": e.doc_type,
                "flag": e.flag,
                "pages": e.pages,
            }
            for e in [*entries, *held_entries]
        ],
        "checks": [dataclasses.asdict(c) for c in results],
        "privileged_checks": [dataclasses.asdict(c) for c in held_results],
    }


def archive(folder: pathlib.Path) -> bytes:
    """One folder (the handoff, or the privileged set) as a zip (``<folder>/...`` inside)."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as zipped:
        for path in sorted(p for p in folder.rglob("*") if p.is_file()):
            zipped.write(path, f"{folder.name}/{path.relative_to(folder).as_posix()}")
    return buffer.getvalue()
