"""SQLite store: claims (one JSON document each), the append-only claim_events table, AI results and the
mock system tables.

Claim status is never written here directly: save_claim() refuses a status or stage change. Only the
workflow engine (src/core/workflow.py) moves a claim, through the internal _set_status() helper.
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from typing import Any, Iterator

from src.core import timeutil
from src.core.config import db_path


class StoreError(RuntimeError):
    pass


# Mock system tables: name -> indexed lookup columns. Every row also has id (TEXT PK) and data (JSON).
MOCK_TABLES: dict[str, list[str]] = {
    "policies": ["vehicle_no", "mobile"],
    "vehicles": [],
    "garages": ["city"],
    "surveyors": [],
    "iib_history": ["vehicle_no"],
    "payments_bank": ["claim_id"],
    "users": ["role"],
    "cms_claims": ["claim_id"],
    "parts_catalogue": [],
    "channel_messages": ["claim_id"],
}

CORE_SCHEMA = """
CREATE TABLE IF NOT EXISTS claims (
    id          TEXT PRIMARY KEY,
    claim_no    TEXT UNIQUE,
    status      TEXT NOT NULL,
    stage       TEXT NOT NULL,
    doc         TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_claims_status ON claims(status);

CREATE TABLE IF NOT EXISTS claim_events (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    claim_id     TEXT NOT NULL,
    at           TEXT NOT NULL,
    kind         TEXT NOT NULL,
    from_status  TEXT,
    to_status    TEXT,
    actor_role   TEXT NOT NULL,
    actor_name   TEXT NOT NULL,
    detail       TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS ix_events_claim ON claim_events(claim_id, id);

-- Append-only: block updates and deletes on the audit trail.
CREATE TRIGGER IF NOT EXISTS claim_events_no_update BEFORE UPDATE ON claim_events
BEGIN SELECT RAISE(ABORT, 'claim_events is append-only'); END;
CREATE TRIGGER IF NOT EXISTS claim_events_no_delete BEFORE DELETE ON claim_events
BEGIN SELECT RAISE(ABORT, 'claim_events is append-only'); END;

CREATE TABLE IF NOT EXISTS ai_results (
    id           TEXT PRIMARY KEY,
    claim_id     TEXT,
    task         TEXT NOT NULL,
    kind         TEXT NOT NULL,
    stage        TEXT,
    model        TEXT NOT NULL,
    input_refs   TEXT NOT NULL,
    output       TEXT NOT NULL,
    confidence   REAL,
    reasons      TEXT NOT NULL,
    decision     TEXT,
    decided_by   TEXT,
    decision_note TEXT,
    decided_at   TEXT,
    created_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_ai_claim ON ai_results(claim_id);

CREATE TABLE IF NOT EXISTS mock_settings (
    key    TEXT PRIMARY KEY,
    value  TEXT NOT NULL
);
"""


def _mock_table_sql(name: str, lookups: list[str]) -> str:
    cols = "".join(f",\n    {c} TEXT" for c in lookups)
    idx = "".join(f"\nCREATE INDEX IF NOT EXISTS ix_{name}_{c} ON {name}({c});" for c in lookups)
    return f"CREATE TABLE IF NOT EXISTS {name} (\n    id TEXT PRIMARY KEY{cols},\n    data TEXT NOT NULL\n);{idx}\n"


ALL_TABLES = ["claims", "claim_events", "ai_results", "mock_settings", *MOCK_TABLES]


# --- connection -----------------------------------------------------------------------------------

@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    """One connection per unit of work; commits on success, rolls back on error."""
    path = db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    with connect() as conn:
        conn.executescript(CORE_SCHEMA)
        for name, lookups in MOCK_TABLES.items():
            conn.executescript(_mock_table_sql(name, lookups))


def drop_all() -> None:
    with connect() as conn:
        for name in ALL_TABLES:
            conn.execute(f"DROP TABLE IF EXISTS {name}")


def reset_db() -> None:
    drop_all()
    init_db()


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


# --- claims ---------------------------------------------------------------------------------------

def _claim_from_row(row: sqlite3.Row) -> dict:
    claim = json.loads(row["doc"])
    claim.update(
        id=row["id"], claim_no=row["claim_no"], status=row["status"], stage=row["stage"],
        created_at=row["created_at"], updated_at=row["updated_at"],
    )
    return claim


_TOP_LEVEL = ("id", "claim_no", "status", "stage", "created_at", "updated_at")


def _doc_part(claim: dict) -> dict:
    return {k: v for k, v in claim.items() if k not in _TOP_LEVEL}


def get_claim(claim_id: str) -> dict | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM claims WHERE id = ?", (claim_id,)).fetchone()
    return _claim_from_row(row) if row else None


def get_claim_by_no(claim_no: str) -> dict | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM claims WHERE claim_no = ?", (claim_no,)).fetchone()
    return _claim_from_row(row) if row else None


def list_claims(statuses: list[str] | None = None, include_removed: bool = False) -> list[dict]:
    """Claims newest first. Claims removed from the lists (demo housekeeping: doc `removed`) are left out unless
    include_removed; they and their audit trail stay in the database."""
    sql, args = "SELECT * FROM claims", []
    if statuses is not None:
        if not statuses:
            return []
        sql += f" WHERE status IN ({','.join('?' * len(statuses))})"
        args = list(statuses)
    sql += " ORDER BY created_at DESC"
    with connect() as conn:
        claims = [_claim_from_row(r) for r in conn.execute(sql, args).fetchall()]
    return claims if include_removed else [c for c in claims if not c.get("removed")]


def save_claim(claim: dict) -> dict:
    """Save a claim's document and claim_no. Status and stage must not change here."""
    with connect() as conn:
        row = conn.execute("SELECT status, stage FROM claims WHERE id = ?", (claim["id"],)).fetchone()
        if row is None:
            raise StoreError(f"Claim {claim['id']} does not exist")
        if claim.get("status", row["status"]) != row["status"] or claim.get("stage", row["stage"]) != row["stage"]:
            raise StoreError("A claim's status can only change through the workflow engine")
        conn.execute(
            "UPDATE claims SET doc = ?, claim_no = ?, updated_at = ? WHERE id = ?",
            (_dumps(_doc_part(claim)), claim.get("claim_no"), timeutil.now_iso(), claim["id"]),
        )
    return get_claim(claim["id"])


def _insert_claim(conn: sqlite3.Connection, claim_id: str, status: str, stage: str, doc: dict) -> None:
    """Workflow engine only: create a claim at its initial status."""
    at = timeutil.now_iso()
    conn.execute(
        "INSERT INTO claims (id, claim_no, status, stage, doc, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (claim_id, doc.get("claim_no"), status, stage, _dumps(_doc_part(doc)), at, at),
    )


def _set_status(conn: sqlite3.Connection, claim_id: str, status: str, stage: str, doc: dict) -> None:
    """Workflow engine only: move a claim to a new status."""
    conn.execute(
        "UPDATE claims SET status = ?, stage = ?, doc = ?, updated_at = ? WHERE id = ?",
        (status, stage, _dumps(_doc_part(doc)), timeutil.now_iso(), claim_id),
    )


# --- claim events ---------------------------------------------------------------------------------

def add_event(
    claim_id: str, kind: str, actor_role: str, actor_name: str, *,
    from_status: str | None = None, to_status: str | None = None, detail: dict | None = None,
    conn: sqlite3.Connection | None = None,
) -> None:
    args = (claim_id, timeutil.now_iso(), kind, from_status, to_status, actor_role, actor_name, _dumps(detail or {}))
    sql = ("INSERT INTO claim_events (claim_id, at, kind, from_status, to_status, actor_role, actor_name, detail) "
           "VALUES (?, ?, ?, ?, ?, ?, ?, ?)")
    if conn is not None:
        conn.execute(sql, args)
    else:
        with connect() as c:
            c.execute(sql, args)


def list_events(claim_id: str) -> list[dict]:
    with connect() as conn:
        rows = conn.execute("SELECT * FROM claim_events WHERE claim_id = ? ORDER BY id", (claim_id,)).fetchall()
    return [{**dict(r), "detail": json.loads(r["detail"])} for r in rows]


# --- AI results -----------------------------------------------------------------------------------

def insert_ai_result(result: dict) -> dict:
    with connect() as conn:
        conn.execute(
            "INSERT INTO ai_results (id, claim_id, task, kind, stage, model, input_refs, output, confidence, "
            "reasons, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (result["id"], result.get("claim_id"), result["task"], result["kind"], result.get("stage"),
             result["model"], _dumps(result["input_refs"]), _dumps(result["output"]), result.get("confidence"),
             _dumps(result.get("reasons", [])), result.get("created_at") or timeutil.now_iso()),
        )
    return get_ai_result(result["id"])


def _ai_from_row(row: sqlite3.Row) -> dict:
    out = dict(row)
    for key in ("input_refs", "output", "reasons"):
        out[key] = json.loads(out[key])
    return out


def get_ai_result(result_id: str) -> dict | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM ai_results WHERE id = ?", (result_id,)).fetchone()
    return _ai_from_row(row) if row else None


def list_ai_results(claim_id: str) -> list[dict]:
    with connect() as conn:
        rows = conn.execute("SELECT * FROM ai_results WHERE claim_id = ? ORDER BY created_at", (claim_id,)).fetchall()
    return [_ai_from_row(r) for r in rows]


def attach_ai_result(result_id: str, claim_id: str) -> None:
    """Link an AI result made before the claim existed (FNOL chat) to the claim."""
    with connect() as conn:
        conn.execute("UPDATE ai_results SET claim_id = ? WHERE id = ? AND claim_id IS NULL", (claim_id, result_id))


def decide_ai_result(result_id: str, decision: str, decided_by: str, note: str | None = None) -> dict:
    if decision not in ("accepted", "overridden"):
        raise StoreError("decision must be 'accepted' or 'overridden'")
    with connect() as conn:
        cur = conn.execute(
            "UPDATE ai_results SET decision = ?, decided_by = ?, decision_note = ?, decided_at = ? "
            "WHERE id = ? AND decision IS NULL",
            (decision, decided_by, note, timeutil.now_iso(), result_id),
        )
        if cur.rowcount == 0:
            raise StoreError(f"AI result {result_id} not found or already decided")
    return get_ai_result(result_id)


# --- mock system tables ---------------------------------------------------------------------------

def _check_table(table: str) -> list[str]:
    if table not in MOCK_TABLES:
        raise StoreError(f"Unknown mock table: {table}")
    return MOCK_TABLES[table]


def insert_rows(table: str, rows: list[dict], conn: sqlite3.Connection | None = None) -> None:
    lookups = _check_table(table)
    cols = ["id", *lookups, "data"]
    sql = f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})"
    values = [(str(r["id"]), *[r.get(c) for c in lookups], _dumps(r)) for r in rows]
    if conn is not None:
        conn.executemany(sql, values)
    else:
        with connect() as c:
            c.executemany(sql, values)


