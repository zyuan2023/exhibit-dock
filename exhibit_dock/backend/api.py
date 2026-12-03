"""Thin routes over the modules.

Every route but ``/api/config`` knows its caller (``door_auth.current_user``: the
signed-in member in shared mode, ``local`` otherwise), and every matter is looked up
with its owner, so another person's matter answers 404. Every write also needs the
``X-Exhibit-Dock`` header and an allowed Host/Origin (``main``).
"""

import dataclasses
import json
import re
import shutil
import threading
import time
import typing

import fastapi
import httpx
from fastapi import responses

from exhibit_dock.backend import brief as brief_module
from exhibit_dock.backend import collect
from exhibit_dock.backend import config
from exhibit_dock.backend import demo_mailbox
from exhibit_dock.backend import documents as documents_module
from exhibit_dock.backend import door_auth
from exhibit_dock.backend import export
from exhibit_dock.backend import ai_assist
from exhibit_dock.backend import audit_chain
from exhibit_dock.backend import gmail_client
from exhibit_dock.backend import imaging
from exhibit_dock.backend import production
from exhibit_dock.backend import redaction
from exhibit_dock.backend import render
from exhibit_dock.backend import sealing
from exhibit_dock.backend import search
from exhibit_dock.backend import store
from exhibit_dock.backend import synthetic_mailbox

MailboxFactory = typing.Callable[[dict], gmail_client.Mailbox]
User = typing.Annotated[str, fastapi.Depends(door_auth.current_user)]
_PENDING_TTL = 600.0


@dataclasses.dataclass
class _Pending:
    auth: gmail_client.PendingAuth
    owner: str
    matter_id: str
    custodian: str
    created: float


class Deps:
    def __init__(
        self,
        http: httpx.Client | None = None,
        mailbox_factory: MailboxFactory | None = None,
        ai_provider: typing.Callable[[ai_assist.Settings], ai_assist.Provider]
        | None = None,
    ) -> None:
        self.http = http or httpx.Client(timeout=30.0)
        self.mailbox_factory = mailbox_factory or self.default_mailbox
        self.ai_provider = ai_provider or ai_assist.provider_for
        self.pending: dict[str, _Pending] = {}
        self.lock = threading.Lock()

    def default_mailbox(self, account: dict) -> gmail_client.Mailbox:
        secret = sealing.open_sealed(account["id"], account["sealed_secret"])
        if account["kind"] == "demo":
            return demo_mailbox.DemoMailbox(secret)
        if account["kind"] == "synthetic":
            spec = json.loads(secret)
            return synthetic_mailbox.SyntheticMailbox(
                spec["custodian"], int(spec["seed"]), spec["size"]
            )
        client = config.google_client()
        if client is None:
            raise gmail_client.GmailError(
                "Google sign-in is not set up on this computer."
            )
        return gmail_client.GmailMailbox(self.http, client, secret)


def _matter(matter_id: str, user: str) -> dict:
    matter = store.get_matter(matter_id, user)
    if matter is None:
        raise fastapi.HTTPException(404, "That matter does not exist.")
    return matter


def _brief(matter: dict) -> brief_module.Brief:
    return brief_module.from_dict(matter["brief"])


def _documents(
    matter_id: str, user: str
) -> tuple[dict, list[documents_module.Document]]:
    matter = _matter(matter_id, user)
    rows = store.list_messages(matter_id)
    docs = documents_module.build(
        rows,
        store.decisions(matter_id),
        _brief(matter),
        lambda relative: collect.read_native(matter_id, relative),
    )
    return matter, docs


def _document(
    matter_id: str, doc_id: str, user: str
) -> tuple[dict, documents_module.Document]:
    matter, docs = _documents(matter_id, user)
    for document in docs:
        if document.id == doc_id:
            return matter, document
    raise fastapi.HTTPException(404, "That document is not in this matter.")


def _summary(
    document: documents_module.Document, zone: str, redactions: int = 0
) -> dict:
    kinds = sorted({h.kind for h in document.hints})
    return {
        "id": document.id,
        "file_name": f"{document.file_stem}.pdf",
        "subject": document.first.parsed.subject,
        "sender": document.first.parsed.sender,
        "first_at": documents_module.full_timestamp(document.first.internal_ms, zone),
        "first_ms": document.first.internal_ms,
        "last_ms": document.messages[-1].internal_ms,
        "messages": len(document.messages),
        "attachments": document.attachment_count,
        "custodians": document.custodians,
        "decision": document.decision,
        "new_since_decision": document.new_since_decision,
        "redactions": redactions,
        "title": document.title,
        "note": document.note,
        "hint_kinds": kinds,
        "issues": sorted({h.label for h in document.hints if h.kind == "issue"}),
        "date_drift": any(m.date_drift for m in document.messages),
        "type": documents_module.document_type(document),
    }


def _detail(
    document: documents_module.Document, zone: str, redactions: int = 0
) -> dict:
    out = _summary(document, zone, redactions)
    out["items"] = [
        {
            "from": m.parsed.sender,
            "to": m.parsed.to,
            "cc": m.parsed.cc,
            "bcc": m.parsed.bcc,
            "subject": m.parsed.subject,
            "date_header": m.parsed.date_header,
            "received": documents_module.full_timestamp(m.internal_ms, zone),
            "message_id": m.parsed.message_id,
            "custodians": m.custodians,
            "body": m.parsed.body_text,
            "was_html": m.parsed.body_was_html,
            "date_drift": m.date_drift,
            "sha256": m.sha256,
            "attachments": [
                {
                    "filename": a.filename,
                    "type": documents_module.attachment_type(a.content_type),
                    "size": a.size,
                    "sha256": a.sha256,
                }
                for a in m.parsed.attachments
            ],
        }
        for m in document.messages
    ]
    out["hints"] = [dataclasses.asdict(h) for h in document.hints]
    return out


