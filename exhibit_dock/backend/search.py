"""Search the documents, by keyword and by what the text looks like, and place boxes on hits.

The text searched is the text that would be produced: every part of a document (the
email or thread, then each attachment) as rendered, page by page, read back through
pdfium. A hit therefore has a part, a page and an exact position, so a search can become
redaction boxes over exactly the characters it matched (``boxes_for``).

* **Keywords** (``parse_query``): words (``term``, ``term*`` for a prefix), "exact
  phrases", ``-exclusions`` and ``OR`` between alternatives. Case-insensitive, whole
  words. A document matches when one alternative has all its terms somewhere in the
  document and none of its exclusions.
* **Smart detectors** (``DETECTORS``): money amounts, percentages, card numbers (Luhn),
  US bank routing numbers (ABA checksum, next to a routing word), IBANs (mod 97),
  account numbers (next to an account word), US Social Security and tax ID numbers,
  phone numbers, email addresses and dates. Each match is checked by its own rule, so a
  run of digits is only called a card number when it is one.

Pure apart from ``corpus`` (which renders a document's parts, cached by the hashes of its
messages) and ``page_maps`` (pdfium).
"""

import collections
import dataclasses
import datetime
import re
import threading
from collections.abc import Callable, Iterator

from exhibit_dock.backend import documents as documents_module
from exhibit_dock.backend import imaging
from exhibit_dock.backend import production
from exhibit_dock.backend import redaction

SNIPPET = 60  # characters shown either side of a hit
MAX_HITS_PER_DOCUMENT = 50


# -- page text with positions ------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class PageMap:
    """A page's text as pdfium reads it, and the character under each position.

    ``chars[i]`` is the character that produced ``text[i]``, or None for a space or
    line break pdfium inferred from the layout.
    """

    text: str
    chars: tuple[imaging.Char | None, ...]


def _mapped(page) -> tuple[str, tuple[imaging.Char | None, ...]]:  # noqa: ANN001
    text, under = imaging.text_map(page)
    return text, tuple(under)


def page_maps(pdf: bytes, pages: list[int] | None = None) -> dict[int, PageMap]:
    """``{page: PageMap}`` for the pages asked for (all when None)."""
    with imaging.pdfium_document(pdf) as document:
        wanted = range(len(document)) if pages is None else pages
        return {p: PageMap(*_mapped(document[p])) for p in wanted}


def boxes_for(
    page: PageMap, start: int, end: int, grow: float = 0.6
) -> list[tuple[float, float, float, float]]:
    """Boxes (x0, y0, x1, y1, PDF points) covering ``text[start:end]``, one per line.

    A box stops short of the characters just before and after the span on the same
    line: burning in removes every character a box touches (``redaction.GROW``), and a
    neighbour such as the comma after a word, or the visible last digits of a number,
    must survive.
    """
    rows: dict[float, list[imaging.Char]] = {}
    for char in page.chars[start:end]:
        if char is None or char.text.isspace():
            continue
        key = next(
            (y for y in rows if abs(y - char.origin_y) <= 0.3 * max(char.size, 1.0)),
            char.origin_y,
        )
        rows.setdefault(key, []).append(char)
    before = _neighbour(page, start - 1, -1)
    after = _neighbour(page, end, 1)
    clear = redaction.GROW + 0.05  # burning in keeps a character this far away
    boxes = []
    for row in rows.values():
        x0 = min(c.x0 for c in row) - grow
        x1 = max(c.x1 for c in row) + grow
        if before is not None and _same_line(before, row[0]):
            x0 = max(x0, before.x1 + clear)
        if after is not None and _same_line(after, row[-1]):
            x1 = min(x1, after.x0 - clear)
        boxes.append(
            (x0, min(c.y0 for c in row) - grow, x1, max(c.y1 for c in row) + grow)
        )
    return sorted(boxes, key=lambda b: (-b[1], b[0]))


def _neighbour(page: PageMap, index: int, step: int) -> imaging.Char | None:
    """The nearest real character from ``index`` (going by ``step``), within a line."""
    while 0 <= index < len(page.chars):
        if page.text[index] == "\n":
            return None
        char = page.chars[index]
        if char is not None and not char.text.isspace():
            return char
        index += step
    return None


def _same_line(a: imaging.Char, b: imaging.Char) -> bool:
    return abs(a.origin_y - b.origin_y) <= 0.3 * max(a.size, b.size, 1.0)


# -- the corpus: every document's produced text, cached ----------------------------


@dataclasses.dataclass(frozen=True)
class PartText:
    index: int
    filename: str
    kind: str  # "email" | "attachment"
    pages: tuple[str, ...]


