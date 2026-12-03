"""The generated corpus is a repeatable production fixture: same seed, same bytes;
every awkward case present at every size; the brief collects exactly what it should."""

import email
import hashlib
import io
import time
import zipfile
from email import policy

import openpyxl
import pypdf
import pytest
from PIL import Image

from exhibit_dock.backend import brief as brief_module
from exhibit_dock.backend import documents
from exhibit_dock.backend import gmail_client
from exhibit_dock.backend import mime_parse
from exhibit_dock.backend import synthetic_mailbox

SEED = 7
ALL_SIZES = tuple(synthetic_mailbox.SIZES)


def _fingerprint(items: tuple[synthetic_mailbox.Item, ...]) -> list[tuple]:
    return [
        (
            i.key,
            hashlib.sha256(i.raw).hexdigest(),
            i.internal_ms,
            sorted(i.gmail_ids.items()),
            sorted(i.thread_ids.items()),
        )
        for i in items
    ]


def _by_tag(seed: int, size: str, tag: str) -> list[synthetic_mailbox.Item]:
    keys = {
        entry["key"] for entry in synthetic_mailbox.expected(seed, size)["special"][tag]
    }
    return [i for i in synthetic_mailbox.corpus(seed, size) if i.key in keys]


def _one(seed: int, size: str, tag: str) -> synthetic_mailbox.Item:
    found = _by_tag(seed, size, tag)
    assert found, f"no {tag} at {size}"
    return found[0]


def test_same_seed_and_size_give_byte_identical_messages() -> None:
    build = synthetic_mailbox._build.__wrapped__  # noqa: SLF001 (bypass the cache)
    for size in ALL_SIZES:
        assert _fingerprint(build(SEED, size)) == _fingerprint(build(SEED, size))


def test_a_different_seed_gives_different_bytes() -> None:
    first = {
        hashlib.sha256(i.raw).digest() for i in synthetic_mailbox.corpus(SEED, "small")
    }
    other = {
        hashlib.sha256(i.raw).digest() for i in synthetic_mailbox.corpus(8, "small")
    }
    assert not first & other
    assert synthetic_mailbox.brief(SEED) != synthetic_mailbox.brief(8)


def test_sizes_and_large_build_time() -> None:
    build = synthetic_mailbox._build.__wrapped__  # noqa: SLF001 (time a fresh build)
    started = time.perf_counter()
    large = build(SEED, "large")
    assert time.perf_counter() - started < 10
    assert len(large) == synthetic_mailbox.SIZES["large"]
    for size in ALL_SIZES:
        assert (
            len(synthetic_mailbox.corpus(SEED, size)) == synthetic_mailbox.SIZES[size]
        )


def test_parse_never_raises_and_everyone_is_invented() -> None:
    for seed in (SEED, 8):
        for item in synthetic_mailbox.corpus(seed, "large"):
            parsed = mime_parse.parse(item.raw)
            for value in (parsed.sender, parsed.to, parsed.cc, parsed.bcc):
                for address in mime_parse.addresses(value):
                    assert address.endswith(".example"), address


@pytest.mark.parametrize("size", ALL_SIZES)
def test_brief_queries_collect_exactly_the_intended_messages(size: str) -> None:
    queries = brief_module.gmail_queries(
        brief_module.from_dict(synthetic_mailbox.brief(SEED))
    )
    items = synthetic_mailbox.corpus(SEED, size)
    assert any(not i.collect for i in items)
    for custodian in synthetic_mailbox.CUSTODIANS:
        box = synthetic_mailbox.SyntheticMailbox(custodian, SEED, size)
        found: set[str] = set()
        for query in queries:
            found |= set(box.search(query, 5000).ids)
        held = [i for i in items if custodian in i.holders]
        assert found == {i.gmail_ids[custodian] for i in held if i.collect}
        assert not found & {i.gmail_ids[custodian] for i in held if not i.collect}


def test_decoys_name_no_brief_term_or_domain_unless_outside_the_window() -> None:
    brief = synthetic_mailbox.brief(SEED)
    terms = [
        *brief["keywords"],
        *(t for issue in brief["issues"] for t in issue["terms"]),
    ]
    for item in _by_tag(SEED, "large", "decoy"):
        if "outside_window" in item.tags:
            continue
        text = item.raw.decode("utf-8", errors="replace").lower()
        for needle in [*terms, *brief["domains"]]:
            assert needle.lower() not in text, (item.key, needle)


