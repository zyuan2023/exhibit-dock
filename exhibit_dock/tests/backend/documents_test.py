from exhibit_dock.backend import brief as brief_module
from exhibit_dock.backend import demo_mailbox
from exhibit_dock.backend import documents
from exhibit_dock.backend import mime_parse


def _rows() -> list[dict]:
    rows = []
    for custodian in ("avery", "blake"):
        box = demo_mailbox.DemoMailbox(custodian)
        for gmail_id in box.search("", 100).ids:
            raw = box.fetch(gmail_id)
            rows.append(
                {
                    "gmail_id": gmail_id,
                    "account_id": custodian,
                    "thread_id": "",
                    "custodian": custodian.title(),
                    "doc_key": mime_parse.doc_key(mime_parse.parse(raw.raw)),
                    "internal_ms": raw.internal_ms,
                    "native_path": gmail_id,
                    "sha256": mime_parse.sha256_hex(raw.raw),
                    "_raw": raw.raw,
                }
            )
    return rows


def _build(decisions: dict | None = None, **brief: object) -> list[documents.Document]:
    rows = _rows()
    natives = {r["native_path"]: r["_raw"] for r in rows}
    return documents.build(
        rows, decisions or {}, brief_module.from_dict(brief), natives.__getitem__
    )


def test_copies_in_both_mailboxes_become_one_message_with_both_custodians() -> None:
    docs = _build()
    vesting = next(d for d in docs if "Vesting" in d.file_stem)
    assert len(vesting.messages) == 1
    assert vesting.custodians == ["Avery", "Blake"]


def test_a_reply_chain_is_one_document_in_time_order() -> None:
    docs = _build(aliases={"casey@harbor-capital.example": "Investor"})
    thread = next(d for d in docs if len(d.messages) > 1)
    assert [m.parsed.message_id for m in thread.messages] == [
        "<m03@mail.example>", "<m04@mail.example>", "<m05@mail.example>",
    ]  # fmt: skip
    assert (
        thread.file_stem == "2025-05-12_1605_to_13_Investor_Important_Next_Steps_Thread"
    )
    assert documents.document_type(thread) == "Email thread (3 messages)"


def test_documents_are_chronological_and_names_are_unique() -> None:
    docs = _build()
    assert [d.first.internal_ms for d in docs] == sorted(
        d.first.internal_ms for d in docs
    )
    stems = [d.file_stem.lower() for d in docs]
    assert len(stems) == len(set(stems))


THREAD_KEYS = ["mid:m03@mail.example", "mid:m04@mail.example", "mid:m05@mail.example"]


def _decided(keys: list[str], value: str = "produce") -> dict:
    return {
        key: {
            "value": value,
            "updated_ms": 5,
            "title": "GTM Deck Pushback",
            "note": "n",
        }
        for key in keys
    }


def test_a_decision_on_every_message_covers_the_thread_and_renames_it() -> None:
    docs = _build(_decided(THREAD_KEYS))
    thread = next(d for d in docs if THREAD_KEYS[0] in d.doc_keys)
    assert thread.decision == "produce" and thread.new_since_decision == 0
    assert thread.file_stem.endswith("_GTM_Deck_Pushback")


def test_a_message_collected_after_the_decision_reopens_the_thread() -> None:
    # The thread was decided when only its first two messages had been collected.
    docs = _build(_decided(THREAD_KEYS[:2]))
    thread = next(d for d in docs if THREAD_KEYS[0] in d.doc_keys)
    assert thread.decision == "unreviewed"
    assert thread.new_since_decision == 1
    # The reviewer's title and note are kept for the second look.
    assert thread.title == "GTM Deck Pushback" and thread.note == "n"


def test_date_span_forms() -> None:
    day = 86_400_000
    start = 1_747_090_000_000  # 2025-05-12 in Los Angeles
    zone = "America/Los_Angeles"
    assert documents.date_span(start, start, zone) == "2025-05-12_1546"
    assert documents.date_span(start, start + day, zone) == "2025-05-12_1546_to_13"
    assert (
        documents.date_span(start, start + 30 * day, zone) == "2025-05-12_1546_to_06-11"
    )
    assert (
        documents.date_span(start, start + 365 * day, zone)
        == "2025-05-12_1546_to_2026-05-12"
    )


def test_same_day_documents_sort_by_time_not_sender() -> None:
    zone = "America/Los_Angeles"
    morning, evening = 1_747_065_600_000, 1_747_101_600_000  # 2025-05-12 09:00 / 19:00
    late_a = f"{documents.date_span(evening, evening, zone)}_Aaron_X"
    early_z = f"{documents.date_span(morning, morning, zone)}_Zoe_X"
    assert sorted([late_a, early_z]) == [early_z, late_a]


def test_attachment_numbers_are_zero_padded_so_names_sort() -> None:
    names = [documents.attachment_stem("doc", i, "f.pdf", total=12) for i in (2, 10)]
    assert names == ["doc_att02_f", "doc_att10_f"] and sorted(names) == names
    assert documents.attachment_stem("doc", 7, "f.pdf", total=120) == "doc_att007_f"


def test_full_timestamp_shows_zone_offset_and_utc() -> None:
    assert documents.full_timestamp(1_747_091_104_000, "America/Los_Angeles") == (
        "2025-05-12 16:05:04 PDT (UTC-07:00), 23:05:04 UTC"
    )


def test_short_description_drops_reply_prefixes_and_filler() -> None:
    assert (
        documents.short_description("RE: Fwd: The plan for the Q3 launch, final")
        == "Plan_Q3_Launch_Final"
    )
    assert documents.short_description("") == "No_Subject"


def test_sender_label_prefers_alias_then_display_name() -> None:
    assert (
        documents.sender_label(
            "Avery Stone <avery@x.example>", {"avery@x.example": "FounderA"}
        )
        == "FounderA"
    )
    assert documents.sender_label("Avery Stone <avery@x.example>", {}) == "AveryStone"
    assert documents.sender_label("no-reply@x.example", {}) == "NoReply"
