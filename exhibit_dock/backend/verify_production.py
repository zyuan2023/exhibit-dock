"""Check a production volume from its files alone, the way a receiving party loads it.

It never trusts what the builder meant: it reads the DAT and OPT back, re-hashes every
file, follows every link, and re-checks every redaction on the produced PDFs. The build
runs it and writes the result to VALIDATION.json; anyone can run it again on a delivered
volume (a folder or its zip):

    python -m exhibit_dock.backend.verify_production <volume folder or .zip>

Exit status 0 when every check passes, 1 otherwise.
"""

import dataclasses
import hashlib
import json
import pathlib
import re
import sys
import tempfile
import zipfile

from exhibit_dock.backend import audit_chain
from exhibit_dock.backend import imaging
from exhibit_dock.backend import loadfiles
from exhibit_dock.backend import redaction

# Names shared with production.py (kept here so this module stands alone).
MANIFEST = "MANIFEST.sha256"
UNMANIFESTED = ("MANIFEST.sha256", "VALIDATION.json", "PRODUCTION_LOG.json")
REDACTIONS = "DATA/REDACTIONS.json"
AUDIT_TRAIL = "AUDIT_TRAIL.jsonl"
_BATES = re.compile(r"^(?P<prefix>.*?)(?P<number>\d+)$")


@dataclasses.dataclass(frozen=True)
class Check:
    name: str
    passed: bool
    detail: str


def _check(name: str, problems: list[str], ok: str) -> Check:
    if not problems:
        return Check(name, True, ok)
    more = f" (and {len(problems) - 5} more)" if len(problems) > 5 else ""
    return Check(name, False, "; ".join(problems[:5]) + more)


