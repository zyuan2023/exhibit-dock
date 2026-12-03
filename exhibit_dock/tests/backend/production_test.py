"""The Production step end to end on the synthetic corpus, through the API."""

import io
import zipfile

import pytest

from exhibit_dock.backend import loadfiles
from exhibit_dock.backend import production
from exhibit_dock.backend import store
from exhibit_dock.backend import synthetic_mailbox
from exhibit_dock.backend import validation_run
from exhibit_dock.backend import verify_production
from exhibit_dock.tests.backend import conftest

WRITE = conftest.WRITE
SEED = 11


def _matter(client) -> str:
    matter = client.post(
        "/api/matters",
        json={"name": "Synthetic matter", "brief": synthetic_mailbox.brief(SEED)},
        headers=WRITE,
    ).json()
    for custodian in synthetic_mailbox.CUSTODIANS:
        account = client.post(
            f"/api/matters/{matter['id']}/accounts/synthetic",
            json={"custodian": custodian, "seed": SEED, "size": "small"},
            headers=WRITE,
        ).json()
        response = client.post(
            f"/api/matters/{matter['id']}/accounts/{account['id']}/collect",
            headers=WRITE,
        )
        assert response.status_code == 200, response.text
    return matter["id"]


def _decide(client, matter_id: str, decision: str, docs: list[dict]) -> None:
    for doc in docs:
        response = client.put(
            f"/api/matters/{matter_id}/documents/{doc['id']}/decision",
            json={"decision": decision},
            headers=WRITE,
        )
        assert response.status_code == 200, response.text


def _settings(**changes) -> dict:
    return {"prefix": "SYN", "start": 1, "padding": 7, "volume": "SYN_PROD001",
            "designation": "CONFIDENTIAL"} | changes  # fmt: skip


def _volume(client, matter_id: str, row: dict, tmp_path):
    archive = client.get(f"/api/matters/{matter_id}/productions/{row['id']}/download")
    assert archive.status_code == 200
    with zipfile.ZipFile(io.BytesIO(archive.content)) as zipped:
        zipped.extractall(tmp_path)
        names = zipped.namelist()
    return tmp_path / row["volume"], names


def test_a_production_has_load_files_families_and_passes_its_checks(
    client, tmp_path
) -> None:
    matter_id = _matter(client)
    docs = client.get(f"/api/matters/{matter_id}/documents").json()
    with_attachments = [d for d in docs if d["attachments"]][:3]
    _decide(client, matter_id, "produce", with_attachments)
    built = client.post(
        f"/api/matters/{matter_id}/productions", json=_settings(), headers=WRITE
    )
    assert built.status_code == 200, built.text
    row = built.json()
    summary = row["summary"]
    assert row["begin_bates"] == "SYN0000001"
    assert all(c["passed"] for c in summary["checks"]), summary["checks"]

    volume, names = _volume(client, matter_id, row, tmp_path)
    assert f"SYN_PROD001/DATA/SYN_PROD001.dat" in names
    assert f"SYN_PROD001/DATA/SYN_PROD001.opt" in names
    header, rows = loadfiles.read_dat(
        (volume / "DATA" / "SYN_PROD001.dat").read_bytes()
    )
    pages = loadfiles.read_opt((volume / "DATA" / "SYN_PROD001.opt").read_bytes())
    assert header == list(loadfiles.FIELDS)
    assert len(pages) == summary["pages"] and pages[-1].key == row["end_bates"]
    parents = [r for r in rows if not r["PARENTBATES"]]
    assert len(parents) == len(with_attachments)
    for parent in parents:
        children = [r for r in rows if r["PARENTBATES"] == parent["BEGBATES"]]
        assert children and parent["ATTACHBATES"] == "; ".join(
            c["BEGBATES"] for c in children
        )
        assert parent["ENDATTACH"] == children[-1]["ENDBATES"]
        # Children follow their parent directly in Bates order.
        assert int(children[0]["BEGBATES"][3:]) == int(parent["ENDBATES"][3:]) + 1
    # Natives match the hash taken at collection.
    assert any(r["NATIVELINK"] for r in rows)
    assert all(c.passed for c in verify_production.verify(volume))


def test_the_next_volume_continues_and_numbers_are_never_reused(client) -> None:
    matter_id = _matter(client)
    docs = client.get(f"/api/matters/{matter_id}/documents").json()
    _decide(client, matter_id, "produce", docs[:1])
    first = client.post(
        f"/api/matters/{matter_id}/productions", json=_settings(), headers=WRITE
    ).json()
    suggested = client.get(f"/api/matters/{matter_id}/productions/next").json()
    assert (
        suggested["prefix"] == "SYN"
        and suggested["start"] == first["summary"]["end_number"] + 1
    )
    reused = client.post(
        f"/api/matters/{matter_id}/productions",
        json=_settings(volume="SYN_PROD002", start=first["summary"]["end_number"]),
        headers=WRITE,
    )
    assert reused.status_code == 409 and "already produced" in reused.json()["detail"]
    same_volume = client.post(
        f"/api/matters/{matter_id}/productions",
        json=_settings(start=999),
        headers=WRITE,
    )
    assert same_volume.status_code == 409