_CACHE: collections.OrderedDict[tuple, tuple[PartText, ...]] = collections.OrderedDict()
_CACHE_SIZE = 512
_CACHE_LOCK = threading.Lock()


def corpus(
    document: documents_module.Document, zone: str, read_native
) -> tuple[PartText, ...]:
    """The document's parts and their page texts, as the production would carry them."""
    key = (document.id, zone, tuple(m.sha256 for m in document.messages))
    with _CACHE_LOCK:
        if key in _CACHE:
            _CACHE.move_to_end(key)
            return _CACHE[key]
    parts = production.family_parts(document, zone, read_native)
    texts = tuple(
        PartText(
            index=part.index,
            filename=part.filename,
            kind="email" if part.is_parent else "attachment",
            pages=tuple(m.text for _, m in sorted(page_maps(part.pdf).items())),
        )
        for part in parts
    )
    with _CACHE_LOCK:
        _CACHE[key] = texts
        while len(_CACHE) > _CACHE_SIZE:
            _CACHE.popitem(last=False)
    return texts


def forget() -> None:
    with _CACHE_LOCK:
        _CACHE.clear()


# -- keyword queries ---------------------------------------------------------------


class QueryError(ValueError):
    pass


@dataclasses.dataclass(frozen=True)
class Term:
    label: str  # as typed
    pattern: re.Pattern[str]


@dataclasses.dataclass(frozen=True)
class Alternative:
    include: tuple[Term, ...]
    exclude: tuple[Term, ...]


_TOKEN = re.compile(r'(-?)"([^"]*)"|(\S+)')
MAX_QUERY = 500


def _term(text: str, phrase: bool) -> Term:
    words = text.split()
    if not words:
        raise QueryError("An empty phrase cannot be searched.")
    parts = []
    for word in words:
        prefix = word.endswith("*") and not phrase and len(word) > 1
        core = re.escape(word.rstrip("*") if prefix else word)
        parts.append(core + (r"\w*" if prefix else ""))
    body = r"\s+".join(parts)
    pattern = re.compile(rf"(?<!\w){body}(?!\w)", re.IGNORECASE)
    return Term(f'"{text}"' if phrase else text, pattern)


def parse_query(query: str) -> tuple[Alternative, ...]:
    """``a b "c d" -e OR f`` -> alternatives of terms that must all appear."""
    query = query.strip()
    if len(query) > MAX_QUERY:
        raise QueryError(f"Keep a search under {MAX_QUERY} characters.")
    groups: list[tuple[list[Term], list[Term]]] = [([], [])]
    for match in _TOKEN.finditer(query):
        negate, phrase, word = match.group(1), match.group(2), match.group(3)
        if word == "OR":
            groups.append(([], []))
            continue
        if phrase is not None:
            term, excluded = _term(phrase, True), bool(negate)
        else:
            excluded = word.startswith("-") and len(word) > 1
            term = _term(word[1:] if excluded else word, False)
        groups[-1][1 if excluded else 0].append(term)
    alternatives = tuple(Alternative(tuple(i), tuple(e)) for i, e in groups if i or e)
    if any(not a.include for a in alternatives):
        raise QueryError("Each alternative needs at least one word to look for.")
    return alternatives


# -- smart detectors ---------------------------------------------------------------


def _digits(text: str) -> str:
    return re.sub(r"\D", "", text)


def _luhn(number: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(number)):
        d = int(ch)
        if i % 2:
            d = d * 2 - 9 if d > 4 else d * 2
        total += d
    return total % 10 == 0


def _card(text: str, context: str) -> bool:
    number = _digits(text)
    return 13 <= len(number) <= 19 and number[0] in "3456" and _luhn(number)


def _aba(text: str, context: str) -> bool:
    d = [int(c) for c in _digits(text)]
    if len(d) != 9:
        return False
    total = 3 * (d[0] + d[3] + d[6]) + 7 * (d[1] + d[4] + d[7]) + d[2] + d[5] + d[8]
    return total % 10 == 0 and bool(_ROUTING_WORDS.search(context))


def _iban(text: str, context: str) -> bool:
    raw = re.sub(r"\s", "", text).upper()
    if not 15 <= len(raw) <= 34:
        return False
    moved = raw[4:] + raw[:4]
    number = "".join(str(int(c, 36)) for c in moved)
    return int(number) % 97 == 1


def _ssn(text: str, context: str) -> bool:
    area, group, serial = text[:3], text[4:6], text[7:]
    return (
        area not in ("000", "666")
        and not area.startswith("9")
        and group != "00"
        and serial != "0000"
    )


def _near(words: re.Pattern[str]) -> Callable[[str, str], bool]:
    return lambda text, context: bool(words.search(context))


