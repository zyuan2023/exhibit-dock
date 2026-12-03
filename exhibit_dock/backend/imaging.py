"""Page geometry, previews, Bates stamps, page images and page text for a production.

Everything here is bytes in, bytes out, and deterministic: the same PDF and the same
labels give the same bytes, so a rebuilt production volume hashes the same.

* Coordinates follow the PDF: points, origin at the bottom-left of the MediaBox,
  page rotation NOT applied. ``page_sizes`` and ``page_png`` use that same frame,
  so a box drawn on the preview is a box in the PDF (``redaction.Box``).
* ``stamp`` writes the Bates number bottom right and the designation bottom left,
  both inside the bottom inch that ``render`` keeps clear. It flattens every
  annotation and form widget first (an appearance is drawn into the page, the
  annotation itself is removed). Why: a production copy carries no live links,
  comments or editable fields; a widget's printed value must stay visible.
* ``page_images`` makes the one-image-per-page set a load file points at: 1-bit
  CCITT G4 TIFF for a black-and-white page, JPEG for a page with colour, 300 dpi.
* pdfium is not thread-safe, so every pdfium call holds ``_PDFIUM``.
"""

import contextlib
import ctypes
import dataclasses
import hashlib
import io
import threading
from collections.abc import Iterator

import pypdf
import pypdfium2
import pypdfium2.raw as pdfium_c
from PIL import Image
from PIL import ImageChops
from pypdf import generic
from reportlab.lib import units
from reportlab.pdfgen import canvas

STAMP_FONT = "Helvetica"
STAMP_SIZE = 9.5
STAMP_BASELINE = 0.4 * units.inch  # inside the bottom inch
STAMP_SIDE = 0.5 * units.inch
JPEG_QUALITY = 85
PRODUCER = "exhibit_dock"
# A page counts as colour when more than this many pixels have channels this far apart
# (anti-aliased black text renders grey, never coloured).
_COLOUR_SPREAD = 40
_COLOUR_PIXELS = 50

_PDFIUM = threading.RLock()


@dataclasses.dataclass(frozen=True)
class PageImage:
    data: bytes
    ext: str  # "tif" (1-bit CCITT G4) or "jpg" (colour)


@dataclasses.dataclass(frozen=True)
class Char:
    """One character as pdfium reads it, in MediaBox-relative points."""

    text: str
    x0: float
    y0: float
    x1: float
    y1: float
    origin_x: float
    origin_y: float
    size: float
    advance: float  # width of pdfium's loose box: the glyph's advance, not its ink


@contextlib.contextmanager
def pdfium_document(pdf: bytes) -> Iterator[pypdfium2.PdfDocument]:
    """The PDF opened in pdfium under the module lock, closed afterwards."""
    with _PDFIUM:
        document = pypdfium2.PdfDocument(pdf)
        try:
            yield document
        finally:
            document.close()


def page_sizes(pdf: bytes) -> list[tuple[float, float]]:
    reader = pypdf.PdfReader(io.BytesIO(pdf))
    return [(float(p.mediabox.width), float(p.mediabox.height)) for p in reader.pages]


def raster(page: pypdfium2.PdfPage, dpi: int, grayscale: bool = False) -> Image.Image:
    """The whole MediaBox, unrotated, at ``dpi`` (caller holds the pdfium lock).

    The page's own rotation and CropBox are reset on pdfium's in-memory copy so the
    pixels line up with MediaBox points.
    """
    left, bottom, right, top = page.get_mediabox()
    page.set_cropbox(left, bottom, right, top)
    page.set_rotation(0)
    bitmap = page.render(scale=dpi / 72, grayscale=grayscale, may_draw_forms=False)
    image = bitmap.to_pil().convert("L" if grayscale else "RGB")
    return _fit(image, right - left, top - bottom, dpi)


def _fit(image: Image.Image, width: float, height: float, dpi: int) -> Image.Image:
    """Exactly ``round(points * dpi / 72)`` pixels each way.

    pdfium rounds the bitmap size up, so a Letter page at 300 dpi can come out
    2550 x 3301; a production image is expected at 2550 x 3300. The extra edge row or
    column is cut (or a missing one padded white).
    """
    size = (max(1, round(width * dpi / 72)), max(1, round(height * dpi / 72)))
    if image.size == size:
        return image
    fitted = Image.new(image.mode, size, "white")
    fitted.paste(
        image.crop((0, 0, min(size[0], image.width), min(size[1], image.height)))
    )
    return fitted


