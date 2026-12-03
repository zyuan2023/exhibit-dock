"""Burned-in redactions: what is under a box is gone from the file, not just hidden.

A black rectangle drawn over text is not a redaction: the text stays in the content
stream and any reader can copy it out. So a page with boxes is rebuilt from scratch:

* the page is rasterized (pdfium, MediaBox, unrotated) and the boxes are painted
  solid black into the pixels, with the reason in white small caps when it fits;
* the new page holds only that image plus an invisible (render mode 3) text layer
  made from the characters whose box does not touch any redaction box (grown by
  0.5 pt), so the rest of the page stays searchable;
* the original content stream, fonts, annotations and document metadata (/Info, XMP)
  are not carried over. Pages without boxes keep their content stream byte for byte;
  only what could carry another page's content is taken off them: annotations
  (flattened, as ``imaging.stamp`` does) and image/form XObjects their content never
  draws (scanners often give every page one shared resource dictionary holding every
  page's scan, so a kept page would otherwise carry the redacted page's image).
  Objects nothing references any more are dropped from the file (``imaging.finish``).

``verify`` re-reads the result the way an opposing party would (text extraction,
rendering, the page objects drawn over each box, annotations) and reports every way a
box leaks. It runs on the burned PDF and again on the Bates-stamped one, so a visible
object away from every box (the stamp) is allowed; over a box only the page image and
invisible text are.
``text_under`` reads what a box covers in the ORIGINAL, for the redaction log.
Output is deterministic: same PDF, same boxes, same bytes.
"""

import dataclasses
import functools
import hashlib
import io
import math

import pypdf
import pypdfium2
import pypdfium2.raw as pdfium_c
from PIL import Image
from PIL import ImageDraw
from PIL import ImageFont
from pypdf import generic
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfgen import canvas

from exhibit_dock.backend import imaging
from exhibit_dock.backend import render

REASONS: tuple[str, ...] = (
    "Attorney-client privilege",
    "Work product",
    "Personal information",
    "Confidential commercial information",
    "Third-party privacy",
    "Non-responsive",
)
GROW = 0.5  # points: a character this close to a box is removed with it
_LABEL_SIZES = (7.0, 6.0, 5.0)  # cap height of the reason label, points
_LABEL_PAD = 1.5
_LABEL_MARGIN = 1.5  # verify ignores this much around the label (anti-aliasing)
_SMALL = 0.78  # small-caps size of a lower-case letter
_REF = 20  # px per point at which the label is laid out and drawn
_CAP_EM = 0.72  # cap height of the label font as a fraction of its em
_VERIFY_DPI = 100
_BLACK = 64  # a pixel at or below this grey level counts as black


@dataclasses.dataclass(frozen=True)
class Box:
    page: int  # 0-based page of the part PDF
    x0: float  # PDF points, origin bottom-left of the MediaBox, x0 < x1, y0 < y1
    y0: float
    x1: float
    y1: float
    reason: str


@dataclasses.dataclass(frozen=True)
class Burned:
    pdf: bytes
    page_text: list[str]


@dataclasses.dataclass(frozen=True)
class _Label:
    """Where the reason goes inside its box, in points (left, baseline, size per char)."""

    x: float
    baseline: float
    width: float
    cap: float
    glyphs: tuple[tuple[str, float], ...]  # (upper-case glyph, size in points)


def _touches(char: imaging.Char, box: Box, grow: float = GROW) -> bool:
    x0, y0, x1, y1 = box.x0 - grow, box.y0 - grow, box.x1 + grow, box.y1 + grow
    if char.x1 > char.x0 and char.y1 > char.y0:
        return char.x0 < x1 and char.x1 > x0 and char.y0 < y1 and char.y1 > y0
    return x0 <= char.origin_x <= x1 and y0 <= char.origin_y <= y1


def _centre_inside(char: imaging.Char, box: Box) -> bool:
    cx, cy = (char.x0 + char.x1) / 2, (char.y0 + char.y1) / 2
    return box.x0 < cx < box.x1 and box.y0 < cy < box.y1


def text_under(pdf: bytes, boxes: list[Box]) -> list[str]:
    out: list[str] = []
    with imaging.pdfium_document(pdf) as document:
        cache: dict[int, list[imaging.Char]] = {}
        for box in boxes:
            if box.page not in cache:
                cache[box.page] = imaging.chars(document[box.page])
            covered = [c for c in cache[box.page] if _touches(c, box)]
            out.append(
                "\n".join(imaging.line_text(line) for line in imaging.lines(covered))
            )
    return out


@functools.lru_cache(maxsize=8)
def _font(pixels: int) -> ImageFont.FreeTypeFont | None:
    font = ImageFont.load_default(size=pixels)
    return font if isinstance(font, ImageFont.FreeTypeFont) else None


