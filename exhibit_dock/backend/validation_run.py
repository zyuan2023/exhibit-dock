"""Repeatable validation: a synthetic matter, end to end, built twice and compared.

    python -m exhibit_dock.backend.validation_run --seed 7 --size small --out <folder>

It drives the real API (the same routes the screens call) on a fresh data folder:

1. a matter with the synthetic brief, every synthetic custodian connected and collected;
2. review decided by fixed rules: a counsel-domain hint is Privileged, a sensitive-word
   hint is Needs redaction (with a box over every occurrence of each sensitive word),
   any other hint is Produce, the rest Not relevant;
3. a production built, downloaded and verified from its files (``verify_production``);
4. the same seed built again in a second fresh folder: every produced file must be
   byte-identical (only AUDIT_TRAIL.jsonl and PRODUCTION_LOG.json carry times);
5. negative controls: copies of the volume with one thing broken each (an image byte,
   an OPT line, a DAT family link, a text file with redacted text put back, an audit
   entry edited) must each fail the check meant to catch it;
6. the privileged set and the redacted words are searched for across the whole volume.

The report (``VALIDATION_REPORT.json``) records the seed, size, counts, every check and
the manifest hashes. Same seed and size ⇒ the same report apart from times.
"""

import argparse
import dataclasses
import hashlib
import io
import json
import os
import pathlib
import shutil
import sys
import tempfile
import typing
import zipfile

import pypdfium2 as pdfium
from fastapi import testclient
from reportlab.pdfgen import canvas

from exhibit_dock.backend import api
from exhibit_dock.backend import imaging
from exhibit_dock.backend import loadfiles
from exhibit_dock.backend import main
from exhibit_dock.backend import production
from exhibit_dock.backend import redaction
from exhibit_dock.backend import sealing
from exhibit_dock.backend import synthetic_mailbox
from exhibit_dock.backend import verify_production

WRITE = {"X-Exhibit-Dock": "1"}
BASE_URL = "http://127.0.0.1:8070"
# Files that carry build times; every other produced file must repeat byte for byte.
TIMED = ("AUDIT_TRAIL.jsonl", "PRODUCTION_LOG.json", "MANIFEST.sha256")
REASON_SENSITIVE = "Personal information"


@dataclasses.dataclass
class Outcome:
    name: str
    passed: bool
    detail: str


def sensitive_words(brief: dict) -> list[str]:
    """The brief's sensitive words, given as a list or as comma-separated text."""
    raw = brief.get("sensitive_words", [])
    items = raw.split(",") if isinstance(raw, str) else list(raw)
    return [str(w).strip() for w in items if str(w).strip()]


def find_boxes(pdf: bytes, needle: str) -> list[dict]:
    """Page boxes (PDF points) around every occurrence of ``needle``, one per line run."""
    boxes: list[dict] = []
    document = pdfium.PdfDocument(pdf)
    try:
        for page_index in range(len(document)):
            page = document[page_index]
            text = page.get_textpage()
            searcher = text.search(needle, match_case=False)
            while True:
                found = searcher.get_next()
                if not found:
                    break
                start, count = found
                rects = [text.get_charbox(i) for i in range(start, start + count)]
                rects = [r for r in rects if r[2] > r[0] and r[3] > r[1]]
                if not rects:
                    continue
                boxes.append(
                    {
                        "page": page_index,
                        "x0": max(0.0, min(r[0] for r in rects) - 1.5),
                        "y0": max(0.0, min(r[1] for r in rects) - 1.5),
                        "x1": max(r[2] for r in rects) + 1.5,
                        "y1": max(r[3] for r in rects) + 1.5,
                    }
                )
    finally:
        document.close()
    return boxes


