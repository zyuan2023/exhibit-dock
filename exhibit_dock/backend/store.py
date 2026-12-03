"""The ONLY SQL. One sqlite file in the data directory; tables are created here.

``audit`` is append-only: no statement in this module updates or deletes it.
Review decisions are stored per message identity (``doc_key``), so a decision
made on a thread covers every custodian's copy of every message in it.
"""

import contextlib
import json
import sqlite3
import threading
import time
import typing
import uuid

from exhibit_dock.backend import audit_chain
from exhibit_dock.backend import config

_SCHEMA = """
CREATE TABLE IF NOT EXISTS matter (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  brief TEXT NOT NULL,
  created_ms INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS session (
  token_hash TEXT PRIMARY KEY,
  email TEXT NOT NULL,
  created_ms INTEGER NOT NULL,
  expires_ms INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS account (
  id TEXT PRIMARY KEY,
  matter_id TEXT NOT NULL REFERENCES matter(id),
  custodian TEXT NOT NULL,
  address TEXT NOT NULL,
  kind TEXT NOT NULL,
  sealed_secret TEXT NOT NULL,
  connected_ms INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS collection_run (
  id TEXT PRIMARY KEY,
  matter_id TEXT NOT NULL,
  account_id TEXT NOT NULL,
  query TEXT NOT NULL,
  started_ms INTEGER NOT NULL,
  finished_ms INTEGER,
  found INTEGER NOT NULL DEFAULT 0,
  added INTEGER NOT NULL DEFAULT 0,
  history_id TEXT NOT NULL DEFAULT '',
  error TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS collection_failure (
  run_id TEXT NOT NULL,
  matter_id TEXT NOT NULL,
  account_id TEXT NOT NULL,
  gmail_id TEXT NOT NULL,
  error TEXT NOT NULL,
  at_ms INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS message (
  id TEXT PRIMARY KEY,
  matter_id TEXT NOT NULL,
  account_id TEXT NOT NULL,
  gmail_id TEXT NOT NULL,
  thread_id TEXT NOT NULL,
  doc_key TEXT NOT NULL,
  internal_ms INTEGER NOT NULL,
  native_path TEXT NOT NULL,
  sha256 TEXT NOT NULL,
  size INTEGER NOT NULL,
  labels TEXT NOT NULL,
  collected_ms INTEGER NOT NULL,
  run_id TEXT NOT NULL,
  UNIQUE (account_id, gmail_id)
);
CREATE INDEX IF NOT EXISTS message_matter ON message (matter_id, internal_ms);
CREATE TABLE IF NOT EXISTS decision (
  matter_id TEXT NOT NULL,
  doc_key TEXT NOT NULL,
  value TEXT NOT NULL,
  detail TEXT NOT NULL,
  updated_ms INTEGER NOT NULL,
  PRIMARY KEY (matter_id, doc_key)
);
CREATE TABLE IF NOT EXISTS export (
  id TEXT PRIMARY KEY,
  matter_id TEXT NOT NULL,
  built_ms INTEGER NOT NULL,
  folder TEXT NOT NULL,
  summary TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS redaction (
  matter_id TEXT NOT NULL,
  doc_id TEXT NOT NULL,
  boxes TEXT NOT NULL,
  updated_ms INTEGER NOT NULL,
  PRIMARY KEY (matter_id, doc_id)
);
CREATE TABLE IF NOT EXISTS production (
  id TEXT PRIMARY KEY,
  matter_id TEXT NOT NULL,
  volume TEXT NOT NULL,
  prefix TEXT NOT NULL,
  begin_number INTEGER NOT NULL,
  end_number INTEGER NOT NULL,
  built_ms INTEGER NOT NULL,
  summary TEXT NOT NULL,
  UNIQUE (matter_id, volume)
);
CREATE TABLE IF NOT EXISTS ai_consent (
  matter_id TEXT PRIMARY KEY,
  level INTEGER NOT NULL,
  acknowledged_ms INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS audit (
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  matter_id TEXT NOT NULL,
  at_ms INTEGER NOT NULL,
  action TEXT NOT NULL,
  detail TEXT NOT NULL
);
"""

_lock = threading.Lock()
_ready: set[str] = set()