def _em(size: float) -> int:
    """Pixel size of the reference font for a glyph of cap height ``size`` points."""
    return max(1, round(size * _REF / _CAP_EM))


def _label(box: Box) -> _Label | None:
    """The reason in small caps, centred, at the largest size that fits; None when none fits.

    Measured on the reference raster (``_REF`` px per point), so the layout in points is
    the same whatever dpi the page is burned at, and ``verify`` can find it again.
    """
    reason = " ".join(box.reason.split())
    if not reason or _font(_em(_LABEL_SIZES[0])) is None:
        return None
    for cap in _LABEL_SIZES:
        glyphs = tuple(
            (ch.upper(), cap * (_SMALL if ch.islower() else 1.0)) for ch in reason
        )
        width = sum(_advance(ch, size) for ch, size in glyphs) / _REF
        if (
            width + 2 * _LABEL_PAD <= box.x1 - box.x0
            and cap + 2 * _LABEL_PAD <= box.y1 - box.y0
        ):
            x = (box.x0 + box.x1 - width) / 2
            baseline = (box.y0 + box.y1 - cap) / 2
            return _Label(x, baseline, width, cap, glyphs)
    return None


def _advance(ch: str, size: float) -> float:
    font = _font(_em(size))
    return font.getlength(ch) if font is not None else 0.0


def _label_mask(label: _Label) -> Image.Image:
    """The label drawn white-on-black at the reference scale, from cap+ascent to descent."""
    top = label.cap * 1.15  # points above the baseline
    depth = label.cap * 0.3  # points below it
    mask = Image.new(
        "L", (math.ceil(label.width * _REF), math.ceil((top + depth) * _REF)), 0
    )
    draw = ImageDraw.Draw(mask)
    x = 0.0
    for ch, size in label.glyphs:
        font = _font(_em(size))
        if font is None:
            break
        draw.text((x, top * _REF), ch, fill=255, font=font, anchor="ls")
        x += font.getlength(ch)
    return mask


def _paint(image: Image.Image, boxes: list[Box], height: float, dpi: int) -> None:
    """Black boxes and white labels straight into the pixels."""
    scale = dpi / 72
    draw = ImageDraw.Draw(image)
    black = 0 if image.mode == "L" else (0, 0, 0)
    white = 255 if image.mode == "L" else (255, 255, 255)
    for box in boxes:
        left = math.floor(box.x0 * scale)
        top = math.floor((height - box.y1) * scale)
        right = math.ceil(box.x1 * scale) - 1
        bottom = math.ceil((height - box.y0) * scale) - 1
        draw.rectangle((left, top, right, bottom), fill=black)
    for box in boxes:
        label = _label(box)
        if label is None:
            continue
        mask = _label_mask(label)
        target = (
            max(1, round(mask.width * scale / _REF)),
            max(1, round(mask.height * scale / _REF)),
        )
        mask = mask.resize(target, Image.Resampling.LANCZOS)
        left = round(label.x * scale)
        top = round((height - label.baseline - label.cap * 1.15) * scale)
        image.paste(white, (left, top, left + mask.width, top + mask.height), mask)


def _text_layer(pdf: canvas.Canvas, runs: list[list[imaging.Char]]) -> None:
    """Invisible text: one string per run, starting on the run's first original origin
    and horizontally scaled (Tz) to end where the original run ended.

    Placing glyphs one by one (a text matrix or char spacing per glyph) makes pdfium's
    extraction split a line into single letters once a line has a gap, so a run is
    shown as one string and the run boundary falls at each gap instead.
    """
    fonts = render.fonts()
    text = pdf.beginText()
    text.setTextRenderMode(3)
    for run in runs:
        glyphs = "".join(char.text for char in run)
        if not fonts.unicode:
            glyphs = glyphs.encode("latin-1", errors="replace").decode("latin-1")
        size = round(run[0].size, 2)
        text.setFont(fonts.regular, size)
        natural = pdfmetrics.stringWidth(glyphs, fonts.regular, size)
        wanted = run[-1].origin_x + run[-1].advance - run[0].origin_x
        scale = 100.0 if natural <= 0 or wanted <= 0 else 100.0 * wanted / natural
        text.setHorizScale(round(min(max(scale, 20.0), 500.0), 2))
        text.setTextOrigin(round(run[0].origin_x, 3), round(run[0].origin_y, 3))
        text.textOut(glyphs)
    pdf.drawText(text)