class _Run:
    """One fresh data folder, one matter, one production."""

    def __init__(self, data: pathlib.Path, seed: int, size: str) -> None:
        self.data, self.seed, self.size = data, seed, size

    def __enter__(self) -> "_Run":
        self._saved = {
            k: os.environ.get(k)
            for k in ("EXHIBIT_DOCK_DATA_DIR", "EXHIBIT_DOCK_KEYRING")
        }
        os.environ["EXHIBIT_DOCK_DATA_DIR"] = str(self.data)
        os.environ.pop("EXHIBIT_DOCK_KEYRING", None)
        sealing.forget_keys()
        self.client = testclient.TestClient(
            main.build_app(api.Deps()), base_url=BASE_URL
        )
        return self

    def __exit__(self, *_exc: object) -> None:
        for key, value in self._saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        sealing.forget_keys()

    def call(self, method: str, path: str, **kwargs: typing.Any) -> typing.Any:
        response = self.client.request(method, path, headers=WRITE, **kwargs)
        if response.status_code != 200:
            raise RuntimeError(
                f"{method} {path}: {response.status_code} {response.text}"
            )
        return (
            response.json()
            if "json" in response.headers.get("content-type", "")
            else response.content
        )

    def produce(self) -> tuple[dict, bytes, dict]:
        brief = synthetic_mailbox.brief(self.seed)
        matter = self.call(
            "POST", "/api/matters", json={"name": "Validation matter", "brief": brief}
        )
        base = f"/api/matters/{matter['id']}"
        for custodian in synthetic_mailbox.CUSTODIANS:
            account = self.call(
                "POST",
                f"{base}/accounts/synthetic",
                json={"custodian": custodian, "seed": self.seed, "size": self.size},
            )
            self.call("POST", f"{base}/accounts/{account['id']}/collect")
        sensitive = sensitive_words(brief)
        tally = {
            "privileged": 0,
            "redact": 0,
            "produce": 0,
            "not_relevant": 0,
            "boxes": 0,
        }
        redacted_words: set[str] = set()
        for doc in self.call("GET", f"{base}/documents"):
            kinds = set(doc["hint_kinds"])
            decision = (
                "privileged" if "privileged" in kinds
                else "redact" if "sensitive" in kinds
                else "produce" if kinds
                else "not_relevant"
            )  # fmt: skip
            if decision == "redact":
                boxes = self._sensitive_boxes(
                    base, doc["id"], sensitive, redacted_words
                )
                if not boxes:
                    decision = (
                        "produce"  # the word is in metadata only: nothing on a page
                    )
                else:
                    self.call(
                        "PUT",
                        f"{base}/documents/{doc['id']}/redactions",
                        json={"boxes": boxes},
                    )
                    tally["boxes"] += len(boxes)
            self.call(
                "PUT",
                f"{base}/documents/{doc['id']}/decision",
                json={"decision": decision},
            )
            tally[decision] += 1
        settings = self.call("GET", f"{base}/productions/next") | {
            "prefix": "VAL",
            "start": 1,
            "padding": 7,
            "volume": "VAL_PROD001",
            "designation": "CONFIDENTIAL",
        }
        row = self.call("POST", f"{base}/productions", json=settings)
        archive = self.call("GET", f"{base}/productions/{row['id']}/download")
        audit = self.call("GET", f"{base}/audit/verify")
        return (
            row,
            archive,
            tally | {"audit": audit, "redacted_words": sorted(redacted_words)},
        )

    def _sensitive_boxes(
        self, base: str, doc_id: str, words: list[str], seen: set[str]
    ) -> list[dict]:
        """A box over the whole line of every sensitive word: the label alone
        ("account number") would leave the value beside it readable."""
        boxes = []
        for part in self.call("GET", f"{base}/documents/{doc_id}/parts"):
            # The rendering the boxes are drawn on, as the redaction editor shows it.
            pdf = self.call(
                "GET", f"{base}/documents/{doc_id}/parts/{part['index']}.pdf"
            )
            part_boxes = []
            for word in words:
                for found in find_boxes(pdf, word):
                    width = part["pages"][found["page"]]["width"]
                    part_boxes.append(
                        found
                        | {
                            "x0": 18.0,
                            "x1": width - 18.0,
                            "part": part["index"],
                            "reason": REASON_SENSITIVE,
                        }
                    )
            if part_boxes:
                covered = redaction.text_under(
                    pdf,
                    [
                        redaction.Box(
                            b["page"], b["x0"], b["y0"], b["x1"], b["y1"], b["reason"]
                        )
                        for b in part_boxes
                    ],
                )
                seen.update(c.strip() for c in covered if len(c.strip()) >= 6)
            boxes.extend(part_boxes)
        return boxes