def list_rows(table: str) -> list[dict]:
    _check_table(table)
    with connect() as conn:
        return [json.loads(r["data"]) for r in conn.execute(f"SELECT data FROM {table} ORDER BY rowid").fetchall()]


def get_row(table: str, row_id: str) -> dict | None:
    _check_table(table)
    with connect() as conn:
        row = conn.execute(f"SELECT data FROM {table} WHERE id = ?", (row_id,)).fetchone()
    return json.loads(row["data"]) if row else None


def find_rows(table: str, **where: Any) -> list[dict]:
    lookups = _check_table(table)
    for col in where:
        if col not in lookups and col != "id":
            raise StoreError(f"{table}.{col} is not a lookup column")
    clause = " AND ".join(f"{c} = ?" for c in where) or "1=1"
    with connect() as conn:
        rows = conn.execute(f"SELECT data FROM {table} WHERE {clause} ORDER BY rowid", list(where.values())).fetchall()
    return [json.loads(r["data"]) for r in rows]


def update_row(table: str, row: dict) -> dict:
    lookups = _check_table(table)
    sets = ", ".join([*(f"{c} = ?" for c in lookups), "data = ?"])
    with connect() as conn:
        cur = conn.execute(f"UPDATE {table} SET {sets} WHERE id = ?",
                           (*[row.get(c) for c in lookups], _dumps(row), str(row["id"])))
        if cur.rowcount == 0:
            raise StoreError(f"{table} row {row['id']} not found")
    return row


def get_setting(key: str, default: str | None = None) -> str | None:
    with connect() as conn:
        row = conn.execute("SELECT value FROM mock_settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(key: str, value: str, conn: sqlite3.Connection | None = None) -> None:
    sql = "INSERT INTO mock_settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value"
    if conn is not None:
        conn.execute(sql, (key, value))
    else:
        with connect() as c:
            c.execute(sql, (key, value))


def next_sequence(key: str) -> int:
    """Atomically increment and return a counter held in mock_settings."""
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT value FROM mock_settings WHERE key = ?", (key,)).fetchone()
        value = int(row["value"]) + 1 if row else 1
        set_setting(key, str(value), conn=conn)
    return value