def _account_view(account: dict) -> dict:
    return {
        "id": account["id"],
        "custodian": account["custodian"],
        "address": account["address"],
        "kind": account["kind"].split(":")[0],
        "connected": not account["kind"].endswith(":disconnected"),
        "connected_ms": account["connected_ms"],
    }


def build_router(deps: Deps) -> fastapi.APIRouter:
    router = fastapi.APIRouter(prefix="/api")

    @router.get("/config")
    def get_config() -> dict:
        return {
            "google_ready": config.google_client() is not None,
            "shared": config.shared_mode(),
            "redirect_uri": f"{config.public_origin()}/api/oauth/callback",
            "demo_custodians": list(demo_mailbox.DEMO_CUSTODIANS),
            "decisions": list(documents_module.DECISIONS),
            "redaction_reasons": list(redaction.REASONS),
            "bulk_redaction_reasons": [
                r for r in redaction.REASONS if r not in NO_BULK_REASONS
            ],
            "search_detectors": [
                {"kind": d.kind, "label": d.label, "numeric": d.numeric}
                for d in search.DETECTORS
            ],
            "synthetic_custodians": list(synthetic_mailbox.CUSTODIANS),
            "synthetic_sizes": list(synthetic_mailbox.SIZES),
        }

    @router.get("/whoami")
    def whoami(user: User) -> dict:
        return {"email": user, "shared": config.shared_mode()}

    @router.post("/auth/logout")
    def logout(request: fastapi.Request) -> responses.JSONResponse:
        response = responses.JSONResponse(
            {"next": "/auth/door/logout" if config.shared_mode() else "/"}
        )
        door_auth.end_session(request, response)
        return response

    # -- matters -------------------------------------------------------------

    @router.get("/matters")
    def matters(user: User) -> list[dict]:
        return store.list_matters(user)

    @router.post("/matters")
    def create_matter(body: typing.Annotated[dict, fastapi.Body()], user: User) -> dict:
        name = str(body.get("name", "")).strip()
        if not name:
            raise fastapi.HTTPException(400, "Give the matter a name.")
        try:
            brief = brief_module.from_dict(body.get("brief") or {})
        except (ValueError, KeyError) as error:
            raise fastapi.HTTPException(400, "Choose a valid time zone.") from error
        matter = store.create_matter(name, brief_module.to_dict(brief), user, "")
        store.set_matter_key(matter["id"], sealing.new_matter_key(matter["id"]))
        store.audit(matter["id"], "matter_created", {"name": name, "by": user})
        return matter

    @router.get("/matters/{matter_id}")
    def get_matter(matter_id: str, user: User) -> dict:
        matter = _matter(matter_id, user)
        return {**matter, "queries": brief_module.gmail_queries(_brief(matter))}

    @router.put("/matters/{matter_id}")
    def update_matter(
        matter_id: str, body: typing.Annotated[dict, fastapi.Body()], user: User
    ) -> dict:
        matter = _matter(matter_id, user)
        name = str(body.get("name", matter["name"])).strip() or matter["name"]
        try:
            brief = brief_module.from_dict(body.get("brief") or {})
        except (ValueError, KeyError) as error:
            raise fastapi.HTTPException(400, "Choose a valid time zone.") from error
        store.update_matter(matter_id, name, brief_module.to_dict(brief))
        store.audit(matter_id, "brief_updated", {"name": name})
        return get_matter(matter_id, user)

    # -- accounts ------------------------------------------------------------

    @router.get("/matters/{matter_id}/accounts")
    def accounts(matter_id: str, user: User) -> list[dict]:
        _matter(matter_id, user)
        return [_account_view(a) for a in store.list_accounts(matter_id)]

    @router.post("/matters/{matter_id}/accounts/demo")
    def add_demo(
        matter_id: str, body: typing.Annotated[dict, fastapi.Body()], user: User
    ) -> dict:
        _matter(matter_id, user)
        mailbox_key = str(body.get("mailbox", ""))
        if mailbox_key not in demo_mailbox.DEMO_CUSTODIANS:
            raise fastapi.HTTPException(400, "Pick one of the demo mailboxes.")
        custodian = str(body.get("custodian") or mailbox_key.title()).strip()
        account = store.add_account(
            matter_id,
            custodian,
            demo_mailbox.DemoMailbox(mailbox_key).address(),
            "demo",
            "",
        )
        sealed = sealing.seal(account["id"], mailbox_key)
        _set_secret(matter_id, account["id"], sealed)
        store.audit(
            matter_id,
            "account_connected",
            {"custodian": custodian, "address": account["address"], "kind": "demo"},
        )
        return _account_view({**account, "sealed_secret": sealed})

    @router.post("/matters/{matter_id}/accounts/synthetic")
    def add_synthetic(
        matter_id: str, body: typing.Annotated[dict, fastapi.Body()], user: User
    ) -> dict:
        """A generated mailbox of invented people: the same seed gives the same bytes,
        so a production built from it can be rebuilt and compared hash for hash."""
        _matter(matter_id, user)
        key = str(body.get("custodian", ""))
        size = str(body.get("size", "small"))
        if (
            key not in synthetic_mailbox.CUSTODIANS
            or size not in synthetic_mailbox.SIZES
        ):
            raise fastapi.HTTPException(400, "Pick a synthetic mailbox and a size.")
        try:
            seed = int(body.get("seed", 7))
        except (TypeError, ValueError) as error:
            raise fastapi.HTTPException(400, "The seed is a whole number.") from error
        if not 0 <= seed < 2**31:
            raise fastapi.HTTPException(400, "The seed is a whole number.")
        mailbox = synthetic_mailbox.SyntheticMailbox(key, seed, size)
        custodian = str(body.get("custodian_name") or key.title()).strip()
        account = store.add_account(
            matter_id, custodian, mailbox.address(), "synthetic", ""
        )
        sealed = sealing.seal(
            account["id"], json.dumps({"custodian": key, "seed": seed, "size": size})
        )
        _set_secret(matter_id, account["id"], sealed)
        store.audit(
            matter_id,
            "account_connected",
            {
                "custodian": custodian,
                "address": account["address"],
                "kind": "synthetic",
                "seed": seed,
                "size": size,
            },
        )
        return _account_view({**account, "sealed_secret": sealed})

    @router.post("/matters/{matter_id}/accounts/google")
    def start_google(
        matter_id: str, body: typing.Annotated[dict, fastapi.Body()], user: User
    ) -> dict:
        _matter(matter_id, user)
        client = config.google_client()
        if client is None:
            raise fastapi.HTTPException(409, "Gmail connection is not set up here yet.")
        custodian = str(body.get("custodian", "")).strip()
        if not custodian:
            raise fastapi.HTTPException(400, "Name the person whose mailbox this is.")
        auth = gmail_client.begin_auth(
            client[0], f"{config.public_origin()}/api/oauth/callback"
        )
        with deps.lock:
            now = time.monotonic()
            for state in [
                s for s, p in deps.pending.items() if now - p.created > _PENDING_TTL
            ]:
                deps.pending.pop(state, None)
            deps.pending[auth.state] = _Pending(auth, user, matter_id, custodian, now)
        return {"url": auth.url}

    @router.get("/oauth/callback")
    def oauth_callback(
        request: fastapi.Request, state: str = "", code: str = "", error: str = ""
    ) -> responses.RedirectResponse:
        try:
            user = door_auth.current_user(request)
        except fastapi.HTTPException:
            return responses.RedirectResponse("/#/signin", status_code=303)
        with deps.lock:
            pending = deps.pending.get(state)
            # Only the person who started this connection may finish it.
            if pending is not None and pending.owner == user:
                deps.pending.pop(state, None)
            else:
                pending = None
        if pending is None or time.monotonic() - pending.created > _PENDING_TTL:
            return responses.RedirectResponse("/#/?connect=expired", status_code=303)
        target = f"/#/matters/{pending.matter_id}/sources"
        client = config.google_client()
        if error or not code or client is None:
            return responses.RedirectResponse(
                f"{target}?connect=declined", status_code=303
            )
        try:
            refresh = gmail_client.exchange_code(deps.http, client, pending.auth, code)
            mailbox = gmail_client.GmailMailbox(deps.http, client, refresh)
            address = mailbox.address()
        except gmail_client.GmailError:
            return responses.RedirectResponse(
                f"{target}?connect=failed", status_code=303
            )
        account = store.add_account(
            pending.matter_id, pending.custodian, address, "gmail", ""
        )
        _set_secret(
            pending.matter_id, account["id"], sealing.seal(account["id"], refresh)
        )
        store.audit(
            pending.matter_id,
            "account_connected",
            {
                "custodian": pending.custodian,
                "address": address,
                "kind": "gmail",
                "by": user,
            },
        )
        return responses.RedirectResponse(f"{target}?connect=ok", status_code=303)

    @router.delete("/matters/{matter_id}/accounts/{account_id}")
    def disconnect(matter_id: str, account_id: str, user: User) -> dict:
        _matter(matter_id, user)
        account = store.get_account(matter_id, account_id)
        if account is None:
            raise fastapi.HTTPException(404, "That account is not in this matter.")
        revoked = False
        if account["kind"] == "gmail" and account["sealed_secret"]:
            revoked = gmail_client.revoke(
                deps.http, sealing.open_sealed(account["id"], account["sealed_secret"])
            )
        store.remove_account_secret(matter_id, account_id)
        store.audit(
            matter_id,
            "account_disconnected",
            {"address": account["address"], "revoked_at_google": revoked},
        )
        return {"ok": True, "revoked": revoked}

    # -- collection ----------------------------------------------------------

    @router.post("/matters/{matter_id}/accounts/{account_id}/collect")
    def collect_account(matter_id: str, account_id: str, user: User) -> dict:
        matter = _matter(matter_id, user)
        account = store.get_account(matter_id, account_id)
        if account is None:
            raise fastapi.HTTPException(404, "That account is not in this matter.")
        if account["kind"].endswith(":disconnected"):
            raise fastapi.HTTPException(
                409, "This account is disconnected. Connect it again to collect."
            )
        try:
            mailbox = deps.mailbox_factory(account)
            return collect.run(
                matter_id, account, mailbox, brief_module.gmail_queries(_brief(matter))
            )
        except gmail_client.GmailError as error:
            raise fastapi.HTTPException(502, str(error)) from error

    @router.get("/matters/{matter_id}/runs")
    def runs(matter_id: str, user: User) -> list[dict]:
        _matter(matter_id, user)
        names = {a["id"]: a for a in store.list_accounts(matter_id)}
        failures: dict[str, list[dict]] = {}
        for failure in store.list_failures(matter_id):
            failures.setdefault(failure["run_id"], []).append(
                {"gmail_id": failure["gmail_id"], "error": failure["error"]}
            )
        return [
            {**run, "custodian": names.get(run["account_id"], {}).get("custodian", ""),
             "address": names.get(run["account_id"], {}).get("address", ""),
             "failures": failures.get(run["id"], [])}
            for run in store.list_runs(matter_id)
        ]  # fmt: skip

    # -- review --------------------------------------------------------------

    @router.get("/matters/{matter_id}/documents")
    def list_documents(matter_id: str, user: User) -> list[dict]:
        matter, docs = _documents(matter_id, user)
        zone = _brief(matter).time_zone
        boxes = store.redactions(matter_id)
        return [_summary(d, zone, len(boxes.get(d.id, []))) for d in docs]

    @router.get("/matters/{matter_id}/documents/{doc_id}")
    def get_document(matter_id: str, doc_id: str, user: User) -> dict:
        matter, document = _document(matter_id, doc_id, user)
        boxes = store.redactions(matter_id).get(doc_id, [])
        return _detail(document, _brief(matter).time_zone, len(boxes))

    @router.put("/matters/{matter_id}/documents/{doc_id}/decision")
    def decide(
        matter_id: str,
        doc_id: str,
        body: typing.Annotated[dict, fastapi.Body()],
        user: User,
    ) -> dict:
        matter, document = _document(matter_id, doc_id, user)
        value = str(body.get("decision", ""))
        if value not in documents_module.DECISIONS:
            raise fastapi.HTTPException(400, "Choose one of the review decisions.")
        title = str(body.get("title", document.title)).strip()[:120]
        note = str(body.get("note", document.note)).strip()[:2000]
        store.set_decisions(
            matter_id, document.doc_keys, value, {"title": title, "note": note}
        )
        store.audit(
            matter_id,
            "decision",
            {"document": f"{document.file_stem}.pdf", "decision": value, "note": note},
        )
        return get_document(matter_id, doc_id, user)

    @router.get("/matters/{matter_id}/documents/{doc_id}/preview.pdf")
    def preview(matter_id: str, doc_id: str, user: User) -> responses.Response:
        matter, document = _document(matter_id, doc_id, user)
        rendered = render.render_document(document, _brief(matter).time_zone)
        return responses.Response(
            rendered.pdf,
            media_type="application/pdf",
            headers={
                "Content-Disposition": f'inline; filename="{document.file_stem}.pdf"',
                "Cache-Control": "no-store",
            },
        )

    # -- redaction -----------------------------------------------------------

    def _parts(
        matter_id: str, doc_id: str, user: str
    ) -> tuple[dict, documents_module.Document, list[production.Part]]:
        matter, document = _document(matter_id, doc_id, user)
        parts = production.family_parts(
            document,
            _brief(matter).time_zone,
            lambda rel: collect.read_native(matter_id, rel),
        )
        return matter, document, parts

    @router.get("/matters/{matter_id}/documents/{doc_id}/parts")
    def parts(matter_id: str, doc_id: str, user: User) -> list[dict]:
        _, _, found = _parts(matter_id, doc_id, user)
        return [
            {
                "index": part.index,
                "kind": "email" if part.is_parent else "attachment",
                "filename": part.filename,
                "pages": [
                    {"width": w, "height": h} for w, h in imaging.page_sizes(part.pdf)
                ],
            }
            for part in found
        ]

    @router.get("/matters/{matter_id}/documents/{doc_id}/parts/{index}.pdf")
    def part_pdf(
        matter_id: str, doc_id: str, index: int, user: User
    ) -> responses.Response:
        """The rendering redaction boxes are drawn on (unstamped, unredacted)."""
        _, _, found = _parts(matter_id, doc_id, user)
        if not 0 <= index < len(found):
            raise fastapi.HTTPException(404, "That part is not in this document.")
        return responses.Response(
            found[index].pdf,
            media_type="application/pdf",
            headers={"Cache-Control": "no-store"},
        )

    @router.get(
        "/matters/{matter_id}/documents/{doc_id}/parts/{index}/pages/{page}.png"
    )
    def page_image(
        matter_id: str, doc_id: str, index: int, page: int, user: User
    ) -> responses.Response:
        _, _, found = _parts(matter_id, doc_id, user)
        if not 0 <= index < len(found):
            raise fastapi.HTTPException(404, "That part is not in this document.")
        if not 0 <= page < len(imaging.page_sizes(found[index].pdf)):
            raise fastapi.HTTPException(404, "That page is not in this part.")
        return responses.Response(
            imaging.page_png(found[index].pdf, page),
            media_type="image/png",
            headers={"Cache-Control": "no-store"},
        )

    @router.get("/matters/{matter_id}/documents/{doc_id}/redactions")
    def get_redactions(matter_id: str, doc_id: str, user: User) -> dict:
        _document(matter_id, doc_id, user)
        boxes = store.redactions(matter_id).get(doc_id, [])
        return {"boxes": [_box_view(b) for b in boxes]}

    @router.put("/matters/{matter_id}/documents/{doc_id}/redactions")
    def put_redactions(
        matter_id: str,
        doc_id: str,
        body: typing.Annotated[dict, fastapi.Body()],
        user: User,
    ) -> dict:
        _, document, found = _parts(matter_id, doc_id, user)
        raw = body.get("boxes")
        if not isinstance(raw, list) or len(raw) > 2000:
            raise fastapi.HTTPException(400, "Send the redaction boxes as a list.")
        boxes = [_valid_box(item, found) for item in raw]
        store.set_redactions(matter_id, doc_id, boxes)
        store.audit(
            matter_id,
            "redactions_saved",
            {
                "document": f"{document.file_stem}.pdf",
                "boxes": len(boxes),
                "reasons": sorted({b["reason"] for b in boxes}),
            },
        )
        return {"boxes": [_box_view(b) for b in boxes]}

    # -- search, and redaction by search ---------------------------------------

    def _read(matter_id: str):  # noqa: ANN202
        return lambda relative: collect.read_native(matter_id, relative)

    @router.post("/matters/{matter_id}/search")
    def run_search(
        matter_id: str, body: typing.Annotated[dict, fastapi.Body()], user: User
    ) -> dict:
        matter, docs = _documents(matter_id, user)
        alternatives, kinds = _search_terms(body)
        wanted = body.get("decisions") or []
        if not isinstance(wanted, list) or not set(wanted) <= set(
            documents_module.DECISIONS
        ):
            raise fastapi.HTTPException(400, "Unknown decision in the filter.")
        zone = _brief(matter).time_zone
        boxes = store.redactions(matter_id)
        found = []
        searched = 0
        for document in docs:
            if wanted and document.decision not in wanted:
                continue
            searched += 1
            texts = search.corpus(document, zone, _read(matter_id))
            hits = search.match_document(texts, alternatives, kinds)
            if hits:
                found.append(
                    {
                        **_summary(document, zone, len(boxes.get(document.id, []))),
                        "parts": [
                            {"index": t.index, "filename": t.filename, "kind": t.kind}
                            for t in texts
                        ],
                        "hits": [dataclasses.asdict(h) for h in hits],
                    }
                )
        return {"searched": searched, "documents": found}

    @router.post("/matters/{matter_id}/redactions/propose")
    def propose_redactions(
        matter_id: str, body: typing.Annotated[dict, fastapi.Body()], user: User
    ) -> dict:
        """Boxes a search would place, for a person to review; nothing is saved."""
        matter, docs = _documents(matter_id, user)
        alternatives, kinds = _search_terms(body)
        reason = _bulk_reason(body)
        keep = bool(body.get("keep_last_digits"))
        only = set(body.get("documents") or [])
        zone = _brief(matter).time_zone
        out = []
        total = 0
        for document in docs:
            if document.decision not in REDACTABLE or (
                only and document.id not in only
            ):
                continue
            texts = search.corpus(document, zone, _read(matter_id))
            hits = search.match_document(texts, alternatives, kinds, limit=None)
            if not hits:
                continue
            parts = production.family_parts(document, zone, _read(matter_id))
            found = search.proposals({p.index: p.pdf for p in parts}, hits, keep)
            if not found:
                continue
            total += len(found)
            out.append(
                {
                    "id": document.id,
                    "file_name": f"{document.file_stem}.pdf",
                    "decision": document.decision,
                    "boxes": [
                        {**dataclasses.asdict(b), "reason": reason} for b in found
                    ],
                }
            )
        return {"reason": reason, "boxes": total, "documents": out}

    @router.post("/matters/{matter_id}/redactions/apply")
    def apply_redactions(
        matter_id: str, body: typing.Annotated[dict, fastapi.Body()], user: User
    ) -> dict:
        """Add reviewed proposals to the documents' saved boxes."""
        matter, docs = _documents(matter_id, user)
        reason = _bulk_reason(body)
        _, kinds = _search_terms(body)
        terms = len(search.parse_query(str(body.get("query") or "")))
        chosen = body.get("documents")
        if not isinstance(chosen, list) or not chosen or len(chosen) > 5000:
            raise fastapi.HTTPException(400, "Send the reviewed proposals as a list.")
        by_id = {d.id: d for d in docs}
        zone = _brief(matter).time_zone
        saved = store.redactions(matter_id)
        changed: list[tuple[documents_module.Document, list[dict]]] = []
        added = 0
        for item in chosen:
            document = by_id.get(str((item or {}).get("id", "")))
            if document is None:
                raise fastapi.HTTPException(404, "A document is not in this matter.")
            if document.decision not in REDACTABLE:
                raise fastapi.HTTPException(
                    409,
                    f"{document.file_stem}.pdf is not marked Produce or Needs redaction.",
                )
            raw = item.get("boxes")
            if not isinstance(raw, list) or len(raw) > 2000:
                raise fastapi.HTTPException(
                    400, "Send each document's boxes as a list."
                )
            parts = production.family_parts(document, zone, _read(matter_id))
            existing = saved.get(document.id, [])
            keys = {_box_key(b) for b in existing}
            new = []
            for box in raw:
                checked = _valid_box({**box, "reason": reason}, parts)
                if _box_key(checked) not in keys:
                    keys.add(_box_key(checked))
                    new.append(checked)
            if new:
                changed.append((document, existing + new))
                added += len(new)
        for document, boxes in changed:
            store.set_redactions(matter_id, document.id, boxes)
        # The audit trail ships with a production: it names what kind of search placed
        # the boxes and how many, never the words or numbers that were redacted.
        store.audit(
            matter_id,
            "redactions_applied_from_search",
            {
                "documents": len(changed),
                "boxes": added,
                "reason": reason,
                "detectors": kinds,
                "keyword_alternatives": terms,
            },
        )
        return {"documents": len(changed), "boxes": added}

    # -- bring-your-own AI (desktop mode only) ---------------------------------

    def _local_only() -> None:
        if config.shared_mode():
            raise fastapi.HTTPException(
                403, "AI assistance is available only in the desktop app."
            )

    @router.get("/ai/settings")
    def get_ai_settings(user: User) -> dict:
        settings = None if config.shared_mode() else ai_assist.load_settings()
        return {
            **ai_assist.public_view(settings),
            **(ai_assist.probe(settings) if settings else {"notes": []}),
            "available": not config.shared_mode(),
            "providers": ai_assist.PROVIDERS,
            "default_models": ai_assist.DEFAULT_MODELS,
            "place_labels": ai_assist.PLACE_LABELS,
            "warnings": {str(k): v for k, v in ai_assist.WARNINGS.items()},
        }

    @router.put("/ai/settings")
    def put_ai_settings(
        body: typing.Annotated[dict, fastapi.Body()], user: User
    ) -> dict:
        _local_only()
        current = ai_assist.load_settings()
        provider = str(body.get("provider", "")).strip()
        model = str(body.get("model", "")).strip()
        base_url = str(body.get("base_url", "")).strip()
        key = str(body.get("api_key", "")).strip()
        if not key and current is not None and current.provider == provider:
            key = current.api_key  # an empty field keeps the saved key
        problem = ai_assist.check_settings(provider, model, key, base_url)
        if problem:
            raise fastapi.HTTPException(400, problem)
        ai_assist.save_settings(ai_assist.Settings(provider, model, key, base_url))
        return get_ai_settings(user)

    @router.delete("/ai/settings")
    def delete_ai_settings(user: User) -> dict:
        _local_only()
        ai_assist.clear_settings()
        return get_ai_settings(user)

    @router.get("/matters/{matter_id}/ai/consent")
    def get_ai_consent(matter_id: str, user: User) -> dict:
        _matter(matter_id, user)
        return store.ai_consent(matter_id)

    @router.put("/matters/{matter_id}/ai/consent")
    def put_ai_consent(
        matter_id: str, body: typing.Annotated[dict, fastapi.Body()], user: User
    ) -> dict:
        _local_only()
        _matter(matter_id, user)
        level = body.get("level")
        if level not in (0, 1, 2):
            raise fastapi.HTTPException(400, "Pick off, questions only, or documents.")
        settings = ai_assist.load_settings()
        if level and settings is None:
            raise fastapi.HTTPException(409, "Set up an AI provider first.")
        if level and body.get("acknowledged") is not True:
            raise fastapi.HTTPException(
                400, "Read and accept the warning before turning AI on."
            )
        # The warning accepted depends on where the model runs: record that place.
        where = ai_assist.place(settings) if settings else ""
        consent = store.set_ai_consent(matter_id, level, where)
        store.audit(matter_id, "ai_consent_changed", {"level": level, "place": where})
        return consent

    def _ai(
        matter_id: str, needed: int
    ) -> tuple[ai_assist.Settings, ai_assist.Provider]:
        _local_only()
        if store.ai_consent(matter_id)["level"] < needed:
            raise fastapi.HTTPException(
                409,
                "Turn on AI for this matter first"
                + (", at the level that may read documents." if needed > 1 else "."),
            )
        settings = ai_assist.load_settings()
        if settings is None:
            raise fastapi.HTTPException(409, "Set up an AI provider first.")
        where = ai_assist.place(settings)
        agreed = store.ai_consent(matter_id)["place"] or ai_assist.INTERNET
        if ai_assist.farther(where, agreed):
            raise fastapi.HTTPException(
                409,
                f"The AI now runs {ai_assist.PLACE_LABELS[where]}, farther than when AI "
                "was turned on for this matter: read the warning and turn it on again.",
            )
        try:
            return settings, deps.ai_provider(settings)
        except ai_assist.AIError as error:
            raise fastapi.HTTPException(502, str(error)) from error

    def _question(body: dict) -> str:
        question = str(body.get("question") or "").strip()
        if not question or len(question) > ai_assist.MAX_QUESTION:
            raise fastapi.HTTPException(
                400, f"Ask a question of up to {ai_assist.MAX_QUESTION} characters."
            )
        return question

    @router.post("/matters/{matter_id}/ai/plan-search")
    def ai_plan_search(
        matter_id: str, body: typing.Annotated[dict, fastapi.Body()], user: User
    ) -> dict:
        _matter(matter_id, user)
        question = _question(body)
        settings, provider = _ai(matter_id, ai_assist.LEVEL_QUESTIONS)
        try:
            plan = ai_assist.plan_search(provider, question)
        except ai_assist.AIError as error:
            raise fastapi.HTTPException(502, str(error)) from error
        # What was sent and to whom, never what it said.
        store.audit(
            matter_id,
            "ai_request",
            {
                "task": "plan_search",
                "place": ai_assist.place(settings),
                "provider": settings.provider,
                "model": settings.model,
                "documents": 0,
                "characters_sent": len(question),
            },
        )
        return plan

    @router.post("/matters/{matter_id}/ai/review")
    def ai_review(
        matter_id: str, body: typing.Annotated[dict, fastapi.Body()], user: User
    ) -> dict:
        matter, docs = _documents(matter_id, user)
        question = _question(body)
        wanted = body.get("documents")
        if (
            not isinstance(wanted, list)
            or not wanted
            or len(wanted) > ai_assist.MAX_DOCUMENTS
        ):
            raise fastapi.HTTPException(
                400,
                f"Pick 1 to {ai_assist.MAX_DOCUMENTS} documents for the AI to read.",
            )
        settings, provider = _ai(matter_id, ai_assist.LEVEL_DOCUMENTS)
        by_id = {d.id: d for d in docs}
        zone = _brief(matter).time_zone
        texts = []
        for doc_id in dict.fromkeys(str(w) for w in wanted):
            document = by_id.get(doc_id)
            if document is None:
                raise fastapi.HTTPException(404, "A document is not in this matter.")
            if document.decision == "privileged":
                raise fastapi.HTTPException(
                    409,
                    f"{document.file_stem}.pdf is marked Privileged: it is never sent to an AI.",
                )
            texts.append(
                ai_assist.document_text(
                    document.id,
                    f"{document.file_stem}.pdf",
                    search.corpus(document, zone, _read(matter_id)),
                )
            )
        try:
            results = ai_assist.review_documents(provider, question, texts)
        except ai_assist.AIError as error:
            raise fastapi.HTTPException(502, str(error)) from error
        store.audit(
            matter_id,
            "ai_request",
            {
                "task": "review_documents",
                "place": ai_assist.place(settings),
                "provider": settings.provider,
                "model": settings.model,
                "documents": len(texts),
                "characters_sent": len(question) + sum(len(t.text) for t in texts),
            },
        )
        return {"documents": results}

    # -- production ------------------------------------------------------------

    @router.get("/matters/{matter_id}/productions/next")
    def next_production(matter_id: str, user: User) -> dict:
        matter = _matter(matter_id, user)
        earlier = store.list_productions(matter_id)
        if earlier:
            last = earlier[-1]
            prefix = last["prefix"]
            padding = int(last["summary"].get("padding", 7))
            designation = last["summary"].get("designation", "")
        else:
            letters = re.sub(r"[^A-Z]", "", matter["name"].upper())
            prefix, padding, designation = (letters[:4] or "PROD"), 7, "CONFIDENTIAL"
        start = 1 + max(
            (p["end_number"] for p in earlier if p["prefix"] == prefix), default=0
        )
        return {
            "prefix": prefix,
            "start": start,
            "padding": padding,
            "volume": f"{prefix}_PROD{len(earlier) + 1:03d}",
            "designation": designation,
        }

    @router.post("/matters/{matter_id}/productions")
    def create_production(
        matter_id: str, body: typing.Annotated[dict, fastapi.Body()], user: User
    ) -> dict:
        matter, docs = _documents(matter_id, user)
        try:
            settings = production.Settings(
                prefix=str(body.get("prefix", "")).strip().upper(),
                start=int(body.get("start", 0)),
                padding=int(body.get("padding", 7)),
                volume=str(body.get("volume", "")).strip(),
                designation=str(body.get("designation", "")).strip(),
            )
            production.check_settings(settings)
        except (TypeError, ValueError) as error:
            raise fastapi.HTTPException(
                409, str(error) or "Check the settings."
            ) from error
        earlier = store.list_productions(matter_id)
        if any(p["volume"] == settings.volume for p in earlier):
            raise fastapi.HTTPException(
                409, f"A volume named {settings.volume} already exists."
            )
        used = max(
            (p["end_number"] for p in earlier if p["prefix"] == settings.prefix),
            default=0,
        )
        if settings.start <= used:
            raise fastapi.HTTPException(
                409,
                f"{settings.label(settings.start)} was already produced. "
                f"Start at {settings.label(used + 1)} or later.",
            )
        root = config.private_dir(config.packets_dir() / matter_id / "productions")
        store.audit(
            matter_id,
            "production_requested",
            {**dataclasses.asdict(settings), "by": user},
        )
        try:
            summary = production.build(
                root,
                docs,
                settings,
                _brief(matter).time_zone,
                lambda rel: collect.read_native(matter_id, rel),
                store.redactions(matter_id),
                store.audit_trail(matter_id),
            )
        except (production.ProductionError, export.IntegrityError) as error:
            store.audit(matter_id, "production_refused", {"reason": str(error)})
            raise fastapi.HTTPException(409, str(error)) from error
        folder = root / settings.volume
        try:
            sealed = sealing.seal_bytes(matter_id, production.archive(folder))
            (root / f"{settings.volume}.zip.sealed").write_bytes(sealed)
        finally:
            shutil.rmtree(folder, ignore_errors=True)
        row = store.add_production(
            matter_id,
            settings.volume,
            settings.prefix,
            summary["begin_number"],
            summary["end_number"],
            summary,
        )
        store.audit(
            matter_id,
            "production_built",
            {
                "volume": settings.volume,
                "range": f"{summary['begin_bates']}-{summary['end_bates']}",
                "documents": summary["documents"],
                "pages": summary["pages"],
                "redacted_pages": summary["redacted_pages"],
                "manifest_sha256": summary["manifest_sha256"],
                "checks_passed": all(c["passed"] for c in summary["checks"]),
            },
        )
        return _production_view(row)

    @router.get("/matters/{matter_id}/productions")
    def list_productions(matter_id: str, user: User) -> list[dict]:
        _matter(matter_id, user)
        return [_production_view(p) for p in store.list_productions(matter_id)]

    @router.get("/matters/{matter_id}/productions/{production_id}/download")
    def download_production(
        matter_id: str, production_id: str, user: User
    ) -> responses.Response:
        _matter(matter_id, user)
        row = store.get_production(matter_id, production_id)
        if row is None:
            raise fastapi.HTTPException(404, "That production does not exist.")
        sealed = (
            config.packets_dir()
            / matter_id
            / "productions"
            / f"{row['volume']}.zip.sealed"
        )
        if not sealed.is_file():
            raise fastapi.HTTPException(410, "That production has been removed.")
        data = sealing.open_bytes(matter_id, sealed.read_bytes())
        store.audit(
            matter_id, "production_downloaded", {"volume": row["volume"], "by": user}
        )
        return responses.Response(
            data,
            media_type="application/zip",
            headers={
                "Content-Disposition": f'attachment; filename="{row["volume"]}.zip"',
                "Cache-Control": "no-store",
            },
        )

    @router.get("/matters/{matter_id}/audit/verify")
    def verify_audit(matter_id: str, user: User) -> dict:
        _matter(matter_id, user)
        entries = store.audit_trail(matter_id)
        broken = audit_chain.first_broken(entries)
        return {"ok": broken is None, "entries": len(entries), "first_bad_seq": broken}

    # -- export --------------------------------------------------------------

    @router.post("/matters/{matter_id}/exports")
    def create_export(matter_id: str, user: User) -> dict:
        matter, docs = _documents(matter_id, user)
        if not any(d.decision in ("produce", "redact", "privileged") for d in docs):
            raise fastapi.HTTPException(
                409,
                "Mark at least one document Produce, Needs redaction or Privileged first.",
            )
        root = config.packets_dir() / matter_id
        log = [
            {
                key: run[key]
                for key in (
                    "query",
                    "started_ms",
                    "finished_ms",
                    "found",
                    "added",
                    "history_id",
                    "error",
                    "failed",
                )
            }
            | {
                "account": run["address"],
                "custodian": run["custodian"],
                "not_collected": run["failures"],
            }
            for run in runs(matter_id, user)
        ]
        try:
            summary = export.build(
                root,
                docs,
                _brief(matter),
                lambda rel: collect.read_native(matter_id, rel),
                log,
            )
        except export.IntegrityError as error:
            store.audit(matter_id, "export_refused", {"reason": str(error)})
            raise fastapi.HTTPException(
                409,
                f"Nothing was exported: {error}. The stored copy may have been "
                "altered; look into it before building the folder.",
            ) from error
        # Only the sealed archives are kept: the plaintext folders are removed at once.
        # The privileged set is its own archive, never inside the handoff.
        names = [summary["folder"], summary["privileged_folder"]]
        try:
            for name in filter(None, names):
                sealed = sealing.seal_bytes(matter_id, export.archive(root / name))
                (root / f"{name}.zip.sealed").write_bytes(sealed)
        finally:
            for name in filter(None, names):
                shutil.rmtree(root / name, ignore_errors=True)
        row = store.add_export(matter_id, summary["folder"], summary)
        store.audit(
            matter_id,
            "export_built",
            {
                "folder": summary["folder"],
                "documents": summary["documents"],
                "privileged": summary["privileged"],
            },
        )
        return row

    @router.get("/matters/{matter_id}/exports")
    def list_exports(matter_id: str, user: User) -> list[dict]:
        _matter(matter_id, user)
        return store.list_exports(matter_id)

    @router.get("/matters/{matter_id}/exports/{export_id}/download")
    def download(
        matter_id: str, export_id: str, user: User, part: str = "handoff"
    ) -> responses.Response:
        """The handoff zip; ``part=privileged`` is the separate privileged set."""
        _matter(matter_id, user)
        row = store.get_export(matter_id, export_id)
        if row is None:
            raise fastapi.HTTPException(404, "That export does not exist.")
        if part == "handoff":
            name = row["folder"]
        elif part == "privileged" and row["summary"].get("privileged_folder"):
            name = row["summary"]["privileged_folder"]
        else:
            raise fastapi.HTTPException(404, "That export has no such part.")
        sealed = config.packets_dir() / matter_id / f"{name}.zip.sealed"
        if not sealed.is_file():
            raise fastapi.HTTPException(410, "That export has been removed.")
        data = sealing.open_bytes(matter_id, sealed.read_bytes())
        store.audit(
            matter_id,
            "privileged_downloaded" if part == "privileged" else "export_downloaded",
            {"folder": name, "by": user},
        )
        return responses.Response(
            data,
            media_type="application/zip",
            headers={
                "Content-Disposition": f'attachment; filename="{name}.zip"',
                "Cache-Control": "no-store",
            },
        )

    @router.get("/matters/{matter_id}/activity")
    def activity(matter_id: str, user: User) -> list[dict]:
        _matter(matter_id, user)
        return store.audit_log(matter_id)

    return router