def _sha(path: pathlib.Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _manifest(folder: pathlib.Path) -> Check:
    problems: list[str] = []
    listed: dict[str, str] = {}
    manifest = folder / MANIFEST
    if not manifest.is_file():
        return Check("Hashes match the manifest", False, "MANIFEST.sha256 is missing")
    for line in manifest.read_text().splitlines():
        digest, _, name = line.partition("  ")
        listed[name] = digest
    present = {
        p.relative_to(folder).as_posix()
        for p in folder.rglob("*")
        if p.is_file() and p.relative_to(folder).as_posix() not in UNMANIFESTED
    }
    for name in sorted(present - set(listed)):
        problems.append(f"{name} is not in the manifest")
    for name, digest in sorted(listed.items()):
        path = folder / name
        if not path.is_file():
            problems.append(f"{name} is listed but missing")
        elif _sha(path) != digest:
            problems.append(f"{name} does not match its hash")
    return _check(
        "Hashes match the manifest",
        problems,
        f"All {len(listed)} files are present and match their SHA-256.",
    )


def _pdf_path(folder: pathlib.Path, row: dict[str, str]) -> pathlib.Path:
    """PDF/<sub>/<BEGBATES>.pdf, in the same numbered sub-folder as its TEXT file."""
    parts = loadfiles.posix_path(row["TEXTLINK"]).split("/")
    sub = parts[1] if len(parts) == 3 else "0001"
    return folder / "PDF" / sub / f"{row['BEGBATES']}.pdf"


def _span(
    pages: list[loadfiles.OptRow], index: dict[str, int], row: dict[str, str]
) -> list[loadfiles.OptRow]:
    """The OPT pages of one DAT row; empty when either end is not in the OPT."""
    begin, end = row["BEGBATES"], row["ENDBATES"]
    if begin not in index or end not in index:
        return []
    return pages[index[begin] : index[end] + 1]


def _number(label: str) -> tuple[str, int, int]:
    match = _BATES.match(label)
    if not match:
        raise loadfiles.LoadFileError(f"{label} is not a Bates number")
    return match["prefix"], int(match["number"]), len(match["number"])


def verify(folder: pathlib.Path) -> list[Check]:
    """Every check; never raises: a volume broken in a way no check foresaw is
    reported as a failed check, not a crash."""
    try:
        return _verify(folder)
    except Exception as error:  # noqa: BLE001 (a damaged volume must still get a verdict)
        return [
            Check(
                "Volume readable",
                False,
                f"verification stopped: {type(error).__name__}: {error}",
            )
        ]


def _verify(folder: pathlib.Path) -> list[Check]:
    checks = [_manifest(folder)]
    data = folder / "DATA"
    dats = sorted(data.glob("*.dat"))
    opts = sorted(data.glob("*.opt"))
    if len(dats) != 1 or len(opts) != 1:
        checks.append(
            Check(
                "Load files read back", False, "expected one .dat and one .opt in DATA/"
            )
        )
        return checks
    try:
        header, rows = loadfiles.read_dat(dats[0].read_bytes())
        pages = loadfiles.read_opt(opts[0].read_bytes())
    except loadfiles.LoadFileError as error:
        checks.append(Check("Load files read back", False, str(error)))
        return checks
    missing = [f for f in loadfiles.FIELDS if f not in header]
    checks.append(
        _check(
            "Load files read back",
            [f"the DAT has no {f} field" for f in missing],
            f"DAT: {len(rows)} documents, {len(header)} fields. OPT: {len(pages)} pages.",
        )
    )
    if missing:
        return checks

    # -- Bates: one per page, contiguous, unique, one prefix and width -----------------
    problems: list[str] = []
    numbers: list[int] = []
    shapes = set()
    for page in pages:
        try:
            prefix, number, width = _number(page.key)
        except loadfiles.LoadFileError as error:
            problems.append(str(error))
            continue
        shapes.add((prefix, width))
        numbers.append(number)
    if len(shapes) > 1:
        problems.append("more than one Bates prefix or width")
    if len(set(numbers)) != len(numbers):
        problems.append("a Bates number is used twice")
    for a, b in zip(numbers, numbers[1:], strict=False):
        if b != a + 1:
            problems.append(f"gap or reorder between {a} and {b}")
            break
    checks.append(
        _check(
            "Bates numbers contiguous",
            problems,
            f"{pages[0].key} to {pages[-1].key}, one per page, no gaps or repeats."
            if pages
            else "No pages.",
        )
    )

    # -- documents: DAT ranges agree with the OPT, images exist -------------------------
    problems = []
    index = {page.key: i for i, page in enumerate(pages)}
    for row in rows:
        begin, end = row["BEGBATES"], row["ENDBATES"]
        if begin not in index or end not in index:
            problems.append(f"{begin}: its range is not in the OPT")
            continue
        span = pages[index[begin] : index[end] + 1]
        if not span[0].doc_break or span[0].pages != len(span):
            problems.append(f"{begin}: the OPT document break or page count is wrong")
        if any(p.doc_break for p in span[1:]):
            problems.append(f"{begin}: a document break inside the range")
        if row["PAGECOUNT"] != str(len(span)):
            problems.append(
                f"{begin}: PAGECOUNT {row['PAGECOUNT']} for {len(span)} pages"
            )
    breaks = sum(1 for p in pages if p.doc_break)
    if breaks != len(rows):
        problems.append(f"{breaks} OPT documents for {len(rows)} DAT rows")
    for page in pages:
        if not (folder / loadfiles.posix_path(page.path)).is_file():
            problems.append(f"{page.key}: image {page.path} is missing")
    checks.append(
        _check(
            "DAT and OPT agree",
            problems,
            "Every document's range, page count and images match across DAT, OPT and IMAGES.",
        )
    )

    # -- families: parent and children linked both ways ---------------------------------
    problems = []
    by_begin = {row["BEGBATES"]: row for row in rows}
    for row in rows:
        begin = row["BEGBATES"]
        parent = row["PARENTBATES"]
        if parent:
            owner = by_begin.get(parent)
            if owner is None or owner["PARENTBATES"]:
                problems.append(
                    f"{begin}: PARENTBATES {parent} is not a parent document"
                )
            elif begin not in owner["ATTACHBATES"].split("; "):
                problems.append(f"{begin}: its parent does not list it in ATTACHBATES")
            elif (row["BEGATTACH"], row["ENDATTACH"]) != (
                owner["BEGATTACH"],
                owner["ENDATTACH"],
            ):
                problems.append(f"{begin}: family range differs from its parent's")
        else:
            children = [c for c in row["ATTACHBATES"].split("; ") if c]
            last = (
                by_begin.get(children[-1], {}).get("ENDBATES", "")
                if children
                else row["ENDBATES"]
            )
            if row["BEGATTACH"] != begin or row["ENDATTACH"] != last:
                problems.append(f"{begin}: BEGATTACH/ENDATTACH do not span the family")
            if row["ATTACHCOUNT"] != str(len(children)):
                problems.append(f"{begin}: ATTACHCOUNT does not match ATTACHBATES")
            for child in children:
                if by_begin.get(child, {}).get("PARENTBATES") != begin:
                    problems.append(f"{begin}: child {child} does not point back")
    families = sum(1 for row in rows if not row["PARENTBATES"])
    checks.append(
        _check(
            "Families intact",
            problems,
            f"{families} families: every attachment points to its parent and back, "
            "and BEGATTACH/ENDATTACH span each family.",
        )
    )

    # -- links: text and natives exist; natives match their hash ------------------------
    problems = []
    natives = 0
    for row in rows:
        begin = row["BEGBATES"]
        text_file = folder / loadfiles.posix_path(row["TEXTLINK"])
        if not row["TEXTLINK"] or not text_file.is_file():
            problems.append(f"{begin}: TEXTLINK is missing")
        if row["NATIVELINK"]:
            natives += 1
            native = folder / loadfiles.posix_path(row["NATIVELINK"])
            if not native.is_file():
                problems.append(f"{begin}: NATIVELINK is missing")
            elif _sha(native) != row["SHA256HASH"]:
                problems.append(f"{begin}: the native does not match SHA256HASH")
            if row["REDACTED"] == "Y":
                problems.append(f"{begin}: a redacted document has a native")
    checks.append(
        _check(
            "Natives and text linked",
            problems,
            f"Every TEXTLINK exists; {natives} natives exist and match their SHA-256 "
            "taken at collection.",
        )
    )

    # -- stamps: each page of the produced PDF carries its own Bates number -------------
    problems = []
    for row in rows:
        begin = row["BEGBATES"]
        pdf_file = _pdf_path(folder, row)
        if not pdf_file.is_file():
            problems.append(f"{begin}: the produced PDF is missing")
            continue
        texts = imaging.page_text(pdf_file.read_bytes())
        span = _span(pages, index, row)
        if len(texts) != len(span):
            problems.append(f"{begin}: the PDF has {len(texts)} pages for {len(span)}")
            continue
        for text, page in zip(texts, span, strict=True):
            if page.key not in text:
                problems.append(f"{page.key}: the page does not show its Bates number")
    checks.append(
        _check(
            "Every page stamped",
            problems,
            "Each produced page shows its own Bates number.",
        )
    )

    # -- redactions: burned in on the produced pages -------------------------------------
    problems = []
    records = (
        json.loads((folder / REDACTIONS).read_text())
        if (folder / REDACTIONS).is_file()
        else None
    )
    if records is None:
        problems.append("DATA/REDACTIONS.json is missing")
        records = []
    boxes: dict[str, list[redaction.Box]] = {}
    for r in records:
        boxes.setdefault(r["document"], []).append(
            redaction.Box(r["page"], r["x0"], r["y0"], r["x1"], r["y1"], r["reason"])
        )
    flagged = {row["BEGBATES"] for row in rows if row["REDACTED"] == "Y"}
    if flagged != set(boxes):
        problems.append("REDACTED=Y rows and the redaction records disagree")
    for begin, doc_boxes in sorted(boxes.items()):
        row = by_begin.get(begin)
        if row is None:
            problems.append(f"{begin}: redactions for a document not in the DAT")
            continue
        pdf_file = _pdf_path(folder, row)
        if pdf_file.is_file():
            problems.extend(
                f"{begin}: {p}"
                for p in redaction.verify(pdf_file.read_bytes(), doc_boxes)
            )
    checks.append(
        _check(
            "Redactions burned in",
            problems,
            f"{len(records)} redactions on {len(boxes)} documents: no text under any box "
            "can be extracted and every box is solid.",
        )
    )

    checks.append(_audit(folder))
    return checks


def _audit(folder: pathlib.Path) -> Check:
    path = folder / AUDIT_TRAIL
    if not path.is_file():
        return Check("Audit trail intact", False, "AUDIT_TRAIL.jsonl is missing")
    entries = [json.loads(line) for line in path.read_text().splitlines() if line]
    broken = audit_chain.first_broken(entries)
    if broken is not None:
        return Check(
            "Audit trail intact", False, f"the hash chain breaks at entry {broken}"
        )
    return Check(
        "Audit trail intact",
        True,
        f"{len(entries)} entries; each one's hash commits to every entry before it.",
    )


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__)
        return 2
    target = pathlib.Path(argv[1])
    with tempfile.TemporaryDirectory() as work:
        if target.suffix == ".zip":
            with zipfile.ZipFile(target) as zipped:
                zipped.extractall(work)
            folders = [p for p in pathlib.Path(work).iterdir() if p.is_dir()]
            if len(folders) != 1:
                print("The zip should hold one volume folder.")
                return 1
            target = folders[0]
        checks = verify(target)
    for check in checks:
        print(f"{'PASS' if check.passed else 'FAIL'}  {check.name}: {check.detail}")
    return 0 if all(c.passed for c in checks) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