def _extract(archive: bytes, into: pathlib.Path) -> pathlib.Path:
    with zipfile.ZipFile(io.BytesIO(archive)) as zipped:
        zipped.extractall(into)
    [folder] = [p for p in into.iterdir() if p.is_dir()]
    return folder


def _hashes(folder: pathlib.Path) -> dict[str, str]:
    return {
        p.relative_to(folder).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(folder.rglob("*"))
        if p.is_file() and p.name not in TIMED
    }


def _failing(folder: pathlib.Path) -> set[str]:
    return {c.name for c in verify_production.verify(folder) if not c.passed}


def _controls(
    volume: pathlib.Path, work: pathlib.Path, redacted_words: list[str]
) -> list[Outcome]:
    """Break one thing per copy; the named check must catch it."""

    def tamper_image(f: pathlib.Path) -> None:
        image = next(iter(sorted((f / "IMAGES").rglob("*.*"))))
        data = bytearray(image.read_bytes())
        data[-1] ^= 0xFF
        image.write_bytes(bytes(data))

    def drop_opt_line(f: pathlib.Path) -> None:
        opt = next((f / "DATA").glob("*.opt"))
        lines = opt.read_bytes().split(b"\r\n")
        opt.write_bytes(b"\r\n".join(lines[:1] + lines[2:]))
        production.write_manifest(f)

    def break_family(f: pathlib.Path) -> None:
        dat = next((f / "DATA").glob("*.dat"))
        _, rows = loadfiles.read_dat(dat.read_bytes())
        child = next((r for r in rows if r["PARENTBATES"]), None)
        if child is None:
            raise LookupError("no attachment in this production")
        child["PARENTBATES"] = child["BEGBATES"]
        dat.write_bytes(loadfiles.dat(rows).data)
        production.write_manifest(f)

    def edit_audit(f: pathlib.Path) -> None:
        trail = f / "AUDIT_TRAIL.jsonl"
        lines = trail.read_text().splitlines()
        first = json.loads(lines[0])
        first["detail"] = {"name": "edited"}
        trail.write_text("\n".join([json.dumps(first), *lines[1:]]) + "\n")
        production.write_manifest(f)

    def unburn(f: pathlib.Path) -> None:
        records = json.loads((f / "DATA" / "REDACTIONS.json").read_text())
        if not records:
            raise LookupError("no redaction in this production")
        target = next((f / "PDF").rglob(f"{records[0]['document']}.pdf"))
        # A "redaction" drawn over text that is still there: what a stamper without
        # burn-in produces.
        r = records[0]
        buffer = io.BytesIO()
        pdf = canvas.Canvas(buffer, invariant=1)
        for _ in range(r["page"]):
            pdf.showPage()
        pdf.drawString(
            r["x0"] + 1, r["y0"] + 2, " ".join(redacted_words) or "live text"
        )
        pdf.rect(r["x0"], r["y0"], r["x1"] - r["x0"], r["y1"] - r["y0"], fill=1)
        pdf.showPage()
        pdf.save()
        target.write_bytes(buffer.getvalue())
        production.write_manifest(f)

    cases: list[tuple[str, typing.Callable[[pathlib.Path], None], str]] = [
        ("An image byte changed", tamper_image, "Hashes match the manifest"),
        ("An OPT page removed", drop_opt_line, "Bates numbers contiguous"),
        ("A family link broken", break_family, "Families intact"),
        ("An audit entry edited", edit_audit, "Audit trail intact"),
        ("A redaction left over live text", unburn, "Redactions burned in"),
    ]
    outcomes = []
    for name, breaker, expected in cases:
        copy = work / f"control_{len(outcomes)}" / volume.name
        shutil.copytree(volume, copy)
        try:
            breaker(copy)
        except LookupError as skipped:
            outcomes.append(
                Outcome(f"Control: {name}", True, f"not applicable: {skipped}")
            )
            continue
        failing = _failing(copy)
        outcomes.append(
            Outcome(
                f"Control: {name}",
                expected in failing,
                f"caught by '{expected}'"
                if expected in failing
                else f"NOT caught; failing: {sorted(failing)}",
            )
        )
    return outcomes


