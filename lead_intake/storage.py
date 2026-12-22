"""SQLite storage. The database is the source of truth: the queue in memory only holds lead ids.

The class is synchronous. Async code calls it through `asyncio.to_thread`, and the lock makes sure
that only one of those threads uses the connection at a time.
"""

from __future__ import annotations

import hashlib
import secrets
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from threading import Lock

from .models import Extraction, Lead, LeadIn, Status

SCHEMA = """
CREATE TABLE IF NOT EXISTS leads (
    id TEXT PRIMARY KEY,
    received_at TEXT NOT NULL,
    source TEXT NOT NULL,
    name TEXT,
    email TEXT,
    message TEXT NOT NULL,
    dedup_key TEXT NOT NULL UNIQUE,
    status TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,  -- failed attempts of any step
    last_error TEXT,
    extracted_json TEXT,
    sheet_row_ref TEXT,
    notified_at TEXT,
    processed_at TEXT
);
"""


class Storage:
    def __init__(self, path: Path | str) -> None:
        if isinstance(path, Path):
            path.parent.mkdir(parents=True, exist_ok=True)
        self._connection = sqlite3.connect(path, check_same_thread=False)
        self._connection.row_factory = sqlite3.Row
        self._lock = Lock()
        self._connection.executescript(SCHEMA)

    def close(self) -> None:
        with self._lock:
            self._connection.close()

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        with self._lock, self._connection:
            yield self._connection

    def ping(self) -> None:
        with self._transaction() as db:
            db.execute("SELECT 1 FROM leads LIMIT 1")

    def add(self, data: LeadIn, source: str, dedup_key: str) -> tuple[Lead, bool]:
        """Returns the lead and whether it is new. The UNIQUE key decides, so this is race-free."""
        lead_id = f"lead_{secrets.token_hex(8)}"  # hard to guess: the status endpoint is public
        with self._transaction() as db:
            cursor = db.execute(
                "INSERT INTO leads (id, received_at, source, name, email, message, dedup_key, "
                "status) VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (dedup_key) DO NOTHING",
                (
                    lead_id,
                    _now(),
                    source,
                    data.name or None,
                    data.email or None,
                    data.message,
                    dedup_key,
                    Status.RECEIVED,
                ),
            )
            row = db.execute("SELECT * FROM leads WHERE dedup_key = ?", (dedup_key,)).fetchone()
        return _to_lead(row), cursor.rowcount == 1

    def get(self, lead_id: str) -> Lead | None:
        with self._transaction() as db:
            row = db.execute("SELECT * FROM leads WHERE id = ?", (lead_id,)).fetchone()
        return _to_lead(row) if row else None

    def ids_with_status(self, *statuses: Status) -> list[str]:
        """Oldest first."""
        marks = ", ".join("?" * len(statuses))
        with self._transaction() as db:
            rows = db.execute(
                f"SELECT id FROM leads WHERE status IN ({marks}) ORDER BY rowid", statuses
            ).fetchall()
        return [row["id"] for row in rows]

    def start(self, lead_id: str) -> None:
        self._update(lead_id, "status = ?", Status.PROCESSING)

    def record_error(self, lead_id: str, error: str) -> None:
        self._update(lead_id, "attempts = attempts + 1, last_error = ?", error[:500])

    def save_extraction(self, lead_id: str, extraction: Extraction) -> None:
        self._update(lead_id, "extracted_json = ?", extraction.model_dump_json())

    def save_row_ref(self, lead_id: str, row_ref: str) -> None:
        self._update(lead_id, "sheet_row_ref = ?", row_ref)

    def mark_notified(self, lead_id: str) -> None:
        self._update(lead_id, "notified_at = ?", _now())

    def finish(self, lead_id: str, status: Status) -> None:
        self._update(lead_id, "status = ?, processed_at = ?", status, _now())

    def _update(self, lead_id: str, assignments: str, *values: str) -> None:
        with self._transaction() as db:
            db.execute(f"UPDATE leads SET {assignments} WHERE id = ?", (*values, lead_id))


def make_dedup_key(data: LeadIn, channel: str, idempotency_key: str | None = None) -> str:
    """The same text from the same address counts as one lead within a UTC day."""
    if idempotency_key:
        parts = ["key", channel, idempotency_key]
    else:
        message = " ".join(data.message.casefold().split())
        today = datetime.now(UTC).date().isoformat()
        parts = ["content", message, (data.email or "").lower(), today]
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()


def _to_lead(row: sqlite3.Row) -> Lead:
    extracted = row["extracted_json"]
    return Lead(
        id=row["id"],
        received_at=datetime.fromisoformat(row["received_at"]),
        source=row["source"],
        name=row["name"],
        email=row["email"],
        message=row["message"],
        status=Status(row["status"]),
        attempts=row["attempts"],
        last_error=row["last_error"],
        extraction=Extraction.model_validate_json(extracted) if extracted else None,
        sheet_row_ref=row["sheet_row_ref"],
        notified_at=row["notified_at"],
        processed_at=row["processed_at"],
    )


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")
