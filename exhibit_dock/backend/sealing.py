"""Storage of secrets and evidence: as-is in the desktop build (no encryption at rest).

The desktop build keeps everything in the app's own data folder (mode 0700, readable
only by you) and relies on the Mac's disk encryption (FileVault) for data at rest. This
file replaces the monorepo's ``sealing.py`` (envelope encryption with a per-matter key)
and keeps the same names, so callers need no change: every function hands data back
unchanged.
"""


def seal(owner: str, secret: str) -> str:
    return secret


def open_sealed(owner: str, stored: str) -> str:
    return stored


def new_matter_key(matter_id: str) -> str:
    return ""


def seal_bytes(matter_id: str, data: bytes) -> bytes:
    return data


def open_bytes(matter_id: str, data: bytes) -> bytes:
    return data


def forget_keys() -> None:
    """Nothing cached: there are no keys."""
