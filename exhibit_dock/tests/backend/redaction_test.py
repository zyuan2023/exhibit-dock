import io

import pypdf
import pypdfium2
from PIL import Image
from pypdf import generic
from reportlab.lib.pagesizes import letter
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfgen import canvas

from exhibit_dock.backend import imaging
from exhibit_dock.backend import redaction

FONT, SIZE = "Helvetica", 12
SECRET = "ACCT-99887766"
LEAD, TAIL = "Account: ", " confirmed today"
LINE_Y = 650
REASON = "Personal information"


def _secret_box(page: int = 0, reason: str = REASON) -> redaction.Box:
    x0 = 72 + pdfmetrics.stringWidth(LEAD, FONT, SIZE)
    x1 = x0 + pdfmetrics.stringWidth(SECRET, FONT, SIZE)
    return redaction.Box(page, x0 - 1, LINE_Y - 4, x1 + 1, LINE_Y + 12, reason)


def _page(pdf: canvas.Canvas, number: int) -> None:
    pdf.setFont(FONT, SIZE)
    pdf.drawString(72, 700, f"Meeting notes page {number}")
    pdf.drawString(72, LINE_Y, LEAD + SECRET + TAIL)
    pdf.drawString(72, 600, "Public closing line")


def _pdf(
    pages: int = 1, fake_box: redaction.Box | None = None, extras: bool = False
) -> bytes:
    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=letter, invariant=1)
    if extras:
        pdf.setAuthor("Jordan Sample")
        pdf.setTitle("Draft title kept private")
    for number in range(1, pages + 1):
        _page(pdf, number)
        if extras:
            pdf.linkURL("https://tracker.leak.example/p", (72, 690, 300, 715))
        if fake_box is not None and fake_box.page == number - 1:
            # The classic mistake: a black rectangle over text that is still there.
            pdf.setFillColorRGB(0, 0, 0)
            width, height = fake_box.x1 - fake_box.x0, fake_box.y1 - fake_box.y0
            pdf.rect(fake_box.x0, fake_box.y0, width, height, stroke=0, fill=1)
        pdf.showPage()
    pdf.save()
    return buffer.getvalue()


def _bounded_text(pdf: bytes, box: redaction.Box) -> str:
    document = pypdfium2.PdfDocument(pdf)
    try:
        textpage = document[box.page].get_textpage()
        text: str = textpage.get_text_bounded(box.x0, box.y0, box.x1, box.y1)
        textpage.close()
    finally:
        document.close()
    return text.strip()


def _pixels(pdf: bytes, page: int, box: redaction.Box) -> list[int]:
    image = Image.open(io.BytesIO(imaging.page_png(pdf, page, dpi=72))).convert("L")
    region = image.crop(
        (
            round(box.x0) + 1,
            round(792 - box.y1) + 1,
            round(box.x1) - 1,
            round(792 - box.y0) - 1,
        )
    )
    return list(region.getdata())


def _content(pdf: bytes, page: int) -> bytes:
    contents = pypdf.PdfReader(io.BytesIO(pdf)).pages[page].get_contents()
    assert contents is not None
    return contents.get_data()


def test_burned_box_holds_no_text_and_renders_black() -> None:
    original = _pdf()
    box = _secret_box()
    assert SECRET in _bounded_text(original, box)
    burned = redaction.burn_in(original, [box])
    assert _bounded_text(burned.pdf, box) == ""
    pixels = _pixels(burned.pdf, 0, box)
    dark = sum(1 for p in pixels if p <= 64)
    assert dark / len(pixels) > 0.75  # black apart from the white reason label
    assert max(pixels) > 128  # the label is there
    assert redaction.verify(burned.pdf, [box]) == []


def test_a_box_too_small_for_its_label_is_solid_black() -> None:
    box = _secret_box(reason="A reason far too long to fit inside this one small box")
    burned = redaction.burn_in(_pdf(), [box])
    assert max(_pixels(burned.pdf, 0, box)) <= 64
    assert redaction.verify(burned.pdf, [box]) == []


def test_text_under_the_box_is_gone_and_the_rest_stays_searchable() -> None:
    original = _pdf()
    box = _secret_box()
    assert redaction.text_under(original, [box]) == [SECRET]
    burned = redaction.burn_in(original, [box])
    text = burned.page_text[0]
    assert SECRET not in text and "99887766" not in text and "ACCT" not in text
    assert "Account:" in text and "confirmed today" in text
    assert "Meeting notes page 1" in text and "Public closing line" in text
    assert burned.page_text == imaging.page_text(burned.pdf)
    assert b"99887766" not in burned.pdf


def test_a_narrow_box_inside_a_word_never_stretches_text_over_it() -> None:
    original = _pdf()
    x0 = 72 + pdfmetrics.stringWidth(LEAD + "ACCT-998", FONT, SIZE)
    box = redaction.Box(0, x0, LINE_Y - 3, x0 + 6, LINE_Y + 10, REASON)
    burned = redaction.burn_in(original, [box])
    assert redaction.verify(burned.pdf, [box]) == []
    # The characters the box touches (grown by redaction.GROW) go; their neighbours stay.
    text = burned.page_text[0]
    assert "ACCT-99" in text and "7766 confirmed" in text and "887" not in text