def _runs(
    lines: list[list[imaging.Char]], removed: set[int]
) -> list[list[imaging.Char]]:
    """The kept characters of each line as runs: a run ends where a character was
    removed (so a stretched run never spans a box, however narrow), where the gap is
    wider than an em (a table column) and where the font size changes.

    ``removed`` holds the ``id()`` of the characters under a box.
    """
    runs: list[list[imaging.Char]] = []
    for line in lines:
        current: list[imaging.Char] = []
        for char in line:
            if id(char) in removed:
                if current:
                    runs.append(current)
                current = []
                continue
            if current:
                previous = current[-1]
                gap = char.origin_x - previous.origin_x - previous.advance
                if gap > max(char.size, 1.0) or abs(char.size - previous.size) > 0.01:
                    runs.append(current)
                    current = []
            current.append(char)
        if current:
            runs.append(current)
    return runs


def _burn_page(page: pypdfium2.PdfPage, boxes: list[Box], dpi: int) -> bytes:
    """One rebuilt page as a one-page PDF (caller holds the pdfium lock)."""
    left, bottom, right, top = page.get_mediabox()
    width, height = right - left, top - bottom
    found = imaging.chars(page)
    removed = {id(c) for c in found if any(_touches(c, b) for b in boxes)}
    image = imaging.raster(page, dpi)
    if not imaging.is_colour(image):
        image = image.convert("L")
    _paint(image, boxes, height, dpi)
    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=(width, height), invariant=1)
    pdf.drawImage(ImageReader(image), 0, 0, width, height)
    _text_layer(pdf, _runs(imaging.lines(found), removed))
    pdf.showPage()
    pdf.save()
    return buffer.getvalue()


def burn_in(pdf: bytes, boxes: list[Box], dpi: int = 300) -> Burned:
    reader = pypdf.PdfReader(io.BytesIO(pdf))
    by_page: dict[int, list[Box]] = {}
    for box in boxes:
        if not 0 <= box.page < len(reader.pages):
            raise ValueError(
                f"box on page {box.page + 1} of a {len(reader.pages)}-page PDF"
            )
        if not (box.x0 < box.x1 and box.y0 < box.y1):
            raise ValueError("box needs x0 < x1 and y0 < y1")
        by_page.setdefault(box.page, []).append(box)
    rebuilt: dict[int, bytes] = {}
    with imaging.pdfium_document(pdf) as document:
        for index, page_boxes in sorted(by_page.items()):
            rebuilt[index] = _burn_page(document[index], page_boxes, dpi)
    writer = pypdf.PdfWriter()
    for index, source in enumerate(reader.pages):
        if index not in rebuilt:
            kept = writer.add_page(source)
            imaging.flatten_annotations(writer, kept)
            _drop_unused_xobjects(kept)
            continue
        page = writer.add_page(pypdf.PdfReader(io.BytesIO(rebuilt[index])).pages[0])
        rotation = int(source.get("/Rotate", 0) or 0) % 360
        if rotation:
            page[generic.NameObject("/Rotate")] = generic.NumberObject(rotation)
        media, crop = source.mediabox, source.cropbox
        if [float(v) for v in crop] != [float(v) for v in media]:
            page.cropbox = generic.RectangleObject(
                [
                    float(crop.left) - float(media.left),
                    float(crop.bottom) - float(media.bottom),
                    float(crop.right) - float(media.left),
                    float(crop.top) - float(media.bottom),
                ]
            )
    seed = hashlib.sha256(pdf).digest() + repr((sorted(map(repr, boxes)), dpi)).encode()
    out = imaging.finish(writer, seed)
    return Burned(pdf=out, page_text=imaging.page_text(out))


def _drop_unused_xobjects(page: pypdf.PageObject) -> None:
    """Give the page its own /XObject dictionary holding only what its content draws.

    Left alone when every entry is used, so an ordinary page stays as it was.
    """
    resources = page.get("/Resources")
    resources = resources.get_object() if resources is not None else None
    if not isinstance(resources, generic.DictionaryObject):
        return
    xobjects = resources.get("/XObject")
    xobjects = xobjects.get_object() if xobjects is not None else None
    if not isinstance(xobjects, generic.DictionaryObject):
        return
    contents = page.get_contents()
    used: set[str] = set()
    if contents is not None:
        for operands, operator in contents.operations:
            if operator == b"Do" and operands:
                used.add(str(operands[0]))
    if used >= set(xobjects):
        return
    for name in used:
        drawn = xobjects.get(name)
        drawn = drawn.get_object() if drawn is not None else None
        if (
            isinstance(drawn, generic.DictionaryObject)
            and drawn.get("/Subtype") == "/Form"
            and "/Resources" not in drawn
        ):
            return  # a form that borrows the page's resources: leave them whole
    own = generic.DictionaryObject(
        {generic.NameObject(k): v for k, v in xobjects.items() if k in used}
    )
    copy = generic.DictionaryObject(resources)
    copy[generic.NameObject("/XObject")] = own
    page[generic.NameObject("/Resources")] = copy