def _date(text: str, context: str) -> bool:
    for fmt in (
        "%Y-%m-%d",
        "%m/%d/%Y",
        "%m/%d/%y",
        "%B %d, %Y",
        "%b %d, %Y",
        "%d %B %Y",
        "%d %b %Y",
        "%B %d %Y",
        "%b %d %Y",
        "%b. %d, %Y",
    ):
        try:
            datetime.datetime.strptime(re.sub(r"\s+", " ", text.strip()), fmt)
            return True
        except ValueError:
            continue
    return False


def _always(text: str, context: str) -> bool:
    return True


_ROUTING_WORDS = re.compile(r"\b(routing|aba|rtn|transit)\b", re.IGNORECASE)
_ACCOUNT_WORDS = re.compile(
    r"\b(acct|account|a/c|account\s+(no|number|#))\b", re.IGNORECASE
)
_TAX_WORDS = re.compile(r"\b(ein|tin|tax\s*id|employer\s+identification)\b", re.I)
_MONTHS = (
    r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|"
    r"Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\.?"
)


@dataclasses.dataclass(frozen=True)
class Detector:
    kind: str
    label: str
    pattern: re.Pattern[str]
    valid: Callable[[str, str], bool]
    numeric: bool  # a number whose last four digits may be kept visible


_NUM = r"\d{1,3}(?:[,.  ]\d{3})*(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?"
DETECTORS: tuple[Detector, ...] = (
    Detector(
        "money",
        "Money amounts",
        re.compile(
            rf"(?:[$€£¥]\s?(?:{_NUM})(?:\s?(?:k|m|bn|million|billion|thousand)\b)?"
            rf"|(?<![\w.])(?:{_NUM})\s?(?:USD|EUR|GBP|JPY|CHF|CAD|AUD|dollars)\b"
            rf"|\b(?:USD|EUR|GBP|JPY|CHF|CAD|AUD)\s?(?:{_NUM}))",
            re.IGNORECASE,
        ),
        _always,
        False,
    ),
    Detector(
        "percent",
        "Percentages",
        re.compile(r"(?<![\w.])\d+(?:[.,]\d+)?\s?(?:%|percent\b|per\s+cent\b)", re.I),
        _always,
        False,
    ),
    Detector(
        "card",
        "Card numbers",
        re.compile(r"(?<!\d)\d(?:[ -]?\d){12,18}(?!\d)"),
        _card,
        True,
    ),
    Detector(
        "routing",
        "Bank routing numbers (US)",
        re.compile(r"(?<!\d)\d{9}(?!\d)"),
        _aba,
        True,
    ),
    Detector(
        "iban",
        "IBANs",
        re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,3})?\b"),
        _iban,
        True,
    ),
    Detector(
        "account",
        "Account numbers",
        re.compile(r"(?<![\w-])\d(?:[ -]?\d){5,16}(?![\w-])"),
        _near(_ACCOUNT_WORDS),
        True,
    ),
    Detector(
        "ssn",
        "Social Security numbers (US)",
        re.compile(r"(?<![\d-])\d{3}-\d{2}-\d{4}(?![\d-])"),
        _ssn,
        True,
    ),
    Detector(
        "tax_id",
        "Tax ID numbers (US EIN)",
        re.compile(r"(?<![\d-])\d{2}-\d{7}(?![\d-])"),
        _near(_TAX_WORDS),
        True,
    ),
    Detector(
        "phone",
        "Phone numbers",
        re.compile(
            r"(?<![\w+])(?:\+\d{1,3}[ .-]?)?(?:\(\d{3}\)\s?|\d{3}[ .-])\d{3}[ .-]\d{4}(?!\d)"
        ),
        _always,
        True,
    ),
    Detector(
        "email",
        "Email addresses",
        re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b"),
        _always,
        False,
    ),
    Detector(
        "date",
        "Dates",
        re.compile(
            rf"\b(?:\d{{4}}-\d{{2}}-\d{{2}}|\d{{1,2}}/\d{{1,2}}/\d{{2,4}}"
            rf"|{_MONTHS}\s+\d{{1,2}},?\s+\d{{4}}|\d{{1,2}}\s+{_MONTHS}\s+\d{{4}})\b"
        ),
        _date,
        False,
    ),
)
BY_KIND = {d.kind: d for d in DETECTORS}
_CONTEXT = 40  # characters before a match that a context word may sit in


def detect(text: str, kinds: list[str]) -> Iterator[tuple[str, int, int]]:
    """``(kind, start, end)`` for every valid match of the chosen detectors."""
    for kind in kinds:
        detector = BY_KIND[kind]
        for match in detector.pattern.finditer(text):
            context = text[max(0, match.start() - _CONTEXT) : match.start()]
            if detector.valid(match.group(0), context):
                yield kind, match.start(), match.end()