def now_ms() -> int:
    return int(time.time() * 1000)


def new_id() -> str:
    return uuid.uuid4().hex[:16]


# Columns added after the first release: (table, column, definition).
_ADDED_COLUMNS = [
    # Who owns the matter: the signed-in address, or "local" in local mode.
    ("matter", "owner", "TEXT NOT NULL DEFAULT 'local'"),
    # The matter's data key, wrapped by the keyring (sealing.new_matter_key).
    ("matter", "sealed_key", "TEXT NOT NULL DEFAULT ''"),
    # Messages a run could not fetch or read (details in collection_failure).
    ("collection_run", "failed", "INTEGER NOT NULL DEFAULT 0"),
    # Hash chain over the matter's audit entries (``audit_chain``): tamper-evident.
    ("audit", "chain", "TEXT NOT NULL DEFAULT ''"),
    # Where the AI ran when consent was given (``ai_assist.PLACES``); a consent given
    # before places were recorded was given under the outside-provider warning.
    ("ai_consent", "place", "TEXT NOT NULL DEFAULT 'internet'"),
]


def _migrate(conn: sqlite3.Connection) -> None:
    for table, column, definition in _ADDED_COLUMNS:
        present = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
        if column not in present:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
    # Entries written before the chain existed are chained once, in order.
    unchained = conn.execute(
        "SELECT DISTINCT matter_id FROM audit WHERE chain = ''"
    ).fetchall()
    for (matter_id,) in unchained:
        previous = ""
        for row in conn.execute(
            "SELECT seq, matter_id, at_ms, action, detail, chain FROM audit "
            "WHERE matter_id = ? ORDER BY seq",
            (matter_id,),
        ).fetchall():
            link = row[5] or audit_chain.link(
                previous, row[1], row[2], row[3], json.loads(row[4])
            )
            if not row[5]:
                conn.execute("UPDATE audit SET chain = ? WHERE seq = ?", (link, row[0]))
            previous = link


@contextlib.contextmanager
def _conn() -> typing.Iterator[sqlite3.Connection]:
    path = str(config.db_path())
    with _lock:
        conn = sqlite3.connect(path)
        conn.row_factory = sqlite3.Row
        try:
            if path not in _ready:
                conn.executescript(_SCHEMA)
                _migrate(conn)
                _ready.add(path)
            yield conn
            conn.commit()
        finally:
            conn.close()


def _rows(cursor: sqlite3.Cursor) -> list[dict]:
    return [dict(row) for row in cursor.fetchall()]


# -- matters -----------------------------------------------------------------


def create_matter(name: str, brief: dict, owner: str, sealed_key: str) -> dict:
    matter_id = new_id()
    with _conn() as conn:
        conn.execute(
            "INSERT INTO matter (id, name, brief, created_ms, owner, sealed_key) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (matter_id, name, json.dumps(brief), now_ms(), owner, sealed_key),
        )
    return get_matter(matter_id, owner) or {}


def _matter(row: dict) -> dict:
    """The matter as callers see it; the wrapped key stays in ``matter_key``."""
    out = {**row, "brief": json.loads(row["brief"])}
    out.pop("sealed_key", None)
    return out


def list_matters(owner: str) -> list[dict]:
    with _conn() as conn:
        rows = _rows(
            conn.execute(
                "SELECT * FROM matter WHERE owner = ? ORDER BY created_ms DESC",
                (owner,),
            )
        )
    return [_matter(row) for row in rows]


def get_matter(matter_id: str, owner: str) -> dict | None:
    """The matter when ``owner`` owns it; None otherwise (never a hint it exists)."""
    with _conn() as conn:
        rows = _rows(
            conn.execute(
                "SELECT * FROM matter WHERE id = ? AND owner = ?", (matter_id, owner)
            )
        )
    return _matter(rows[0]) if rows else None


def matter_key(matter_id: str) -> str:
    with _conn() as conn:
        row = conn.execute(
            "SELECT sealed_key FROM matter WHERE id = ?", (matter_id,)
        ).fetchone()
    return row[0] if row else ""


def set_matter_key(matter_id: str, sealed_key: str) -> None:
    with _conn() as conn:
        conn.execute(
            "UPDATE matter SET sealed_key = ? WHERE id = ? AND sealed_key = ''",
            (sealed_key, matter_id),
        )


