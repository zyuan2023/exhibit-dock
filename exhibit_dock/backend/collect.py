"""Collection: run the logged searches on one account and keep every native.

Each message is hashed (SHA-256) at capture, byte for byte as Gmail returned it,
then written once, sealed with the matter's data key, and made read-only. Nothing later rewrites it: the
export copies these files into the master natives folder unchanged.
"""

import os
import pathlib

from exhibit_dock.backend import config
from exhibit_dock.backend import gmail_client
from exhibit_dock.backend import mime_parse
from exhibit_dock.backend import sealing
from exhibit_dock.backend import store

MAX_PER_QUERY = 5000


def native_root(matter_id: str) -> pathlib.Path:
    return config.private_dir(config.natives_dir() / matter_id)


def read_native(matter_id: str, relative: str) -> bytes:
    root = native_root(matter_id).resolve()
    path = (root / relative).resolve()
    if root not in path.parents:
        raise ValueError("native path escapes the matter folder")
    return sealing.open_bytes(matter_id, path.read_bytes())


def _write_once(path: pathlib.Path, data: bytes) -> None:
    config.private_dir(path.parent)
    if path.exists():
        return
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)
    os.chmod(path, 0o400)


def _keep(
    matter_id: str,
    account: dict,
    mailbox: gmail_client.Mailbox,
    gmail_id: str,
    run_id: str,
) -> None:
    """Fetch one message, read it, then keep its native and its row.

    It is read before anything is written, so a message that cannot be read leaves
    nothing behind and is tried again by the next run.
    """
    raw = mailbox.fetch(gmail_id)
    parsed = mime_parse.parse(raw.raw)
    key = mime_parse.doc_key(parsed)
    relative = f"{account['id']}/{raw.gmail_id}.eml"
    _write_once(
        native_root(matter_id) / relative,
        sealing.seal_bytes(matter_id, raw.raw),
    )
    store.add_message(
        {
            "id": store.new_id(),
            "matter_id": matter_id,
            "account_id": account["id"],
            "gmail_id": raw.gmail_id,
            "thread_id": raw.thread_id,
            "doc_key": key,
            "internal_ms": raw.internal_ms,
            "native_path": relative,
            "sha256": mime_parse.sha256_hex(raw.raw),
            "size": len(raw.raw),
            "labels": raw.label_ids,
            "collected_ms": store.now_ms(),
            "run_id": run_id,
        }
    )


def _record_failure(
    run_id: str, matter_id: str, account: dict, gmail_id: str, error: str
) -> None:
    store.add_failure(run_id, matter_id, account["id"], gmail_id, error[:300])
    store.audit(
        matter_id,
        "message_not_collected",
        {"account": account["address"], "gmail_id": gmail_id, "reason": error[:300]},
    )


def run(
    matter_id: str, account: dict, mailbox: gmail_client.Mailbox, queries: list[str]
) -> dict:
    known = store.known_gmail_ids(account["id"])
    per_query: list[dict] = []
    total_added = 0
    total_failed = 0
    for query in queries:
        run_id = store.start_run(matter_id, account["id"], query)
        try:
            listed = mailbox.search(query, MAX_PER_QUERY)
            added = 0
            failed = 0
            for gmail_id in listed.ids:
                if gmail_id in known:
                    continue
                try:
                    _keep(matter_id, account, mailbox, gmail_id, run_id)
                except gmail_client.MessageUnavailable as error:
                    failed += 1
                    _record_failure(run_id, matter_id, account, gmail_id, str(error))
                    continue
                except gmail_client.GmailError:
                    raise
                except Exception as error:  # noqa: BLE001 (one hostile message must not stop the run)
                    failed += 1
                    _record_failure(
                        run_id,
                        matter_id,
                        account,
                        gmail_id,
                        f"The message could not be read ({type(error).__name__}).",
                    )
                    continue
                known.add(gmail_id)
                added += 1
            store.finish_run(
                run_id, len(listed.ids), added, listed.history_id, failed=failed
            )
            per_query.append(
                {
                    "query": query,
                    "found": len(listed.ids),
                    "added": added,
                    "failed": failed,
                }
            )
            total_failed += failed
            total_added += added
        except gmail_client.GmailError as error:
            store.finish_run(run_id, 0, 0, "", str(error))
            store.audit(
                matter_id,
                "collection_failed",
                {"account": account["address"], "query": query},
            )
            raise
    store.audit(
        matter_id,
        "collected",
        {
            "account": account["address"],
            "custodian": account["custodian"],
            "result": {
                "queries": per_query,
                "added": total_added,
                "failed": total_failed,
            },
        },
    )
    return {"queries": per_query, "added": total_added, "failed": total_failed}
