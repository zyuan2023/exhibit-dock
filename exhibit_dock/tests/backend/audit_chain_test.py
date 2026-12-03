from exhibit_dock.backend import audit_chain


def _chain(actions: list[str]) -> list[dict]:
    entries, previous = [], ""
    for seq, action in enumerate(actions, start=1):
        detail = {"n": seq}
        link = audit_chain.link(previous, "m1", 1000 + seq, action, detail)
        entries.append(
            {"seq": seq, "matter_id": "m1", "at_ms": 1000 + seq, "action": action,
             "detail": detail, "chain": link}
        )  # fmt: skip
        previous = link
    return entries


def test_an_intact_chain_verifies() -> None:
    assert audit_chain.first_broken(_chain(["a", "b", "c"])) is None
    assert audit_chain.first_broken([]) is None


def test_an_edit_a_deletion_or_a_reorder_is_caught() -> None:
    edited = _chain(["a", "b", "c"])
    edited[1]["detail"] = {"n": 99}
    assert audit_chain.first_broken(edited) == 2

    deleted = _chain(["a", "b", "c"])
    del deleted[1]
    assert audit_chain.first_broken(deleted) == 3

    swapped = _chain(["a", "b", "c"])
    swapped[0], swapped[1] = swapped[1], swapped[0]
    assert audit_chain.first_broken(swapped) == 2