# -- sessions (shared mode) -------------------------------------------------------


def add_session(token_hash: str, email: str, ttl_ms: int) -> None:
    now = now_ms()
    with _conn() as conn:
        conn.execute("DELETE FROM session WHERE expires_ms < ?", (now,))
        conn.execute(
            "INSERT INTO session VALUES (?, ?, ?, ?)",
            (token_hash, email, now, now + ttl_ms),
        )


def session_email(token_hash: str) -> str | None:
    with _conn() as conn:
        row = conn.execute(
            "SELECT email FROM session WHERE token_hash = ? AND expires_ms > ?",
            (token_hash, now_ms()),
        ).fetchone()
    return row[0] if row else None


def end_session(token_hash: str) -> None:
    with _conn() as conn:
        conn.execute("DELETE FROM session WHERE token_hash = ?", (token_hash,))


def update_matter(matter_id: str, name: str, brief: dict) -> None:
    with _conn() as conn:
        conn.execute(
            "UPDATE matter SET name = ?, brief = ? WHERE id = ?",
            (name, json.dumps(brief), matter_id),
        )


# -- accounts ----------------------------------------------------------------


def add_account(
    matter_id: str, custodian: str, address: str, kind: str, sealed_secret: str
) -> dict:
    account = {
        "id": new_id(),
        "matter_id": matter_id,
        "custodian": custodian,
        "address": address,
        "kind": kind,
        "sealed_secret": sealed_secret,
        "connected_ms": now_ms(),
    }
    with _conn() as conn:
        conn.execute(
            "INSERT INTO account VALUES (:id, :matter_id, :custodian, :address, :kind, :sealed_secret, :connected_ms)",
            account,
        )
    return account


def list_accounts(matter_id: str) -> list[dict]:
    with _conn() as conn:
        return _rows(
            conn.execute(
                "SELECT * FROM account WHERE matter_id = ? ORDER BY connected_ms",
                (matter_id,),
            )
        )


def get_account(matter_id: str, account_id: str) -> dict | None:
    with _conn() as conn:
        rows = _rows(
            conn.execute(
                "SELECT * FROM account WHERE matter_id = ? AND id = ?",
                (matter_id, account_id),
            )
        )
    return rows[0] if rows else None


def set_account_secret(matter_id: str, account_id: str, sealed_secret: str) -> None:
    with _conn() as conn:
        conn.execute(
            "UPDATE account SET sealed_secret = ? WHERE matter_id = ? AND id = ?",
            (sealed_secret, matter_id, account_id),
        )


def remove_account_secret(matter_id: str, account_id: str) -> None:
    """Disconnect: the sealed token is wiped; collected messages stay."""
    with _conn() as conn:
        conn.execute(
            "UPDATE account SET sealed_secret = '', kind = kind || ':disconnected' WHERE matter_id = ? AND id = ?",
            (matter_id, account_id),
        )


# -- collection --------------------------------------------------------------


def start_run(matter_id: str, account_id: str, query: str) -> str:
    run_id = new_id()
    with _conn() as conn:
        conn.execute(
            "INSERT INTO collection_run (id, matter_id, account_id, query, started_ms) VALUES (?, ?, ?, ?, ?)",
            (run_id, matter_id, account_id, query, now_ms()),
        )
    return run_id


def finish_run(
    run_id: str,
    found: int,
    added: int,
    history_id: str,
    error: str = "",
    failed: int = 0,
) -> None:
    with _conn() as conn:
        conn.execute(
            "UPDATE collection_run SET finished_ms = ?, found = ?, added = ?, history_id = ?, error = ?, "
            "failed = ? WHERE id = ?",
            (now_ms(), found, added, history_id, error, failed, run_id),
        )


def add_failure(
    run_id: str, matter_id: str, account_id: str, gmail_id: str, error: str
) -> None:
    with _conn() as conn:
        conn.execute(
            "INSERT INTO collection_failure VALUES (?, ?, ?, ?, ?, ?)",
            (run_id, matter_id, account_id, gmail_id, error, now_ms()),
        )