def verify(burned: bytes, boxes: list[Box]) -> list[str]:
    problems: list[str] = []
    reader = pypdf.PdfReader(io.BytesIO(burned))
    for index, page in enumerate(reader.pages):
        if page.get("/Annots"):
            problems.append(f"page {index + 1}: carries annotations")
    by_page: dict[int, list[Box]] = {}
    for box in boxes:
        if not 0 <= box.page < len(reader.pages):
            problems.append(
                f"box on page {box.page + 1}: the PDF has {len(reader.pages)} pages"
            )
        else:
            by_page.setdefault(box.page, []).append(box)
    with imaging.pdfium_document(burned) as document:
        for index, page_boxes in sorted(by_page.items()):
            problems.extend(_object_problems(document[index], index, page_boxes))
            found = imaging.chars(document[index])
            height = (
                document[index].get_mediabox()[3] - document[index].get_mediabox()[1]
            )
            image = imaging.raster(document[index], _VERIFY_DPI, grayscale=True)
            for box in page_boxes:
                where = f"page {index + 1} box {box.x0:.0f},{box.y0:.0f}-{box.x1:.0f},{box.y1:.0f}"
                inside = [c for c in found if _centre_inside(c, box)]
                if inside:
                    text = "".join(c.text for c in inside)[:40]
                    problems.append(
                        f"{where}: extractable text inside the box ({text!r})"
                    )
                if not _is_black(image, box, height):
                    problems.append(
                        f"{where}: the box is not solid black when rendered"
                    )
    return problems


def _is_black(image: Image.Image, box: Box, height: float) -> bool:
    scale = _VERIFY_DPI / 72
    inset = 1.0  # point: anti-aliasing at the box edge
    region = (
        math.ceil((box.x0 + inset) * scale),
        math.ceil((height - box.y1 + inset) * scale),
        math.floor((box.x1 - inset) * scale),
        math.floor((height - box.y0 - inset) * scale),
    )
    if region[2] <= region[0] or region[3] <= region[1]:
        return True  # too small to judge at this resolution
    crop = image.crop(region)
    label = _label(box)
    if label is not None:
        draw = ImageDraw.Draw(crop)
        lx0 = (label.x - _LABEL_MARGIN) * scale - region[0]
        lx1 = (label.x + label.width + _LABEL_MARGIN) * scale - region[0]
        ly0 = (
            height - label.baseline - label.cap * 1.15 - _LABEL_MARGIN
        ) * scale - region[1]
        ly1 = (
            height - label.baseline + _LABEL_MARGIN + label.cap * 0.3
        ) * scale - region[1]
        draw.rectangle((lx0, ly0, lx1, ly1), fill=0)
    return sum(crop.histogram()[_BLACK + 1 :]) == 0


_KINDS = {
    pdfium_c.FPDF_PAGEOBJ_TEXT: "visible text",
    pdfium_c.FPDF_PAGEOBJ_PATH: "a vector shape",
    pdfium_c.FPDF_PAGEOBJ_IMAGE: "a second image",
    pdfium_c.FPDF_PAGEOBJ_SHADING: "a shading",
    pdfium_c.FPDF_PAGEOBJ_FORM: "a form XObject",
}


def _object_problems(
    page: pypdfium2.PdfPage, index: int, boxes: list[Box]
) -> list[str]:
    """Over a box a burned page draws its one page image and invisible text, nothing else.

    A black shape over live text or over an image is the classic fake redaction: the
    pixels look right and the content is still in the file. Objects away from every
    box (the Bates stamp in the bottom inch) are not this check's business.
    (Caller holds the pdfium lock.)
    """
    left, bottom, _right, _top = page.get_mediabox()
    problems: list[str] = []
    images = 0
    for obj in page.get_objects(max_depth=0):
        x0, y0, x1, y1 = obj.get_bounds()
        x0, y0, x1, y1 = x0 - left, y0 - bottom, x1 - left, y1 - bottom
        over = [b for b in boxes if x0 < b.x1 and x1 > b.x0 and y0 < b.y1 and y1 > b.y0]
        if not over:
            continue
        kind = pdfium_c.FPDFPageObj_GetType(obj)
        if kind == pdfium_c.FPDF_PAGEOBJ_TEXT:
            if pdfium_c.FPDFTextObj_GetTextRenderMode(obj) == 3:
                continue
        elif kind == pdfium_c.FPDF_PAGEOBJ_IMAGE:
            images += 1
            if images == 1:
                continue
        box = over[0]
        problems.append(
            f"page {index + 1} box {box.x0:.0f},{box.y0:.0f}-{box.x1:.0f},{box.y1:.0f}: "
            f"{_KINDS.get(kind, 'another object')} drawn over the box"
        )
    return problems