def page_png(pdf: bytes, page: int, dpi: int = 110) -> bytes:
    with pdfium_document(pdf) as document:
        image = raster(document[page], dpi)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", dpi=(dpi, dpi))
    return buffer.getvalue()


def _char(textpage, index: int, left: float, bottom: float, code: int) -> Char:  # noqa: ANN001
    """The character at ``index`` in MediaBox-relative points (pdfium lock held)."""
    x, y = ctypes.c_double(), ctypes.c_double()
    l, b, r, t = textpage.get_charbox(index)
    loose_l, _lb, loose_r, _lt = textpage.get_charbox(index, loose=True)
    if not pdfium_c.FPDFText_GetCharOrigin(textpage, index, x, y):
        x.value, y.value = l, b
    return Char(
        text=chr(code),
        x0=l - left,
        y0=b - bottom,
        x1=r - left,
        y1=t - bottom,
        origin_x=x.value - left,
        origin_y=y.value - bottom,
        size=float(pdfium_c.FPDFText_GetFontSize(textpage, index)) or 10.0,
        advance=max(loose_r - loose_l, 0.0),
    )


def chars(page: pypdfium2.PdfPage) -> list[Char]:
    """Every real character on the page (caller holds the pdfium lock).

    Generated characters (spaces and line breaks pdfium infers) are left out: the
    reader infers them again from the positions.
    """
    left, bottom, _right, _top = page.get_mediabox()
    textpage = page.get_textpage()
    found: list[Char] = []
    try:
        for index in range(textpage.count_chars()):
            if pdfium_c.FPDFText_IsGenerated(textpage, index) == 1:
                continue
            code = pdfium_c.FPDFText_GetUnicode(textpage, index)
            if code in (0, 0xFFFE, 0xFFFF) or chr(code) in "\r\n":
                continue
            found.append(_char(textpage, index, left, bottom, code))
    finally:
        textpage.close()
    return found


def text_map(page: pypdfium2.PdfPage) -> tuple[str, list[Char | None]]:
    """The page's text as pdfium reads it, and the character behind each position.

    Spaces and line breaks pdfium infers from the layout map to None; ``\\r\\n``
    becomes one ``\\n``. The text is what a reader copying from the page gets, so a
    search over it matches what the other side will search (caller holds the lock).
    """
    left, bottom, _right, _top = page.get_mediabox()
    textpage = page.get_textpage()
    text: list[str] = []
    under: list[Char | None] = []
    try:
        for index in range(textpage.count_chars()):
            code = pdfium_c.FPDFText_GetUnicode(textpage, index)
            if code in (0, 0xFFFE, 0xFFFF) or chr(code) == "\r":
                continue
            if chr(code) == "\n" or pdfium_c.FPDFText_IsGenerated(textpage, index) == 1:
                text.append(chr(code))
                under.append(None)
                continue
            text.append(chr(code))
            under.append(_char(textpage, index, left, bottom, code))
    finally:
        textpage.close()
    return "".join(text), under


def lines(found: list[Char]) -> list[list[Char]]:
    """Characters grouped into lines by baseline, top line first, left to right."""
    grouped: list[list[Char]] = []
    for char in sorted(found, key=lambda c: (-c.origin_y, c.origin_x)):
        if grouped and abs(grouped[-1][0].origin_y - char.origin_y) <= 0.3 * max(
            char.size, 1.0
        ):
            grouped[-1].append(char)
        else:
            grouped.append([char])
    return [sorted(line, key=lambda c: c.origin_x) for line in grouped]


def line_text(line: list[Char]) -> str:
    """One line's text, with a space where the gap between characters asks for one."""
    out: list[str] = []
    previous: Char | None = None
    for char in line:
        if (
            previous is not None
            and not char.text.isspace()
            and not previous.text.isspace()
            and char.x0 - previous.x1 > 0.15 * char.size
        ):
            out.append(" ")
        out.append(char.text)
        previous = char
    return "".join(out).strip()


def _extract(page: pypdfium2.PdfPage) -> str:
    textpage = page.get_textpage()
    try:
        text: str = textpage.get_text_range()
    finally:
        textpage.close()
    return text.replace("\r\n", "\n").replace("\r", "\n")