def _search_volume(volume: pathlib.Path, needles: list[str]) -> list[str]:
    """Files of the volume (text, DAT, PDF text) that contain any needle."""
    hits = []
    for path in sorted(volume.rglob("*")):
        if not path.is_file() or path.suffix in (".tif", ".jpg", ".xlsx"):
            continue
        if path.suffix == ".pdf":
            text = "\n".join(page for page in _pdf_text(path.read_bytes()))
        else:
            text = path.read_bytes().decode("utf-8", errors="ignore")
        hits.extend(
            f"{path.relative_to(volume)}: {n}" for n in needles if n and n in text
        )
    return hits


def _pdf_text(pdf: bytes) -> list[str]:
    return imaging.page_text(pdf)


def run(seed: int, size: str, out: pathlib.Path) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    work = pathlib.Path(tempfile.mkdtemp(prefix="validation_", dir=out))
    try:
        with _Run(work / "data_a", seed, size) as first:
            row, archive_a, tally = first.produce()
        with _Run(work / "data_b", seed, size) as second:
            _, archive_b, _ = second.produce()
        volume = _extract(archive_a, work / "a")
        volume_b = _extract(archive_b, work / "b")
        outcomes = [
            Outcome(c.name, c.passed, c.detail)
            for c in verify_production.verify(volume)
        ]
        hashes_a, hashes_b = _hashes(volume), _hashes(volume_b)
        differing = sorted(
            k
            for k in hashes_a.keys() | hashes_b.keys()
            if hashes_a.get(k) != hashes_b.get(k)
        )
        outcomes.append(
            Outcome(
                "Rebuilt byte for byte",
                not differing,
                f"{len(hashes_a)} files identical across two runs of seed {seed}"
                if not differing
                else "differ: " + ", ".join(differing[:5]),
            )
        )
        outcomes.append(
            Outcome(
                "Audit trail intact in the store",
                bool(tally["audit"]["ok"]),
                f"{tally['audit']['entries']} entries chain",
            )
        )
        leaks = _search_volume(volume, tally["redacted_words"])
        outcomes.append(
            Outcome(
                "Redacted words absent",
                not leaks,
                f"none of {len(tally['redacted_words'])} redacted words appears in text, DAT or PDF text"
                if not leaks
                else "; ".join(leaks[:5]),
            )
        )
        privileged = _privileged_subjects(volume, seed, size)
        outcomes.append(
            Outcome(
                "Privileged documents absent",
                not privileged,
                "no privileged Message-ID appears in the DAT"
                if not privileged
                else "; ".join(privileged[:5]),
            )
        )
        outcomes.extend(_controls(volume, work, tally["redacted_words"]))
        report = {
            "seed": seed,
            "size": size,
            "decisions": {
                k: v for k, v in tally.items() if k not in ("audit", "redacted_words")
            },
            "production": {
                k: row["summary"][k]
                for k in (
                    "begin_bates",
                    "end_bates",
                    "documents",
                    "families",
                    "pages",
                    "redacted_pages",
                    "natives",
                )
            },
            "manifest_sha256_without_times": hashlib.sha256(
                json.dumps(hashes_a, sort_keys=True).encode()
            ).hexdigest(),
            "checks": [dataclasses.asdict(o) for o in outcomes],
            "passed": all(o.passed for o in outcomes),
        }
        (out / "VALIDATION_REPORT.json").write_text(json.dumps(report, indent=2) + "\n")
        shutil.copytree(volume, out / volume.name, dirs_exist_ok=True)
        return report
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _privileged_subjects(volume: pathlib.Path, seed: int, size: str) -> list[str]:
    """Message-IDs the synthetic corpus marks privileged, found in the DAT."""
    expected = synthetic_mailbox.expected(seed, size)
    ids = [str(e["message_id"]) for e in expected["special"]["privileged_domain"]]
    dat = next((volume / "DATA").glob("*.dat")).read_bytes().decode("utf-8-sig")
    return [i for i in ids if i and i in dat]


def cli(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument(
        "--size", choices=list(synthetic_mailbox.SIZES), default="small"
    )
    parser.add_argument("--out", type=pathlib.Path, required=True)
    args = parser.parse_args(argv[1:])
    report = run(args.seed, args.size, args.out)
    for check in report["checks"]:
        print(
            f"{'PASS' if check['passed'] else 'FAIL'}  {check['name']}: {check['detail']}"
        )
    print(f"\nReport: {args.out / 'VALIDATION_REPORT.json'}")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(cli(sys.argv))
