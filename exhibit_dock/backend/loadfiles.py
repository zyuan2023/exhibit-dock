"""Concordance ``.dat`` and Opticon ``.opt`` load files: writing and reading back. Pure.

These are what a review platform imports a production with, so their exact shape matters
more than their look:

* **DAT** (metadata, one row per produced document): UTF-8 with a byte-order mark, CRLF
  line ends, every value wrapped in ``þ`` (U+00FE) and separated by DC4 (U+0014), with a
  line break inside a value written as ``®`` (U+00AE). The first row names the fields.
  A ``þ`` or DC4 inside a value cannot be represented, so it is replaced with U+FFFD and
  counted (``Dat.replaced``) rather than silently corrupting the row.
* **OPT** (images, one row per page):
  ``ImageKey,Volume,ImagePath,DocBreak,FolderBreak,BoxBreak,PageCount`` with a ``Y`` and
  the page count on the first page of each document, Windows-style relative paths.

``read_dat`` / ``read_opt`` parse what ``dat`` / ``opt`` wrote (and ordinary files from
other tools), so validation reads the production the way the receiving party will.
"""

import collections.abc
import dataclasses

QUOTE = "\u00fe"  # þ
SEPARATOR = "\u0014"
NEWLINE = "\u00ae"  # ®
REPLACEMENT = "\ufffd"
BOM = "\ufeff"

# The DAT fields, in order. Dates are MM/DD/YYYY and times HH:MM:SS in TIMEZONE.
FIELDS = (
    "BEGBATES",
    "ENDBATES",
    "BEGATTACH",
    "ENDATTACH",
    "PARENTBATES",
    "ATTACHBATES",
    "ATTACHCOUNT",
    "PAGECOUNT",
    "PRODVOL",
    "DOCTYPE",
    "CUSTODIAN",
    "ALLCUSTODIANS",
    "FROM",
    "TO",
    "CC",
    "BCC",
    "SUBJECT",
    "DATESENT",
    "TIMESENT",
    "DATERCVD",
    "TIMERCVD",
    "TIMEZONE",
    "MESSAGEID",
    "MESSAGECOUNT",
    "FILENAME",
    "FILEEXT",
    "MD5HASH",
    "SHA256HASH",
    "REDACTED",
    "CONFIDENTIALITY",
    "NATIVELINK",
    "TEXTLINK",
)


@dataclasses.dataclass(frozen=True)
class Dat:
    data: bytes
    replaced: int  # values in which a þ or DC4 had to be replaced


def _cell(value: object) -> tuple[str, int]:
    text = "" if value is None else str(value)
    bad = sum(text.count(c) for c in (QUOTE, SEPARATOR))
    text = text.replace(QUOTE, REPLACEMENT).replace(SEPARATOR, REPLACEMENT)
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", NEWLINE)
    return f"{QUOTE}{text}{QUOTE}", bad


def dat(
    rows: collections.abc.Sequence[collections.abc.Mapping[str, object]],
    fields: tuple[str, ...] = FIELDS,
) -> Dat:
    replaced = 0
    lines = []
    header: dict[str, object] = dict(zip(fields, fields, strict=True))
    for values in [header, *rows]:
        cells = []
        for field in fields:
            cell, bad = _cell(values.get(field, ""))
            cells.append(cell)
            replaced += bool(bad)
        lines.append(SEPARATOR.join(cells))
    text = BOM + "\r\n".join(lines) + "\r\n"
    # The header row has no þ to replace; only data rows are counted.
    return Dat(text.encode("utf-8"), replaced)


class LoadFileError(ValueError):
    """A load file that does not follow its format."""


def read_dat(data: bytes) -> tuple[list[str], list[dict[str, str]]]:
    """The field names and one dict per row; ``®`` is turned back into a line break."""
    text = data.decode("utf-8-sig")
    lines = [line for line in text.split("\r\n") if line]
    if not lines:
        raise LoadFileError("the DAT file is empty")
    table = []
    for number, line in enumerate(lines, start=1):
        cells = line.split(SEPARATOR)
        for cell in cells:
            if len(cell) < 2 or not (cell.startswith(QUOTE) and cell.endswith(QUOTE)):
                raise LoadFileError(f"DAT line {number}: a value is not wrapped in þ")
        table.append([cell[1:-1].replace(NEWLINE, "\n") for cell in cells])
    header = table[0]
    rows = []
    for number, cells in enumerate(table[1:], start=2):
        if len(cells) != len(header):
            raise LoadFileError(
                f"DAT line {number}: {len(cells)} values for {len(header)} fields"
            )
        rows.append(dict(zip(header, cells, strict=True)))
    return header, rows


@dataclasses.dataclass(frozen=True)
class OptRow:
    key: str
    volume: str
    path: str  # Windows-style, relative to the volume folder: IMAGES\\0001\\X.tif
    doc_break: bool
    pages: int  # set on the first page of a document, 0 on the others


def opt(rows: list[OptRow]) -> bytes:
    lines = [
        ",".join(
            [
                row.key,
                row.volume,
                row.path,
                "Y" if row.doc_break else "",
                "",
                "",
                str(row.pages) if row.doc_break else "",
            ]
        )
        for row in rows
    ]
    return ("\r\n".join(lines) + "\r\n").encode("utf-8")


def read_opt(data: bytes) -> list[OptRow]:
    rows = []
    for number, line in enumerate(data.decode("utf-8-sig").splitlines(), start=1):
        if not line.strip():
            continue
        cells = line.split(",")
        if len(cells) != 7:
            raise LoadFileError(f"OPT line {number}: {len(cells)} values, expected 7")
        doc_break = cells[3].strip().upper() == "Y"
        try:
            pages = int(cells[6]) if cells[6].strip() else 0
        except ValueError as error:
            raise LoadFileError(
                f"OPT line {number}: page count is not a number"
            ) from error
        rows.append(OptRow(cells[0], cells[1], cells[2], doc_break, pages))
    return rows


def windows_path(*parts: str) -> str:
    return "\\".join(parts)


def posix_path(path: str) -> str:
    return path.replace("\\", "/").removeprefix("./")