def list_failures(matter_id: str) -> list[dict]:
    with _conn() as conn:
        return _rows(
            conn.execute(
                "SELECT run_id, account_id, gmail_id, error, at_ms FROM collection_failure "
                "WHERE matter_id = ? ORDER BY at_ms",
                (matter_id,),
            )
        )


def list_runs(matter_id: str) -> list[dict]:
    with _conn() as conn:
        return _rows(
            conn.execute(
                "SELECT * FROM collection_run WHERE matter_id = ? ORDER BY started_ms DESC",
                (matter_id,),
            )
        )


def known_gmail_ids(account_id: str) -> set[str]:
    with _conn() as conn:
        rows = conn.execute(
            "SELECT gmail_id FROM message WHERE account_id = ?", (account_id,)
        ).fetchall()
    return {row[0] for row in rows}


def add_message(row: dict) -> None:
    with _conn() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO message VALUES (:id, :matter_id, :account_id, :gmail_id, :thread_id, :doc_key, "
            ":internal_ms, :native_path, :sha256, :size, :labels, :collected_ms, :run_id)",
            {**row, "labels": json.dumps(row["labels"])},
        )


def list_messages(matter_id: str) -> list[dict]:
    with _conn() as conn:
        rows = _rows(
            conn.execute(
                "SELECT m.*, a.custodian, a.address FROM message m JOIN account a ON a.id = m.account_id "
                "WHERE m.matter_id = ? ORDER BY m.internal_ms, m.doc_key",
                (matter_id,),
            )
        )
    return [{**row, "labels": json.loads(row["labels"])} for row in rows]


# -- review decisions --------------------------------------------------------


def set_decisions(
    matter_id: str, doc_keys: list[str], value: str, detail: dict
) -> None:
    stamp = now_ms()
    with _conn() as conn:
        conn.executemany(
            "INSERT INTO decision VALUES (?, ?, ?, ?, ?) ON CONFLICT (matter_id, doc_key) "
            "DO UPDATE SET value = excluded.value, detail = excluded.detail, updated_ms = excluded.updated_ms",
            [(matter_id, key, value, json.dumps(detail), stamp) for key in doc_keys],
        )


def decisions(matter_id: str) -> dict[str, dict]:
    with _conn() as conn:
        rows = _rows(
            conn.execute("SELECT * FROM decision WHERE matter_id = ?", (matter_id,))
        )
    return {
        row["doc_key"]: {
            "value": row["value"],
            "updated_ms": row["updated_ms"],
            **json.loads(row["detail"]),
        }
        for row in rows
    }


# -- exports -----------------------------------------------------------------


def add_export(matter_id: str, folder: str, summary: dict) -> dict:
    row = {
        "id": new_id(),
        "matter_id": matter_id,
        "built_ms": now_ms(),
        "folder": folder,
    }
    with _conn() as conn:
        conn.execute(
            "INSERT INTO export VALUES (?, ?, ?, ?, ?)",
            (row["id"], matter_id, row["built_ms"], folder, json.dumps(summary)),
        )
    return {**row, "summary": summary}


def list_exports(matter_id: str) -> list[dict]:
    with _conn() as conn:
        rows = _rows(
            conn.execute(
                "SELECT * FROM export WHERE matter_id = ? ORDER BY built_ms DESC",
                (matter_id,),
            )
        )
    return [{**row, "summary": json.loads(row["summary"])} for row in rows]


def get_export(matter_id: str, export_id: str) -> dict | None:
    with _conn() as conn:
        rows = _rows(
            conn.execute(
                "SELECT * FROM export WHERE matter_id = ? AND id = ?",
                (matter_id, export_id),
            )
        )
    return {**rows[0], "summary": json.loads(rows[0]["summary"])} if rows else None


# -- redactions ----------------------------------------------------------------


def redactions(matter_id: str) -> dict[str, list[dict]]:
    """Redaction boxes per review document id."""
    with _conn() as conn:
        rows = _rows(
            conn.execute(
                "SELECT doc_id, boxes FROM redaction WHERE matter_id = ?", (matter_id,)
            )
        )
    return {row["doc_id"]: json.loads(row["boxes"]) for row in rows}