_BOX_FIELDS = ("x0", "y0", "x1", "y1")
# Only documents that will be produced take redactions (privileged ones are withheld whole).
REDACTABLE = ("produce", "redact")
# Reasons a search may not apply in bulk. Redacting for relevance ("non-responsive") inside
# produced documents is disfavoured by many courts and usually needs the other side's
# agreement or an order, so it is drawn by hand, box by box, never by keyword.
NO_BULK_REASONS = ("Non-responsive",)


def _box_key(box: dict) -> tuple:
    return (box["part"], box["page"], *(round(float(box[k]), 1) for k in _BOX_FIELDS))


def _search_terms(body: dict) -> tuple[tuple[search.Alternative, ...], list[str]]:
    query = body.get("query") or ""
    kinds = body.get("detectors") or []
    if not isinstance(query, str) or not isinstance(kinds, list):
        raise fastapi.HTTPException(400, "Send a query and a list of detectors.")
    unknown = [k for k in kinds if k not in search.BY_KIND]
    if unknown:
        raise fastapi.HTTPException(400, f"Unknown detector: {unknown[0]}")
    try:
        alternatives = search.parse_query(query)
    except search.QueryError as error:
        raise fastapi.HTTPException(400, str(error)) from error
    if not alternatives and not kinds:
        raise fastapi.HTTPException(
            400, "Type words to search for, or pick a detector."
        )
    return alternatives, list(dict.fromkeys(kinds))