def page_text(pdf: bytes) -> list[str]:
    with pdfium_document(pdf) as document:
        return [_extract(document[i]) for i in range(len(document))]


def page_images(pdf: bytes, dpi: int = 300) -> list[PageImage]:
    images: list[PageImage] = []
    with pdfium_document(pdf) as document:
        for index in range(len(document)):
            # As the page is seen: its rotation and CropBox apply.
            page = document[index]
            bitmap = page.render(scale=dpi / 72, may_draw_forms=False)
            width, height = page.get_size()
            image = _fit(bitmap.to_pil().convert("RGB"), width, height, dpi)
            images.append(_encode(image, dpi))
    return images


def is_colour(image: Image.Image) -> bool:
    red, green, blue = image.convert("RGB").split()
    spread = ImageChops.lighter(
        ImageChops.lighter(
            ImageChops.difference(red, green), ImageChops.difference(green, blue)
        ),
        ImageChops.difference(red, blue),
    )
    histogram = spread.histogram()
    return sum(histogram[_COLOUR_SPREAD:]) > _COLOUR_PIXELS


def _encode(image: Image.Image, dpi: int) -> PageImage:
    buffer = io.BytesIO()
    if is_colour(image):
        image.save(buffer, format="JPEG", quality=JPEG_QUALITY, dpi=(dpi, dpi))
        return PageImage(buffer.getvalue(), "jpg")
    bilevel = image.convert("L").point(lambda v: 255 if v >= 160 else 0).convert("1")
    bilevel.save(buffer, format="TIFF", compression="group4", dpi=(dpi, dpi))
    return PageImage(buffer.getvalue(), "tif")


def finish(writer: pypdf.PdfWriter, seed: bytes) -> bytes:
    """Fixed metadata and a /ID derived from ``seed``: identical inputs, identical bytes."""
    # Objects nothing points at any more (dropped annotations, their field values and
    # link targets, a replaced page's resources) would still be written: remove them.
    writer.compress_identical_objects(remove_identicals=False, remove_orphans=True)
    writer.add_metadata({"/Producer": PRODUCER})
    digest = hashlib.sha256(seed).digest()[:16]
    writer._ID = generic.ArrayObject(
        [generic.ByteStringObject(digest), generic.ByteStringObject(digest)]
    )
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def stamp(pdf: bytes, labels: list[str], designation: str = "") -> bytes:
    reader = pypdf.PdfReader(io.BytesIO(pdf))
    if len(labels) != len(reader.pages):
        raise ValueError(f"{len(labels)} labels for {len(reader.pages)} pages")
    writer = pypdf.PdfWriter()
    for index, source in enumerate(reader.pages):
        page = writer.add_page(source)
        flatten_annotations(writer, page)
        _stamp_page(page, labels[index], designation)
    seed = hashlib.sha256(pdf).digest() + repr((labels, designation)).encode()
    return finish(writer, seed)


def _stamp_page(page: pypdf.PageObject, label: str, designation: str) -> None:
    box = page.mediabox
    width, height = float(box.width), float(box.height)
    rotation = int(page.get("/Rotate", 0) or 0) % 360
    # Draw on the page as it is seen, then map back into unrotated user space.
    seen_w, seen_h = (height, width) if rotation in (90, 270) else (width, height)
    buffer = io.BytesIO()
    overlay = canvas.Canvas(buffer, pagesize=(seen_w, seen_h), invariant=1)
    overlay.setFillColorRGB(0, 0, 0)
    overlay.setFont(STAMP_FONT, STAMP_SIZE)
    if label:
        overlay.drawRightString(seen_w - STAMP_SIDE, STAMP_BASELINE, _latin(label))
    if designation:
        overlay.drawString(STAMP_SIDE, STAMP_BASELINE, _latin(designation))
    overlay.showPage()
    overlay.save()
    stamp_page = pypdf.PdfReader(io.BytesIO(buffer.getvalue())).pages[0]
    matrix = {
        0: (1, 0, 0, 1, 0, 0),
        90: (0, 1, -1, 0, width, 0),
        180: (-1, 0, 0, -1, width, height),
        270: (0, -1, 1, 0, 0, height),
    }.get(rotation, (1, 0, 0, 1, 0, 0))
    a, b, c, d, e, f = matrix
    transform = pypdf.Transformation(
        (a, b, c, d, e + float(box.left), f + float(box.bottom))
    )
    page.merge_transformed_page(stamp_page, transform, over=True, expand=False)