def test_only_the_redacted_page_changes() -> None:
    original = _pdf(pages=3)
    box = _secret_box(page=1)
    burned = redaction.burn_in(original, [box])
    assert len(burned.page_text) == 3
    for page in (0, 2):
        assert _content(burned.pdf, page) == _content(original, page)
        assert imaging.page_png(burned.pdf, page) == imaging.page_png(original, page)
        assert SECRET in burned.page_text[page]
    assert SECRET not in burned.page_text[1]
    assert imaging.page_sizes(burned.pdf) == imaging.page_sizes(original)


def test_burn_in_is_deterministic() -> None:
    original = _pdf(pages=2)
    boxes = [_secret_box(page=1), _secret_box(page=0, reason="Work product")]
    first = redaction.burn_in(original, boxes)
    second = redaction.burn_in(original, boxes)
    assert first.pdf == second.pdf and first.page_text == second.page_text


def test_verify_rejects_a_black_rectangle_over_live_text() -> None:
    box = _secret_box()
    fake = _pdf(fake_box=box)
    assert max(_pixels(fake, 0, box)) <= 64  # it looks redacted
    problems = redaction.verify(fake, [box])
    assert any("extractable text inside the box" in p for p in problems)
    assert any("drawn over the box" in p for p in problems)
    assert redaction.verify(redaction.burn_in(_pdf(), [box]).pdf, [box]) == []


def test_verify_rejects_an_unredacted_page_and_annotations() -> None:
    box = _secret_box()
    problems = redaction.verify(_pdf(extras=True), [box])
    assert any("not solid black" in p for p in problems)
    assert any("annotations" in p for p in problems)


def test_a_stamped_burned_page_still_verifies() -> None:
    box = _secret_box()
    burned = redaction.burn_in(_pdf(), [box])
    stamped = imaging.stamp(burned.pdf, ["EXD0000001"], "CONFIDENTIAL")
    assert redaction.verify(stamped, [box]) == []
    assert "EXD0000001" in imaging.page_text(stamped)[0]


def test_no_annotations_and_no_metadata_leak() -> None:
    original = _pdf(pages=2, extras=True)
    assert b"Jordan Sample" in original
    burned = redaction.burn_in(original, [_secret_box(page=1)])
    reader = pypdf.PdfReader(io.BytesIO(burned.pdf))
    assert not any(page.get("/Annots") for page in reader.pages)
    info = reader.metadata or {}
    assert "/Author" not in info and "/Title" not in info
    assert b"Jordan Sample" not in burned.pdf
    assert b"Draft title kept private" not in burned.pdf
    assert b"tracker.leak.example" not in burned.pdf
    assert "/Metadata" not in reader.root_object
    assert redaction.verify(burned.pdf, [_secret_box(page=1)]) == []


def _jpeg(colour: str) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (64, 64), colour).save(buffer, format="JPEG", quality=95)
    return buffer.getvalue()


def test_a_kept_page_does_not_carry_the_redacted_pages_scan() -> None:
    # Scanners often give every page one resource dictionary with every page's image.
    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=letter, invariant=1)
    for colour in ("white", "#ccddee"):
        pdf.drawImage(ImageReader(io.BytesIO(_jpeg(colour))), 0, 0, 612, 792)
        pdf.showPage()
    pdf.save()
    reader = pypdf.PdfReader(io.BytesIO(buffer.getvalue()))
    writer = pypdf.PdfWriter()
    for page in reader.pages:
        writer.add_page(page)
    shared = generic.DictionaryObject()
    for page in writer.pages:
        for name, ref in page["/Resources"]["/XObject"].items():
            shared[generic.NameObject(name)] = ref
    for page in writer.pages:
        page["/Resources"][generic.NameObject("/XObject")] = shared
    out = io.BytesIO()
    writer.write(out)
    scanned = out.getvalue()
    first = pypdf.PdfReader(io.BytesIO(scanned)).pages[0]
    assert len(first["/Resources"]["/XObject"]) == 2 and len(_drawn(first)) == 1
    assert _images(scanned) == 2
    box = redaction.Box(1, 100, 100, 300, 300, REASON)
    burned = redaction.burn_in(scanned, [box])
    kept = pypdf.PdfReader(io.BytesIO(burned.pdf)).pages[0]
    assert set(kept["/Resources"]["/XObject"]) == _drawn(kept)
    # The kept page's own scan and the rebuilt page's image; page 2's scan is gone.
    assert _images(burned.pdf) == 2
    assert imaging.page_png(burned.pdf, 0) == imaging.page_png(scanned, 0)


def _drawn(page: pypdf.PageObject) -> set[str]:
    contents = page.get_contents()
    assert contents is not None
    return {str(o[0]) for o, op in contents.operations if op == b"Do"}


def _images(pdf: bytes) -> int:
    reader = pypdf.PdfReader(io.BytesIO(pdf))
    size = reader.trailer["/Size"]
    assert isinstance(size, int)
    found = 0
    for number in range(1, size):
        obj = reader.get_object(number)
        if isinstance(obj, generic.StreamObject) and obj.get("/Subtype") == "/Image":
            found += 1
    return found
