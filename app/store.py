import json
import secrets
import sqlite3
import time
from contextlib import closing, contextmanager
from dataclasses import dataclass, field, replace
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
    selected_causes: list[dict] = field(default_factory=list)
    checklist: list[dict] = field(default_factory=list)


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
                CREATE TABLE IF NOT EXISTS checklist_progress (
                    draft_id TEXT NOT NULL REFERENCES drafts(id),
                    version INTEGER NOT NULL,
                    step_id TEXT NOT NULL,
                    completed INTEGER NOT NULL CHECK(completed IN (0,1)),
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (draft_id, version, step_id)
                );
                CREATE TABLE IF NOT EXISTS inspection_batches (
                    browser_id TEXT NOT NULL,
                    section TEXT NOT NULL,
                    revision INTEGER NOT NULL,
                    diagnosis TEXT NOT NULL,
                    data TEXT NOT NULL,
                    PRIMARY KEY (browser_id, section)
                );
            """)
            columns = {row[1] for row in connection.execute("PRAGMA table_info(drafts)")}
            if "selected_causes" not in columns:
                connection.execute("ALTER TABLE drafts ADD COLUMN selected_causes TEXT NOT NULL DEFAULT '[]'")

            if "checklist" not in columns:
                connection.execute("ALTER TABLE drafts ADD COLUMN checklist TEXT NOT NULL DEFAULT '[]'")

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
            row["state"], row["ticket_id"], json.loads(row["selected_causes"]), json.loads(row["checklist"]),
        )

    def save_draft(self, context: BrowserContext, payload: TicketRequest, priority_reason: str,
                   selected_causes: list[dict] | None = None, checklist: list[dict] | None = None) -> Draft:
        with self.connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            active = self._require_current(connection, context)
            if selected_causes is not None and active.diagnosis != context.diagnosis:
                raise StoreConflict("Результат проверки изменился. Расшифруйте его заново.")
            selected, plan = selected_causes or [], checklist or []
            if plan and (len({step["id"] for step in plan}) != len(plan) or any("completed" in step for step in plan)):
                raise StoreConflict("Чек-лист содержит некорректные пункты.")
            if selected:
                available = self._inspection_available(connection, context, active)
                if any(available.get(item.get("id")) != item for item in selected):
                    raise StoreConflict("Список причин изменился. Выберите причины заново.")
            row = connection.execute(
                "SELECT * FROM drafts WHERE browser_id = ? AND vehicle_id = ? AND session_id = ?",
                (context.browser_id, context.vehicle_id, context.session_id),
            ).fetchone()
            selected_json = json.dumps(selected, ensure_ascii=False)
            plan_json = json.dumps(plan, ensure_ascii=False)
            if row is None:
                draft_id = uuid4().hex
                connection.execute(
                    """INSERT INTO drafts (id, browser_id, vehicle_id, session_id, context_revision,
                       version, payload, priority_reason, state, selected_causes, checklist)
                       VALUES (?, ?, ?, ?, ?, 1, ?, ?, 'ready', ?, ?)""",
                    (draft_id, context.browser_id, context.vehicle_id, context.session_id, context.revision,
                     payload.model_dump_json(), priority_reason, selected_json, plan_json),
                )
                return Draft(draft_id, 1, context.revision, payload, priority_reason, "ready", None, selected, plan)
            draft = self._read_draft(row)
            if draft.state != "ready":
                return draft
            if (draft.context_revision, draft.payload, draft.priority_reason, draft.selected_causes, draft.checklist) == (context.revision, payload, priority_reason, selected, plan):
                return draft
            version = draft.version + 1
            connection.execute(
                "UPDATE drafts SET context_revision = ?, version = ?, payload = ?, priority_reason = ?, selected_causes = ?, checklist = ? WHERE id = ?",
                (context.revision, version, payload.model_dump_json(), priority_reason, selected_json, plan_json, draft.id),
            )
            return Draft(draft.id, version, context.revision, payload, priority_reason, "ready", None, selected, plan)

    @staticmethod
    def _checklist_row(connection, browser_id, draft_id, version=None):
        row = connection.execute("SELECT * FROM drafts WHERE browser_id = ? AND id = ?", (browser_id, draft_id)).fetchone()
        if row is None or not json.loads(row["checklist"]):
            raise StoreConflict("Чек-лист не найден в этом браузере.")
        if version is not None and row["version"] != version:
            raise StoreConflict("Чек-лист изменился. Откройте актуальную версию.")
        return row

    @staticmethod
    def _checklist_json(connection, row):
        completed = {item["step_id"]: bool(item["completed"]) for item in connection.execute(
            "SELECT step_id, completed FROM checklist_progress WHERE draft_id = ? AND version = ?", (row["id"], row["version"]))}
        return {"id": row["id"], "version": row["version"], "vehicle_id": row["vehicle_id"],
                "session_id": row["session_id"], "ticket_id": row["ticket_id"], "state": row["state"],
                "selected_causes": json.loads(row["selected_causes"]),
                "steps": [{**step, "completed": completed.get(step["id"], False)} for step in json.loads(row["checklist"])]}

    def list_checklists(self, browser_id):
        with self.connection() as connection:
            rows = connection.execute("SELECT * FROM drafts WHERE browser_id = ? AND checklist != '[]' ORDER BY rowid DESC", (browser_id,)).fetchall()
            return [self._checklist_json(connection, row) for row in rows]

    def get_checklist(self, browser_id, draft_id, version=None):
        with self.connection() as connection:
            connection.execute("BEGIN")
            return self._checklist_json(connection, self._checklist_row(connection, browser_id, draft_id, version))

    def set_checklist_step(self, browser_id, draft_id, version, step_id, completed):
        if type(completed) is not bool or type(version) is not int or version < 1:
            raise StoreConflict("Неверная отметка выполнения.")
        with self.connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = self._checklist_row(connection, browser_id, draft_id, version)
            if row["state"] != "created":
                raise StoreConflict("Отмечать выполнение можно после создания заявки.")
            if step_id not in {step["id"] for step in json.loads(row["checklist"])}:
                raise StoreConflict("Пункт не найден в этой версии чек-листа.")
            connection.execute("""INSERT INTO checklist_progress(draft_id,version,step_id,completed,updated_at)
                VALUES(?,?,?,?,?) ON CONFLICT(draft_id,version,step_id) DO UPDATE SET
                completed=excluded.completed,updated_at=excluded.updated_at""",
                (draft_id, version, step_id, int(completed), datetime.now(timezone.utc).isoformat()))
            return self._checklist_json(connection, row)

    def save_inspection_batch(self, context: BrowserContext, section: str, options: list[dict], references: list[dict], *, reset: bool = False) -> dict:
        with self.connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            active = self._require_current(connection, context)
            if active.diagnosis is None or active.diagnosis != context.diagnosis:
                raise StoreConflict("Результат проверки изменился. Расшифруйте его заново.")
            if reset:
                connection.execute("DELETE FROM inspection_batches WHERE browser_id = ?", (context.browser_id,))
            batch = {"options": [{**item, "id": uuid4().hex} for item in options], "references": references}
            connection.execute(
                "INSERT OR REPLACE INTO inspection_batches (browser_id, section, revision, diagnosis, data) VALUES (?, ?, ?, ?, ?)",
                (context.browser_id, section, context.revision, active.diagnosis.model_dump_json(), json.dumps(batch, ensure_ascii=False)),
            )
            return batch

    def inspection_batches(self, context: BrowserContext) -> dict[str, dict]:
        with self.connection() as connection:
            active = self._require_current(connection, context)
            if active.diagnosis is None or active.diagnosis != context.diagnosis:
                raise StoreConflict("Результат проверки изменился. Расшифруйте его заново.")
            rows = connection.execute("SELECT * FROM inspection_batches WHERE browser_id = ?", (context.browser_id,)).fetchall()
            return {row["section"]: json.loads(row["data"]) for row in rows
                    if row["revision"] == context.revision and row["diagnosis"] == active.diagnosis.model_dump_json()}

    def selected_inspection_options(self, context: BrowserContext, choice_ids: list[str]) -> tuple[list[dict], list[dict]]:
        if len(set(choice_ids)) != len(choice_ids):
            raise StoreConflict("Одна причина отмечена дважды. Повторите выбор.")
        batches = self.inspection_batches(context)
        available = {item["id"]: item for batch in batches.values() for item in batch["options"]}
        if not choice_ids or any(item not in available for item in choice_ids):
            raise StoreConflict("Список причин изменился. Расшифруйте результат и выберите причины заново.")
        return [available[item] for item in choice_ids], batches.get("manual", {}).get("references", [])

    @staticmethod
    def _inspection_available(connection, context: BrowserContext, active: BrowserContext) -> dict:
        rows = connection.execute("SELECT * FROM inspection_batches WHERE browser_id = ?", (context.browser_id,)).fetchall()
        diagnosis = active.diagnosis.model_dump_json() if active.diagnosis else None
        return {item["id"]: item for row in rows if row["revision"] == context.revision and row["diagnosis"] == diagnosis
                for item in json.loads(row["data"])["options"]}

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
        if draft.state == "ready" and draft.selected_causes:
            available = self._inspection_available(connection, context, active)
            if any(available.get(item.get("id")) != item for item in draft.selected_causes):
                raise StoreConflict("Список причин изменился. Подготовьте и подтвердите заявку заново.")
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