def _latin(text: str) -> str:
    return text.encode("latin-1", errors="replace").decode("latin-1")


def flatten_annotations(writer: pypdf.PdfWriter, page: pypdf.PageObject) -> None:
    """Draw each visible annotation's normal appearance into the page, then drop them all."""
    annots = page.get("/Annots")
    if annots is None:
        return
    drawn: list[str] = []
    resources = page.get("/Resources")
    resources = resources.get_object() if resources is not None else None
    if not isinstance(resources, generic.DictionaryObject):
        resources = generic.DictionaryObject()
        page[generic.NameObject("/Resources")] = resources
    xobjects = resources.get("/XObject")
    xobjects = xobjects.get_object() if xobjects is not None else None
    if not isinstance(xobjects, generic.DictionaryObject):
        xobjects = generic.DictionaryObject()
        resources[generic.NameObject("/XObject")] = xobjects
    for position, ref in enumerate(annots.get_object()):
        annot = ref.get_object()
        if not isinstance(annot, generic.DictionaryObject):
            continue
        flags = int(annot.get("/F", 0) or 0)
        if flags & (2 | 32) or annot.get("/Subtype") == "/Popup":
            continue  # hidden or no-view
        appearance = _normal_appearance(annot)
        rect = annot.get("/Rect")
        if appearance is None or rect is None:
            continue
        placement = _placement(appearance, [float(v) for v in rect.get_object()])
        if placement is None:
            continue
        name = f"/ExFlat{position}"
        xobjects[generic.NameObject(name)] = (
            appearance.indirect_reference
            if appearance.indirect_reference is not None
            else writer._add_object(appearance)
        )
        a, b, c, d, e, f = placement
        drawn.append(
            f"q {a:.6f} {b:.6f} {c:.6f} {d:.6f} {e:.6f} {f:.6f} cm {name} Do Q"
        )
    del page[generic.NameObject("/Annots")]
    if drawn:
        contents = page.get_contents()
        existing = contents.get_data() if contents is not None else b""
        stream = generic.ContentStream(None, None)
        stream.set_data(
            b"q\n" + existing + b"\nQ\n" + "\n".join(drawn).encode() + b"\n"
        )
        page.replace_contents(stream)


def _normal_appearance(annot: generic.DictionaryObject) -> generic.StreamObject | None:
    ap = annot.get("/AP")
    if ap is None:
        return None
    normal = ap.get_object().get("/N")
    if normal is None:
        return None
    normal = normal.get_object()
    if isinstance(normal, generic.StreamObject):
        return normal
    if isinstance(normal, generic.DictionaryObject):
        state = annot.get("/AS")
        chosen = normal.get(state) if state is not None else None
        chosen = chosen.get_object() if chosen is not None else None
        return chosen if isinstance(chosen, generic.StreamObject) else None
    return None


def _placement(
    appearance: generic.StreamObject, rect: list[float]
) -> tuple[float, float, float, float, float, float] | None:
    """The matrix that maps the appearance's BBox (through /Matrix) onto /Rect (PDF 12.5.5)."""
    bbox = appearance.get("/BBox")
    if bbox is None:
        return None
    bx0, by0, bx1, by1 = (float(v) for v in bbox.get_object())
    m = [float(v) for v in appearance.get("/Matrix", [1, 0, 0, 1, 0, 0])]
    corners = [(bx0, by0), (bx0, by1), (bx1, by0), (bx1, by1)]
    xs = [m[0] * x + m[2] * y + m[4] for x, y in corners]
    ys = [m[1] * x + m[3] * y + m[5] for x, y in corners]
    tx0, ty0, tx1, ty1 = min(xs), min(ys), max(xs), max(ys)
    rx0, ry0, rx1, ry1 = (
        min(rect[0], rect[2]),
        min(rect[1], rect[3]),
        max(rect[0], rect[2]),
        max(rect[1], rect[3]),
    )
    if tx1 - tx0 <= 0 or ty1 - ty0 <= 0:
        return None
    sx, sy = (rx1 - rx0) / (tx1 - tx0), (ry1 - ry0) / (ty1 - ty0)
    # A = scale/translate(transformed bbox -> rect); the form's own /Matrix is applied by Do.
    return (sx, 0.0, 0.0, sy, rx0 - sx * tx0, ry0 - sy * ty0)
