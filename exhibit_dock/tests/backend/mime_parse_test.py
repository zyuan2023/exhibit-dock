from email import message as email_message

from exhibit_dock.backend import mime_parse


def _raw(**headers: str) -> email_message.EmailMessage:
    msg = email_message.EmailMessage()
    for name, value in headers.items():
        msg[name.replace("_", "-")] = value
    return msg


def test_html_only_body_becomes_text_without_remote_content() -> None:
    msg = _raw(
        From="A <a@x.example>",
        To="b@x.example",
        Subject="Hi",
        Date="Mon, 12 May 2025 16:05:00 -0700",
    )
    msg.set_content(
        "<html><head><style>p{}</style></head><body><p>One</p><script>x()</script>"
        '<img src="https://t.example/p.gif" alt="logo"><p>Two &amp; three</p></body></html>',
        subtype="html",
    )
    parsed = mime_parse.parse(bytes(msg))
    assert parsed.body_was_html
    assert parsed.body_text == "One\n[image not loaded: logo]\nTwo & three"
    assert "t.example" not in parsed.body_text
    assert parsed.date_header_ms == 1747091100000


def test_attachments_are_hashed_and_kept_byte_for_byte() -> None:
    msg = _raw(
        From="a@x.example",
        To="b@x.example",
        Subject="File",
        Message_ID="<ID-1@X.example>",
    )
    msg.set_content("see file")
    msg.add_attachment(
        b"%PDF-1.4 bytes", maintype="application", subtype="pdf", filename="deal.pdf"
    )
    parsed = mime_parse.parse(bytes(msg))
    assert [(a.filename, a.content_type, a.payload) for a in parsed.attachments] == [
        ("deal.pdf", "application/pdf", b"%PDF-1.4 bytes")
    ]
    assert parsed.attachments[0].sha256 == mime_parse.sha256_hex(b"%PDF-1.4 bytes")
    assert mime_parse.doc_key(parsed) == "mid:id-1@x.example"


def test_missing_message_id_falls_back_to_a_content_hash() -> None:
    msg = _raw(From="a@x.example", To="b@x.example", Subject="No id")
    msg.set_content("body")
    key = mime_parse.doc_key(mime_parse.parse(bytes(msg)))
    assert key.startswith("hash:") and len(key) == 5 + 64


def test_unparseable_date_is_none_not_a_guess() -> None:
    msg = _raw(From="a@x.example", Date="sometime last week")
    msg.set_content("x")
    assert mime_parse.parse(bytes(msg)).date_header_ms is None


def test_addresses_are_bare_and_lowercase() -> None:
    assert mime_parse.addresses('"Stone, Avery" <Avery@X.example>, b@y.example') == [
        "avery@x.example",
        "b@y.example",
    ]


def test_a_date_that_overflows_is_none_not_a_crash() -> None:
    raw = (
        b"From: x@mail.example\r\nMessage-ID: <o@mail.example>\r\n"
        b"Date: Mon, 1 Jan 2025 99999999999:00:00 +0000\r\n\r\nbody\r\n"
    )
    assert mime_parse.parse(raw).date_header_ms is None


def test_an_attached_email_is_kept_as_the_embedded_message_not_zero_bytes() -> None:
    inner = email_message.EmailMessage()
    inner["From"] = "c@mail.example"
    inner["Subject"] = "The original"
    inner["Message-ID"] = "<inner@mail.example>"
    inner.set_content("inner body")
    outer = email_message.EmailMessage()
    outer["From"] = "a@mail.example"
    outer["Subject"] = "Fwd: The original"
    outer.set_content("see attached")
    outer.add_attachment(inner)
    parsed = mime_parse.parse(outer.as_bytes())
    [attached] = parsed.attachments
    assert attached.content_type == "message/rfc822"
    assert attached.filename == "attached message.eml"
    assert attached.size > 0 and attached.sha256 != mime_parse.sha256_hex(b"")
    again = mime_parse.parse(attached.payload)
    assert again.subject == "The original" and again.body_text == "inner body"