def keep_last_four(text: str, start: int, end: int) -> int:
    """The end of a span that leaves its last four digits visible (``start`` if <5)."""
    seen = 0
    for i in range(end - 1, start - 1, -1):
        if text[i].isdigit():
            seen += 1
            if seen == 4:
                return max(start, i)
    return start


# -- running a search --------------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class Hit:
    part: int
    page: int
    start: int
    end: int
    kind: str  # "keyword" or a detector kind
    label: str  # the term or the detector's name
    text: str
    before: str
    after: str


def _hits_in(
    texts: tuple[PartText, ...], term_or_kind: Term | str
) -> Iterator[tuple[int, int, int, int, str, str]]:
    for part in texts:
        for number, text in enumerate(part.pages):
            if isinstance(term_or_kind, Term):
                for m in term_or_kind.pattern.finditer(text):
                    yield (
                        part.index,
                        number,
                        m.start(),
                        m.end(),
                        "keyword",
                        term_or_kind.label,
                    )
            else:
                for kind, start, end in detect(text, [term_or_kind]):
                    yield part.index, number, start, end, kind, BY_KIND[kind].label


def _found(texts: tuple[PartText, ...], term: Term) -> bool:
    return any(term.pattern.search(page) for part in texts for page in part.pages)


def match_document(
    texts: tuple[PartText, ...],
    alternatives: tuple[Alternative, ...],
    kinds: list[str],
    limit: int | None = MAX_HITS_PER_DOCUMENT,
) -> list[Hit]:
    """The document's hits (the first ``limit``; all when None), or [] when it does not match."""
    raw: list[tuple[int, int, int, int, str, str]] = []
    if alternatives:
        matched = [
            a
            for a in alternatives
            if all(_found(texts, t) for t in a.include)
            and not any(_found(texts, t) for t in a.exclude)
        ]
        if not matched:
            return []
        for alternative in matched:
            for term in alternative.include:
                raw.extend(_hits_in(texts, term))
    if kinds:
        found = [h for kind in kinds for h in _hits_in(texts, kind)]
        if not found:
            return []
        raw.extend(found)
    pages = {(p.index, n): t for p in texts for n, t in enumerate(p.pages)}
    hits = []
    for part, page, start, end, kind, label in sorted(set(raw))[:limit]:
        text = pages[(part, page)]
        hits.append(
            Hit(
                part=part,
                page=page,
                start=start,
                end=end,
                kind=kind,
                label=label,
                text=text[start:end],
                before=text[max(0, start - SNIPPET) : start],
                after=text[end : end + SNIPPET],
            )
        )
    return hits


# -- redaction proposals -----------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class Proposal:
    part: int
    page: int
    x0: float
    y0: float
    x1: float
    y1: float
    kind: str
    text: str  # what the box covers, for the person reviewing it


def proposals(
    pdfs: dict[int, bytes], hits: list[Hit], keep_last_digits: bool
) -> list[Proposal]:
    """Boxes over every hit, on the part PDFs the hits came from (``{part: pdf}``).

    With ``keep_last_digits``, a number found by a numeric detector keeps its last four
    digits visible (as Fed. R. Civ. P. 5.2(a) asks of account and identity numbers in
    filings); a number too short to keep four of is not proposed.
    """
    wanted: dict[int, set[int]] = {}
    for hit in hits:
        wanted.setdefault(hit.part, set()).add(hit.page)
    maps = {
        part: page_maps(pdfs[part], sorted(pages)) for part, pages in wanted.items()
    }
    sizes = {part: imaging.page_sizes(pdfs[part]) for part in wanted}
    out: list[Proposal] = []
    seen: set[tuple] = set()
    for hit in hits:
        page = maps[hit.part][hit.page]
        start, end = hit.start, hit.end
        if page.text[start:end] != hit.text:
            continue  # the rendering changed since the search: search again
        detector = BY_KIND.get(hit.kind)
        if keep_last_digits and detector is not None and detector.numeric:
            end = keep_last_four(page.text, start, end)
            if end <= start:
                continue
        width, height = sizes[hit.part][hit.page]
        for x0, y0, x1, y1 in boxes_for(page, start, end):
            box = (
                hit.part,
                hit.page,
                round(max(0.0, x0), 2),
                round(max(0.0, y0), 2),
                round(min(width, x1), 2),
                round(min(height, y1), 2),
            )
            if box in seen or box[4] - box[2] < 2 or box[5] - box[3] < 2:
                continue
            seen.add(box)
            out.append(Proposal(*box, kind=hit.kind, text=page.text[start:end]))
    return out