@pytest.mark.parametrize("size", ALL_SIZES)
def test_every_special_case_is_present(size: str) -> None:
    special = synthetic_mailbox.expected(SEED, size)["special"]
    for tag in synthetic_mailbox.SPECIAL_CASES:
        assert special[tag], tag
    assert bool(special[synthetic_mailbox.LONG_THREAD]) == (size != "small")


@pytest.mark.parametrize("size", ALL_SIZES)
def test_special_cases_hold_in_the_bytes(size: str) -> None:
    brief = synthetic_mailbox.brief(SEED)

    def parsed(tag: str) -> mime_parse.ParsedMessage:
        return mime_parse.parse(_one(SEED, size, tag).raw)

    # Duplicates: one Message-ID in 2-3 mailboxes, a different Gmail id in each.
    for item in _by_tag(SEED, size, "cross_custodian_duplicate"):
        assert 2 <= len(item.holders) <= 3
        assert len(set(item.gmail_ids.values())) == len(item.holders)
    assert any(
        len(i.holders) == 3 for i in _by_tag(SEED, size, "cross_custodian_duplicate")
    )

    # A thread that spans months.
    thread = _one(SEED, size, "thread_spans_months").thread
    times = [
        i.internal_ms
        for i in synthetic_mailbox.corpus(SEED, size)
        if i.thread == thread
    ]
    assert len(times) >= 2 and max(times) - min(times) > 60 * 86_400_000

    many = parsed("many_attachments")
    names = [a.filename for a in many.attachments]
    assert names == [
        f"Schedule_{n}.{names[n - 1].rsplit('.', 1)[1]}" for n in range(1, 14)
    ]

    pdfs = [
        a for tag in ("multipage_pdf",) for item in _by_tag(SEED, size, tag)
        for a in mime_parse.parse(item.raw).attachments if a.content_type == "application/pdf"
    ]  # fmt: skip
    assert any(len(pypdf.PdfReader(io.BytesIO(a.payload)).pages) >= 3 for a in pdfs)

    bottom = next(
        a
        for a in parsed("pdf_text_near_bottom").attachments
        if a.filename.endswith(".pdf")
    )
    last_page = pypdf.PdfReader(io.BytesIO(bottom.payload)).pages[-1]
    heights: list[float] = []
    last_page.extract_text(
        visitor_text=lambda text, _cm, tm, _font, _size: (
            heights.append(tm[5]) if text.strip() else None
        )
    )
    assert min(heights) < 36  # inside the half inch above the bottom edge

    def image(tag: str, content_type: str) -> Image.Image:
        found = next(
            a for a in parsed(tag).attachments if a.content_type == content_type
        )
        return Image.open(io.BytesIO(found.payload))

    assert image("colour_image", "image/jpeg").mode == "RGB"
    assert image("greyscale_scan", "image/png").mode == "L"

    docx = next(a for a in parsed("docx").attachments if a.filename.endswith(".docx"))
    with zipfile.ZipFile(io.BytesIO(docx.payload)) as archive:
        assert "word/document.xml" in archive.namelist()
        assert {i.date_time for i in archive.infolist()} == {(2024, 1, 1, 0, 0, 0)}
    xlsx = next(a for a in parsed("xlsx").attachments if a.filename.endswith(".xlsx"))
    sheet = openpyxl.load_workbook(io.BytesIO(xlsx.payload)).active
    assert sheet is not None and sheet["A1"].value == "Month"
    assert any(a.content_type == "text/csv" for a in parsed("csv").attachments)

    # Nested family: the attached email carries its own PDF.
    eml = next(
        a
        for a in parsed("nested_family").attachments
        if a.content_type == "message/rfc822"
    )
    inner = mime_parse.parse(eml.payload)
    assert [a.content_type for a in inner.attachments] == ["application/pdf"]

    html = _one(SEED, size, "html_only")
    message = email.message_from_bytes(html.raw, policy=policy.default)
    assert message.get_body(preferencelist=("plain",)) is None
    assert mime_parse.parse(html.raw).body_was_html

    assert any(ord(ch) > 127 for ch in parsed("unicode_name").sender)
    subject = parsed("unicode_subject").subject
    assert "é" in subject and "契約書" in subject
    assert parsed("formula_subject").subject == "=SUM(1+1)"
    bad = parsed("bad_date")
    assert bad.date_header and bad.date_header_ms is None
    no_id = parsed("no_message_id")
    assert no_id.message_id == "" and mime_parse.doc_key(no_id).startswith("hash:")
    assert parsed("bcc").bcc

    for item in _by_tag(SEED, size, "privileged_domain"):
        message_parsed = mime_parse.parse(item.raw)
        participants = mime_parse.addresses(
            f"{message_parsed.sender}, {message_parsed.to}, {message_parsed.cc}"
        )
        assert any(
            a.endswith("@" + brief["privileged_domains"][0]) for a in participants
        )

    # Sensitive lines sit on their own lines of a plain body, and inside an attachment.
    body = parsed("sensitive_body").body_text
    for word in brief["sensitive_words"]:
        assert any(
            line.lower().startswith(("our " + word, "my " + word, word))
            for line in body.splitlines()
        ), word
    attachment_text = [
        a.payload.decode("utf-8", errors="replace")
        for item in _by_tag(SEED, size, "sensitive_attachment")
        for a in mime_parse.parse(item.raw).attachments
        if a.content_type == "text/plain"
    ]
    assert any("account number" in t.lower() for t in attachment_text)
    pdf_text = [
        page.extract_text()
        for a in mime_parse.parse(
            _one(SEED, size, "sensitive_attachment").raw
        ).attachments
        if a.content_type == "application/pdf"
        for page in pypdf.PdfReader(io.BytesIO(a.payload)).pages
    ]
    assert any("account number" in t.lower() for t in pdf_text)

    outside = _one(SEED, size, "outside_window")
    after = brief_module._epoch(brief["date_from"], brief["time_zone"], end=False)  # noqa: SLF001
    assert after is not None and outside.internal_ms < after * 1000