def _bulk_reason(body: dict) -> str:
    reason = str(body.get("reason") or "").strip()
    if reason in NO_BULK_REASONS:
        raise fastapi.HTTPException(
            400,
            "Non-responsive redactions cannot be applied by search: courts often refuse "
            "relevance redactions without an agreement or order. Draw them by hand if "
            "counsel approves.",
        )
    if reason not in redaction.REASONS:
        raise fastapi.HTTPException(400, "Pick a redaction reason from the list.")
    return reason


def _box_view(box: dict) -> dict:
    return {key: box[key] for key in ("part", "page", *_BOX_FIELDS, "reason")}


def _valid_box(item: object, parts: list[production.Part]) -> dict:
    """One redaction box, checked against the page it is drawn on."""
    if not isinstance(item, dict):
        raise fastapi.HTTPException(400, "Each redaction is a box.")
    try:
        index, page = int(item["part"]), int(item["page"])
        x0, y0, x1, y1 = (float(item[k]) for k in _BOX_FIELDS)
    except (KeyError, TypeError, ValueError) as error:
        raise fastapi.HTTPException(
            400, "A redaction box is missing a position."
        ) from error
    reason = str(item.get("reason", "")).strip()
    if not reason or len(reason) > 80:
        raise fastapi.HTTPException(400, "Give every redaction a reason.")
    if not 0 <= index < len(parts):
        raise fastapi.HTTPException(
            400, "A redaction is on a part that does not exist."
        )
    sizes = imaging.page_sizes(parts[index].pdf)
    if not 0 <= page < len(sizes):
        raise fastapi.HTTPException(
            400, "A redaction is on a page that does not exist."
        )
    width, height = sizes[page]
    if not (0 <= x0 < x1 <= width + 0.5 and 0 <= y0 < y1 <= height + 0.5):
        raise fastapi.HTTPException(400, "A redaction box is outside its page.")
    if (x1 - x0) < 2 or (y1 - y0) < 2:
        raise fastapi.HTTPException(400, "A redaction box is too small to see.")
    return {
        "part": index,
        "page": page,
        "x0": round(x0, 2),
        "y0": round(y0, 2),
        "x1": round(x1, 2),
        "y1": round(y1, 2),
        "reason": reason,
        # The rendering the box was drawn on: a different one at production is refused.
        "render_sha256": production.part_sha256(parts[index]),
    }


def _production_view(row: dict) -> dict:
    summary = row["summary"]
    return {
        "id": row["id"],
        "volume": row["volume"],
        "prefix": row["prefix"],
        "begin_bates": summary["begin_bates"],
        "end_bates": summary["end_bates"],
        "built_ms": row["built_ms"],
        "summary": summary,
    }


def _set_secret(matter_id: str, account_id: str, sealed: str) -> None:
    store.set_account_secret(matter_id, account_id, sealed)