def set_redactions(matter_id: str, doc_id: str, boxes: list[dict]) -> None:
    with _conn() as conn:
        conn.execute(
            "INSERT INTO redaction VALUES (?, ?, ?, ?) ON CONFLICT (matter_id, doc_id) "
            "DO UPDATE SET boxes = excluded.boxes, updated_ms = excluded.updated_ms",
            (matter_id, doc_id, json.dumps(boxes), now_ms()),
        )


# -- AI assistance consent (per matter) ------------------------------------------


def ai_consent(matter_id: str) -> dict:
    """``{level, acknowledged_ms, place}``: level 0 = off, 1 = questions only, 2 = may
    read documents; ``place`` is where the AI ran when the person agreed."""
    with _conn() as conn:
        rows = _rows(
            conn.execute(
                "SELECT level, acknowledged_ms, place FROM ai_consent WHERE matter_id = ?",
                (matter_id,),
            )
        )
    return rows[0] if rows else {"level": 0, "acknowledged_ms": 0, "place": ""}


def set_ai_consent(matter_id: str, level: int, place: str) -> dict:
    stamp = now_ms()
    with _conn() as conn:
        conn.execute(
            "INSERT INTO ai_consent (matter_id, level, acknowledged_ms, place) "
            "VALUES (?, ?, ?, ?) ON CONFLICT (matter_id) DO UPDATE SET "
            "level = excluded.level, acknowledged_ms = excluded.acknowledged_ms, "
            "place = excluded.place",
            (matter_id, level, stamp, place),
        )
    return {"level": level, "acknowledged_ms": stamp, "place": place}


# -- productions ---------------------------------------------------------------


def add_production(
    matter_id: str, volume: str, prefix: str, begin: int, end: int, summary: dict
) -> dict:
    """Record a volume. The UNIQUE volume and the range check in ``production`` keep
    Bates numbers from ever being reused within a matter."""
    row = {
        "id": new_id(),
        "matter_id": matter_id,
        "volume": volume,
        "prefix": prefix,
        "begin_number": begin,
        "end_number": end,
        "built_ms": now_ms(),
    }
    with _conn() as conn:
        conn.execute(
            "INSERT INTO production VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (*row.values(), json.dumps(summary)),
        )
    return {**row, "summary": summary}


def list_productions(matter_id: str) -> list[dict]:
    with _conn() as conn:
        rows = _rows(
            conn.execute(
                "SELECT * FROM production WHERE matter_id = ? ORDER BY begin_number",
                (matter_id,),
            )
        )
    return [{**row, "summary": json.loads(row["summary"])} for row in rows]


def get_production(matter_id: str, production_id: str) -> dict | None:
    return next(
        (p for p in list_productions(matter_id) if p["id"] == production_id), None
    )


# -- audit (append-only, hash-chained) ------------------------------------------


def audit(matter_id: str, action: str, detail: dict) -> None:
    detail = json.loads(json.dumps(detail))  # what is stored is what is chained
    with _conn() as conn:
        last = conn.execute(
            "SELECT chain FROM audit WHERE matter_id = ? ORDER BY seq DESC LIMIT 1",
            (matter_id,),
        ).fetchone()
        at = now_ms()
        link = audit_chain.link(last[0] if last else "", matter_id, at, action, detail)
        conn.execute(
            "INSERT INTO audit (matter_id, at_ms, action, detail, chain) VALUES (?, ?, ?, ?, ?)",
            (matter_id, at, action, json.dumps(detail), link),
        )


def audit_trail(matter_id: str) -> list[dict]:
    """Every entry of the matter, oldest first (for productions and verification)."""
    with _conn() as conn:
        rows = _rows(
            conn.execute(
                "SELECT * FROM audit WHERE matter_id = ? ORDER BY seq", (matter_id,)
            )
        )
    return [{**row, "detail": json.loads(row["detail"])} for row in rows]


def audit_log(matter_id: str, limit: int = 200) -> list[dict]:
    with _conn() as conn:
        rows = _rows(
            conn.execute(
                "SELECT * FROM audit WHERE matter_id = ? ORDER BY seq DESC LIMIT ?",
                (matter_id, limit),
            )
        )
    return [{**row, "detail": json.loads(row["detail"])} for row in rows]
