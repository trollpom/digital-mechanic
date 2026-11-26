import json
import secrets
import sqlite3
import time
from contextlib import closing, contextmanager
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from app.domain import Diagnosis, TicketRequest


class StoreConflict(Exception):
    pass


@dataclass(frozen=True)
class BrowserContext:
    browser_id: str
    vehicle_id: str
    session_id: str
    revision: int
    diagnosis: Diagnosis | None
    history: list[dict[str, str]]


@dataclass(frozen=True)
class Draft:
    id: str
    version: int
    context_revision: int
    payload: TicketRequest
    priority_reason: str
    state: str
    ticket_id: str | None


class Store:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as connection:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.executescript("""
                CREATE TABLE IF NOT EXISTS browser_contexts (
                    browser_id TEXT PRIMARY KEY,
                    vehicle_id TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    revision INTEGER NOT NULL,
                    diagnosis TEXT,
                    history TEXT NOT NULL DEFAULT '[]'
                );
                CREATE TABLE IF NOT EXISTS drafts (
                    id TEXT PRIMARY KEY,
                    browser_id TEXT NOT NULL REFERENCES browser_contexts (browser_id),
                    vehicle_id TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    context_revision INTEGER NOT NULL,
                    version INTEGER NOT NULL,
                    payload TEXT NOT NULL,
                    priority_reason TEXT NOT NULL,
                    state TEXT NOT NULL CHECK (state IN ('ready', 'sending', 'created', 'unknown')),
                    sending_since REAL,
                    ticket_id TEXT,
                    created_at TEXT,
                    UNIQUE (browser_id, vehicle_id, session_id)
                );
                CREATE INDEX IF NOT EXISTS drafts_vehicle_history
                    ON drafts (browser_id, vehicle_id, state, created_at);
            """)

    @contextmanager
    def connection(self):
        with closing(sqlite3.connect(self.path, timeout=5.0)) as connection, connection:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
            yield connection

    @staticmethod
    def _read_context(connection, browser_id: str) -> BrowserContext | None:
        row = connection.execute(
            "SELECT * FROM browser_contexts WHERE browser_id = ?", (browser_id,)
        ).fetchone()
        if row is None:
            return None
        diagnosis = Diagnosis.model_validate_json(row["diagnosis"]) if row["diagnosis"] else None
        return BrowserContext(
            row["browser_id"], row["vehicle_id"], row["session_id"], row["revision"],
            diagnosis, json.loads(row["history"]),
        )

    def get_context(self, browser_id: str | None) -> BrowserContext | None:
        if not browser_id:
            return None
        with self.connection() as connection:
            return self._read_context(connection, browser_id)

    def select_context(self, browser_id: str | None, vehicle_id: str, session_id: str) -> BrowserContext:
        with self.connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            active = self._read_context(connection, browser_id) if browser_id else None
            if active is None:
                new_id = secrets.token_urlsafe(32)
                connection.execute(
                    "INSERT INTO browser_contexts (browser_id, vehicle_id, session_id, revision) VALUES (?, ?, ?, 1)",
                    (new_id, vehicle_id, session_id),
                )
                return BrowserContext(new_id, vehicle_id, session_id, 1, None, [])
            if (active.vehicle_id, active.session_id) == (vehicle_id, session_id):
                return active
            revision = active.revision + 1
            connection.execute(
                """UPDATE browser_contexts SET vehicle_id = ?, session_id = ?, revision = ?,
                   diagnosis = NULL, history = '[]' WHERE browser_id = ?""",
                (vehicle_id, session_id, revision, active.browser_id),
            )
            return BrowserContext(active.browser_id, vehicle_id, session_id, revision, None, [])

    def _require_current(self, connection, context: BrowserContext) -> BrowserContext:
        active = self._read_context(connection, context.browser_id)
        if active is None or active.revision != context.revision:
            raise StoreConflict("Машина или проверка изменились. Повторите действие в текущей проверке.")
        return active

    def set_diagnosis(self, context: BrowserContext, diagnosis: Diagnosis):
        with self.connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            self._require_current(connection, context)
            connection.execute(
                "UPDATE browser_contexts SET diagnosis = ? WHERE browser_id = ?",
                (diagnosis.model_dump_json(), context.browser_id),
            )

    def append_turn(self, context: BrowserContext, message: str, answer: str):
        with self.connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            active = self._require_current(connection, context)
            history = [*active.history, {"role": "user", "content": message[:1500]},
                       {"role": "assistant", "content": answer[:1500]}][-8:]
            connection.execute(
                "UPDATE browser_contexts SET history = ? WHERE browser_id = ?",
                (json.dumps(history, ensure_ascii=False), context.browser_id),
            )

    @staticmethod
    def _read_draft(row) -> Draft:
        return Draft(
            row["id"], row["version"], row["context_revision"],
            TicketRequest.model_validate_json(row["payload"]), row["priority_reason"],
            row["state"], row["ticket_id"],
        )

    def save_draft(self, context: BrowserContext, payload: TicketRequest, priority_reason: str) -> Draft:
        with self.connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            self._require_current(connection, context)
            row = connection.execute(
                "SELECT * FROM drafts WHERE browser_id = ? AND vehicle_id = ? AND session_id = ?",
                (context.browser_id, context.vehicle_id, context.session_id),
            ).fetchone()
            if row is None:
                draft_id = uuid4().hex
                connection.execute(
                    """INSERT INTO drafts (id, browser_id, vehicle_id, session_id, context_revision,
                       version, payload, priority_reason, state) VALUES (?, ?, ?, ?, ?, 1, ?, ?, 'ready')""",
                    (draft_id, context.browser_id, context.vehicle_id, context.session_id, context.revision,
                     payload.model_dump_json(), priority_reason),
                )
                return Draft(draft_id, 1, context.revision, payload, priority_reason, "ready", None)
            draft = self._read_draft(row)
            if draft.state != "ready":
                return draft
            if (draft.context_revision, draft.payload, draft.priority_reason) == (context.revision, payload, priority_reason):
                return draft
            version = draft.version + 1
            connection.execute(
                "UPDATE drafts SET context_revision = ?, version = ?, payload = ?, priority_reason = ? WHERE id = ?",
                (context.revision, version, payload.model_dump_json(), priority_reason, draft.id),
            )
            return Draft(draft.id, version, context.revision, payload, priority_reason, "ready", None)

    def _confirmable(self, connection, context: BrowserContext, draft_id: str, version: int):
        active = self._require_current(connection, context)
        row = connection.execute(
            "SELECT * FROM drafts WHERE id = ? AND browser_id = ?", (draft_id, context.browser_id)
        ).fetchone()
        if row is None:
            raise StoreConflict("Черновик недоступен в этом браузере. Подготовьте заявку снова.")
        draft = self._read_draft(row)
        if (draft.payload.vehicle_id, draft.payload.session_id, draft.version, draft.context_revision) != (
            context.vehicle_id, context.session_id, version, context.revision,
        ):
            raise StoreConflict("Черновик или его контекст изменились. Подтвердите актуальную версию.")
        if draft.state == "ready" and (
            active.diagnosis is None
            or not active.diagnosis.ticket_eligible
            or active.diagnosis.anomaly_type != draft.payload.anomaly_type
        ):
            raise StoreConflict("Результат проверки изменился. Проверьте диагностику и состав заявки.")
        return draft, row["sending_since"]

    def get_draft(self, context: BrowserContext, draft_id: str, version: int) -> Draft:
        with self.connection() as connection:
            connection.execute("BEGIN")
            return self._confirmable(connection, context, draft_id, version)[0]

    def claim_send(self, context: BrowserContext, draft_id: str, version: int, timeout: float) -> Draft:
        with self.connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            draft, sending_since = self._confirmable(connection, context, draft_id, version)
            if draft.state == "created":
                return draft
            if draft.state == "unknown" or (
                draft.state == "sending" and sending_since is not None and time.time() - sending_since > timeout + 5
            ):
                raise StoreConflict("ТОиР мог принять заявку. Номер не подтверждён, повторная отправка заблокирована.")
            if draft.state == "sending":
                raise StoreConflict("Отправка заявки уже выполняется.")
            connection.execute(
                "UPDATE drafts SET state = 'sending', sending_since = ? WHERE id = ?",
                (time.time(), draft.id),
            )
            return replace(draft, state="sending")

    def finish_send(self, draft: Draft, state: str, ticket_id: str | None = None):
        created_at = datetime.now(timezone.utc).isoformat() if ticket_id else None
        with self.connection() as connection:
            connection.execute(
                """UPDATE drafts SET state = ?, sending_since = NULL, ticket_id = ?, created_at = ?
                   WHERE id = ? AND version = ? AND state = 'sending'""",
                (state, ticket_id, created_at, draft.id, draft.version),
            )

    def tickets(self, browser_id: str | None, vehicle_id: str) -> list[dict]:
        if not browser_id:
            return []
        with self.connection() as connection:
            rows = connection.execute(
                """SELECT ticket_id, session_id, created_at FROM drafts
                   WHERE browser_id = ? AND vehicle_id = ? AND state = 'created'
                   ORDER BY created_at DESC""",
                (browser_id, vehicle_id),
            ).fetchall()
        return [dict(row) for row in rows]
