"""The audit trail's hash chain. Pure, so a delivered production can be checked alone.

Each entry's link is sha256 over the previous link and the entry itself (canonical
JSON), so editing, deleting or reordering any earlier entry breaks every later link.
"""

import hashlib
import json


def link(previous: str, matter_id: str, at_ms: int, action: str, detail: dict) -> str:
    body = json.dumps(
        [previous, matter_id, at_ms, action, detail],
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def first_broken(entries: list[dict]) -> int | None:
    """The seq of the first entry whose link does not hold; None when all hold.

    ``entries``: one matter's audit rows, oldest first, each with ``seq``,
    ``matter_id``, ``at_ms``, ``action``, ``detail`` and ``chain``.
    """
    previous = ""
    for entry in entries:
        expected = link(
            previous,
            entry["matter_id"],
            entry["at_ms"],
            entry["action"],
            entry["detail"],
        )
        if entry.get("chain") != expected:
            return int(entry["seq"])
        previous = expected
    return None
