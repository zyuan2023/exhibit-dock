import io

import pypdf
import pytest
from PIL import Image
from pypdf import generic
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

from exhibit_dock.backend import imaging

LABELS = ["EXD0000101", "EXD0000102"]


def _pdf(
    pages: list[str], colour_page: int | None = None, extras: bool = False
) -> bytes:
    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=letter, invariant=1)
    for index, text in enumerate(pages):
        pdf.setFont("Helvetica", 12)
        pdf.drawString(72, 700, text)
        if index == colour_page:
            pdf.setFillColorRGB(0.85, 0.1, 0.1)
            pdf.rect(72, 300, 200, 200, stroke=0, fill=1)
            pdf.setFillColorRGB(0, 0, 0)
        if extras and index == 0:
            pdf.linkURL("https://tracker.leak.example/x", (72, 690, 300, 715))
            pdf.acroForm.textfield(
                name="note",
                value="Typed field value",
                x=72,
                y=500,
                width=200,
                height=20,
            )
        pdf.showPage()
    pdf.save()
    return buffer.getvalue()


def _bottom_inch_chars(pdf: bytes, page: int) -> list[imaging.Char]:
    with imaging.pdfium_document(pdf) as document:
        return [c for c in imaging.chars(document[page]) if c.y1 <= 72]


def test_stamp_puts_label_bottom_right_and_designation_bottom_left_inside_the_bottom_inch() -> (
    None
):
    stamped = imaging.stamp(_pdf(["first page", "second page"]), LABELS, "CONFIDENTIAL")
    texts = imaging.page_text(stamped)
    for page, label in enumerate(LABELS):
        assert label in texts[page] and "CONFIDENTIAL" in texts[page]
        bottom = _bottom_inch_chars(stamped, page)
        text = "".join(c.text for c in bottom)
        assert label in text and "CONFIDENTIAL" in text
        right = [c for c in bottom if c.x0 > 612 / 2]
        left = [c for c in bottom if c.x1 < 612 / 2]
        assert "".join(c.text for c in right) == label
        assert "".join(c.text for c in left) == "CONFIDENTIAL"
        assert max(c.x1 for c in right) <= 612 - 36 + 0.5
        assert min(c.x0 for c in left) >= 36 - 0.5
        assert all(c.y0 > 0 for c in bottom)
    assert "first page" in texts[0] and "second page" in texts[1]


def test_stamp_on_a_rotated_page_lands_in_the_bottom_inch_as_seen() -> None:
    reader = pypdf.PdfReader(io.BytesIO(_pdf(["turned"])))
    writer = pypdf.PdfWriter()
    writer.add_page(reader.pages[0]).rotate(90)
    buffer = io.BytesIO()
    writer.write(buffer)
    stamped = imaging.stamp(buffer.getvalue(), ["EXD0000101"], "")
    with imaging.pdfium_document(stamped) as document:
        found = [c for c in imaging.chars(document[0]) if c.text in "EXD0123456789"]
    stamp_chars = [c for c in found if c.x0 >= 612 - 72]
    # Rotated 90 degrees clockwise: the seen bottom edge is the user-space right edge,
    # and the seen right side is the user-space top.
    assert "".join(sorted(c.text for c in stamp_chars)) == "".join(sorted("EXD0000101"))
    assert all(c.y0 > 792 / 2 for c in stamp_chars)


def test_stamp_flattens_links_and_form_fields_and_keeps_the_page_count() -> None:
    original = _pdf(["with extras", "plain"], extras=True)
    before = pypdf.PdfReader(io.BytesIO(original))
    assert before.pages[0].get("/Annots") and "/AcroForm" in before.root_object
    stamped = imaging.stamp(original, LABELS)
    reader = pypdf.PdfReader(io.BytesIO(stamped))
    assert len(reader.pages) == 2
    assert not any(page.get("/Annots") for page in reader.pages)
    assert "/AcroForm" not in reader.root_object
    assert b"tracker.leak.example" not in stamped
    # The widget had an appearance: its printed value is drawn into the page.
    assert "Typed field value" in imaging.page_text(stamped)[0]


def test_stamp_is_deterministic_and_checks_the_label_count() -> None:
    original = _pdf(["one", "two"], extras=True)
    assert imaging.stamp(original, LABELS, "X") == imaging.stamp(original, LABELS, "X")
    assert imaging.stamp(original, LABELS, "X") != imaging.stamp(original, LABELS, "Y")
    with pytest.raises(ValueError):
        imaging.stamp(original, LABELS[:1])


def test_page_images_g4_tiff_for_black_and_white_jpeg_for_colour_at_300_dpi() -> None:
    original = imaging.stamp(
        _pdf(["black on white", "has colour"], colour_page=1), LABELS
    )
    images = imaging.page_images(original)
    assert [i.ext for i in images] == ["tif", "jpg"]
    tif = Image.open(io.BytesIO(images[0].data))
    assert tif.format == "TIFF" and tif.mode == "1"
    assert tif.info["compression"] == "group4"
    assert tuple(round(v) for v in tif.info["dpi"]) == (300, 300)
    assert tif.size == (2550, 3300)
    jpg = Image.open(io.BytesIO(images[1].data))
    assert jpg.format == "JPEG" and jpg.mode == "RGB"
    assert tuple(round(v) for v in jpg.info["dpi"]) == (300, 300)
    assert jpg.size == (2550, 3300)
    again = imaging.page_images(original)
    assert [i.data for i in again] == [i.data for i in images]


def test_page_text_is_per_page() -> None:
    texts = imaging.page_text(_pdf(["alpha page", "beta page", "gamma page"]))
    assert len(texts) == 3
    assert "alpha page" in texts[0] and "beta" not in texts[0]
    assert "gamma page" in texts[2]


def test_page_png_and_page_sizes_share_the_mediabox_frame() -> None:
    original = _pdf(["preview"])
    assert imaging.page_sizes(original) == [(612.0, 792.0)]
    png = Image.open(io.BytesIO(imaging.page_png(original, 0)))
    assert png.format == "PNG" and png.size == (935, 1210)
    assert Image.open(io.BytesIO(imaging.page_png(original, 0, dpi=72))).size == (
        612,
        792,
    )


def test_page_png_ignores_the_cropbox_and_rotation() -> None:
    reader = pypdf.PdfReader(io.BytesIO(_pdf(["cropped"])))
    writer = pypdf.PdfWriter()
    page = writer.add_page(reader.pages[0])
    page.cropbox = generic.RectangleObject([50, 50, 400, 500])
    page.rotate(90)
    buffer = io.BytesIO()
    writer.write(buffer)
    png = Image.open(io.BytesIO(imaging.page_png(buffer.getvalue(), 0, dpi=72)))
    assert png.size == (612, 792)
