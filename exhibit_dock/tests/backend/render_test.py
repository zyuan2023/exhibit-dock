import io

import pypdf
from PIL import Image

from exhibit_dock.backend import brief as brief_module
from exhibit_dock.backend import demo_mailbox
from exhibit_dock.backend import documents
from exhibit_dock.backend import mime_parse
from exhibit_dock.backend import render


def _thread() -> documents.Document:
    box = demo_mailbox.DemoMailbox("avery")
    rows, natives = [], {}
    for gmail_id in box.search("next steps", 100).ids:
        raw = box.fetch(gmail_id)
        natives[gmail_id] = raw.raw
        rows.append(
            {"gmail_id": gmail_id, "account_id": "a", "thread_id": "", "custodian": "Avery",
             "doc_key": mime_parse.doc_key(mime_parse.parse(raw.raw)), "internal_ms": raw.internal_ms,
             "native_path": gmail_id, "sha256": ""}
        )  # fmt: skip
    docs = documents.build(rows, {}, brief_module.from_dict({}), natives.__getitem__)
    assert len(docs) == 1
    return docs[0]


def test_email_pdf_is_letter_searchable_and_leaves_the_bottom_inch_clear() -> None:
    rendered = render.render_document(_thread(), "America/Los_Angeles")
    reader = pypdf.PdfReader(io.BytesIO(rendered.pdf))
    assert [round(float(v)) for v in reader.pages[0].mediabox.upper_right] == [612, 792]
    assert render.is_searchable(rendered.pdf)
    assert min(render.lowest_text_heights(rendered.pdf)) >= 72
    assert not any(page.get("/Annots") for page in reader.pages)


def test_every_message_prints_full_headers_and_both_times() -> None:
    rendered = render.render_document(_thread(), "America/Los_Angeles")
    text = "".join(
        p.extract_text() for p in pypdf.PdfReader(io.BytesIO(rendered.pdf)).pages
    )
    assert text.count("Received by Gmail") == 3
    assert "casey@harbor-capital.example" in text
    assert "2025-05-12 16:05:04 PDT (UTC-07:00)" in text
    assert "<m03@mail.example>" in text
    assert "tracker.example" not in text


def test_a_pdf_attachment_passes_through_unchanged() -> None:
    original = demo_mailbox._pdf_bytes("Agreement", ["line"])
    result = render.render_attachment("a.pdf", "application/pdf", original)
    assert result.pdf is original and result.searchable and result.pages == 1


def test_an_image_attachment_is_flagged_not_searchable() -> None:
    buffer = io.BytesIO()
    Image.new("RGB", (40, 30), "white").save(buffer, format="PNG")
    result = render.render_attachment("scan.png", "image/png", buffer.getvalue())
    assert result.pages == 1 and not result.searchable


def test_an_unknown_type_gets_a_placeholder_and_a_conversion_note(monkeypatch) -> None:
    monkeypatch.setattr(render.shutil, "which", lambda _name: None)
    result = render.render_attachment(
        "deck.pptx",
        "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        b"PK",
    )
    assert result.note.startswith("Needs conversion")
    assert result.pages == 1
    text = pypdf.PdfReader(io.BytesIO(result.pdf)).pages[0].extract_text()
    assert "deck.pptx" in text and "master natives folder" in text


def test_a_converter_that_hangs_falls_back_to_the_placeholder(monkeypatch) -> None:
    calls = []

    def hang(argv, **kwargs):  # noqa: ANN001, ANN003, ANN202
        calls.append((argv, kwargs))
        raise render.subprocess.TimeoutExpired(argv, kwargs["timeout"])

    monkeypatch.setattr(render.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(render, "_can_drop_network", lambda _s: False)
    monkeypatch.setattr(render.subprocess, "run", hang)
    result = render.render_attachment(
        "memo.docx",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        b"PK",
    )
    assert result.note.startswith("Needs conversion") and result.pages == 1
    [(argv, kwargs)] = calls
    # A fresh profile per conversion (never the shared default), macros and links off.
    profile = next(a for a in argv if a.startswith("-env:UserInstallation=file://"))
    assert "profile" in profile
    assert kwargs["env"]["HOME"] != render.os.environ.get("HOME")


def test_the_office_profile_turns_off_macros_and_link_updates() -> None:
    assert "<value>true</value>" in render._OFFICE_PROFILE  # DisableMacrosExecution
    assert render._OFFICE_PROFILE.count('oor:name="Link"') == 3


def test_a_decompression_bomb_image_becomes_a_placeholder(monkeypatch) -> None:
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 10)
    buffer = io.BytesIO()
    Image.new("RGB", (100, 100), "white").save(buffer, format="PNG")
    result = render.render_attachment("huge.png", "image/png", buffer.getvalue())
    assert result.pages == 1 and result.note.startswith("Unreadable")


def test_any_rendering_failure_becomes_a_placeholder(monkeypatch) -> None:
    def boom(*_args):  # noqa: ANN002, ANN202
        raise RuntimeError("hostile input")

    monkeypatch.setattr(render, "_text_pages", boom)
    result = render.render_attachment("notes.txt", "text/plain", b"hello")
    assert result.pages == 1 and result.note.startswith("Unreadable")


def test_an_attached_email_renders_as_its_headers_and_text() -> None:
    raw = (
        b"From: c@mail.example\r\nSubject: The original\r\n"
        b"Message-ID: <inner@mail.example>\r\n\r\ninner body\r\n"
    )
    result = render.render_attachment("attached message.eml", "message/rfc822", raw)
    text = pypdf.PdfReader(io.BytesIO(result.pdf)).pages[0].extract_text()
    assert "The original" in text and "inner body" in text and result.searchable