def test_a_redaction_document_needs_boxes_and_its_boxes_are_burned_in(
    client, tmp_path
) -> None:
    matter_id = _matter(client)
    docs = client.get(f"/api/matters/{matter_id}/documents").json()
    target = next(d for d in docs if "sensitive" in d["hint_kinds"])
    _decide(client, matter_id, "redact", [target])
    refused = client.post(
        f"/api/matters/{matter_id}/productions", json=_settings(), headers=WRITE
    )
    assert (
        refused.status_code == 409 and "Draw the redactions" in refused.json()["detail"]
    )

    words = validation_run.sensitive_words(synthetic_mailbox.brief(SEED))
    pdf = client.get(
        f"/api/matters/{matter_id}/documents/{target['id']}/parts/0.pdf"
    ).content
    boxes, hidden = [], []
    for word in words:
        found = validation_run.find_boxes(pdf, word)
        if found:
            hidden.append(word)
        boxes += [b | {"part": 0, "reason": "Personal information"} for b in found]
    assert boxes, "the synthetic sensitive document shows a sensitive word on its page"
    saved = client.put(
        f"/api/matters/{matter_id}/documents/{target['id']}/redactions",
        json={"boxes": boxes},
        headers=WRITE,
    )
    assert saved.status_code == 200, saved.text
    built = client.post(
        f"/api/matters/{matter_id}/productions", json=_settings(), headers=WRITE
    )
    assert built.status_code == 200, built.text
    volume, _ = _volume(client, matter_id, built.json(), tmp_path)
    _, rows = loadfiles.read_dat((volume / "DATA" / "SYN_PROD001.dat").read_bytes())
    parent = rows[0]
    assert parent["REDACTED"] == "Y" and parent["NATIVELINK"] == ""
    # No native anywhere in a family with a redaction (an email native carries its attachments).
    assert not any(
        r["NATIVELINK"] for r in rows if r["BEGATTACH"] == parent["BEGATTACH"]
    )
    text = (volume / loadfiles.posix_path(parent["TEXTLINK"])).read_text()
    for word in hidden:
        assert word not in text
        assert word not in (volume / "DATA" / "SYN_PROD001.dat").read_text(
            encoding="utf-8-sig"
        )
    assert all(c.passed for c in verify_production.verify(volume))


@pytest.mark.parametrize(
    "box",
    [
        {"part": 0, "page": 99, "x0": 1, "y0": 1, "x1": 50, "y1": 50, "reason": "r"},
        {"part": 0, "page": 0, "x0": 1, "y0": 1, "x1": 5000, "y1": 50, "reason": "r"},
        {"part": 0, "page": 0, "x0": 1, "y0": 1, "x1": 50, "y1": 50, "reason": ""},
        {"part": 42, "page": 0, "x0": 1, "y0": 1, "x1": 50, "y1": 50, "reason": "r"},
    ],
)
def test_a_box_off_its_page_or_without_a_reason_is_refused(client, box) -> None:
    matter_id = _matter(client)
    doc = client.get(f"/api/matters/{matter_id}/documents").json()[0]
    response = client.put(
        f"/api/matters/{matter_id}/documents/{doc['id']}/redactions",
        json={"boxes": [box]},
        headers=WRITE,
    )
    assert response.status_code == 400


def test_bad_settings_are_refused_in_place() -> None:
    for bad in (
        production.Settings("abc", 1, 7, "V1"),
        production.Settings("ABC", 0, 7, "V1"),
        production.Settings("ABC", 1, 3, "V1"),
        production.Settings("ABC", 1, 7, "bad volume"),
    ):
        with pytest.raises(production.ProductionError):
            production.check_settings(bad)


def test_the_audit_trail_is_chained_and_an_edit_is_found(client) -> None:
    matter_id = _matter(client)
    assert client.get(f"/api/matters/{matter_id}/audit/verify").json()["ok"] is True
    with store._conn() as conn:
        conn.execute(
            "UPDATE audit SET detail = '{}' WHERE seq = (SELECT MIN(seq) FROM audit WHERE matter_id = ?)",
            (matter_id,),
        )
    result = client.get(f"/api/matters/{matter_id}/audit/verify").json()
    assert result["ok"] is False and result["first_bad_seq"] is not None


def test_the_validation_run_repeats_and_its_controls_fail_as_they_should(
    tmp_path,
) -> None:
    report = validation_run.run(SEED, "small", tmp_path)
    failing = [c for c in report["checks"] if not c["passed"]]
    assert not failing, failing
    names = {c["name"] for c in report["checks"]}
    assert {"Rebuilt byte for byte", "Redacted words absent", "Privileged documents absent",
            "Control: A redaction left over live text"} <= names  # fmt: skip
    assert report["production"]["redacted_pages"] > 0