def test_long_thread_has_twelve_messages_over_months() -> None:
    long = _by_tag(SEED, "medium", synthetic_mailbox.LONG_THREAD)
    assert len(long) == 12
    assert (
        max(i.internal_ms for i in long) - min(i.internal_ms for i in long)
        > 60 * 86_400_000
    )


@pytest.mark.parametrize("size", ALL_SIZES)
def test_expected_matches_dedupe_and_threading(size: str) -> None:
    summary = synthetic_mailbox.expected(SEED, size)
    collected = [i for i in synthetic_mailbox.corpus(SEED, size) if i.collect]
    keep = {i.gmail_ids[c] for i in collected for c in i.holders}
    rows, natives = [], {}
    for custodian in synthetic_mailbox.CUSTODIANS:
        box = synthetic_mailbox.SyntheticMailbox(custodian, SEED, size)
        for gmail_id in box.search("", 5000).ids:
            if gmail_id not in keep:
                continue
            message = box.fetch(gmail_id)
            natives[gmail_id] = message.raw
            rows.append(
                {
                    "gmail_id": gmail_id,
                    "account_id": custodian,
                    "thread_id": message.thread_id,
                    "custodian": custodian,
                    "doc_key": mime_parse.doc_key(mime_parse.parse(message.raw)),
                    "internal_ms": message.internal_ms,
                    "native_path": gmail_id,
                    "sha256": mime_parse.sha256_hex(message.raw),
                }
            )
    messages = documents.dedupe(rows, natives.__getitem__)
    assert len(messages) == summary["collected"]
    assert sum(1 for m in messages if len(m.custodians) > 1) == summary["duplicates"]
    assert len(documents.group_threads(messages)) == summary["threads"]
    assert summary["messages"] == summary["collected"] + summary["decoys"]
    assert summary["copies"] == sum(summary["per_custodian"].values())
    assert summary["attachments"]["eml"] >= 1


def test_mailbox_protocol() -> None:
    box = synthetic_mailbox.SyntheticMailbox("riley", SEED, "small")
    assert box.address().startswith("riley@") and box.address().endswith(".example")
    listed = box.search("", 3)
    assert len(listed.ids) == 3
    first = box.fetch(listed.ids[0])
    assert first.gmail_id == listed.ids[0] and first.thread_id and first.label_ids
    newest = [box.fetch(g).internal_ms for g in listed.ids]
    assert newest == sorted(newest, reverse=True)
    with pytest.raises(gmail_client.MessageUnavailable):
        box.fetch("missing")
    with pytest.raises(ValueError):
        synthetic_mailbox.SyntheticMailbox("nobody")
    mailbox: gmail_client.Mailbox = box
    assert mailbox.address() == box.address()
