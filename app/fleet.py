"""One bounded diagnostic request per vehicle; an auditable fleet report, not roadworthiness certification."""
import asyncio
import json
import sqlite3
from datetime import datetime, timezone
from html import escape
from uuid import uuid4

import httpx
from pydantic import ValidationError

from app.domain import Diagnosis
from app.store import StoreConflict

DECISIONS = {
    "pending": "Решение механика ещё не принято",
    "ready": "Автомобиль готов к дальнейшей эксплуатации — решение механика",
    "next_service": "Перепроверить на следующем ТО — решение механика",
    "prohibited": "Эксплуатация запрещена — решение механика",
}
STATUSES = {"normal": "По записи замечаний нет", "attention": "Нужна очная проверка", "urgent": "Срочная проверка",
            "repeat": "Повторить запись", "unavailable": "Проверка недоступна"}


class FleetReports:
    def __init__(self, settings, catalog, knowledge, mock_client):
        self.settings, self.catalog, self.knowledge, self.client = settings, catalog, knowledge, mock_client
        self.path = settings.database_path
        with self._connection() as db:
            db.execute("CREATE TABLE IF NOT EXISTS fleet_reports(id TEXT PRIMARY KEY, browser_id TEXT NOT NULL, created_at TEXT NOT NULL, data TEXT NOT NULL)")

    def _connection(self):
        connection = sqlite3.connect(self.path, timeout=5)
        connection.row_factory = sqlite3.Row
        return closing_connection(connection)

    @staticmethod
    def _summary(vehicles):
        result = {"total": len(vehicles), **{key: 0 for key in STATUSES}, **{key: 0 for key in DECISIONS}}
        for item in vehicles:
            result[item["status"]] += 1
            result[item["decision"]] += 1
        return result

    async def run(self, browser_id):
        if self.catalog is None:
            raise StoreConflict("Каталог автомобилей недоступен.")
        semaphore = asyncio.Semaphore(5)

        async def check(vehicle):
            item = {key: vehicle[key] for key in ("vehicle_id", "garage_no", "make", "model", "engine_model")}
            item.update(session_id=None, checked_at=None, diagnosis=None, status="unavailable",
                        recommendation="Не удалось получить результат. Повторите проверку автомобиля.",
                        reason="Нет доступной записи.", references=[], decision="pending", decision_text=DECISIONS["pending"], decision_at=None)
            def record_time(session):
                value = datetime.fromisoformat(session["checked_at"].replace("Z", "+00:00"))
                return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value
            try:
                sessions = vehicle["sessions"]
                latest = max(sessions, key=record_time) if sessions else None
                if latest:
                    item.update(session_id=latest["session_id"], checked_at=latest["checked_at"])
            except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
                item["reason"] = "Время записи некорректно. Не удалось определить последнюю проверку."
                return item
            if not latest:
                return item
            try:
                async with semaphore, asyncio.timeout(min(5.0, max(0.1, self.settings.mock_timeout))):
                    response = await self.client.post(self.settings.mock_ml_url.rstrip("/") + "/diagnose",
                        json={"vehicle_id": vehicle["vehicle_id"], "session_id": latest["session_id"]})
                    response.raise_for_status()
                    diagnosis = Diagnosis.model_validate(response.json())
                if (diagnosis.vehicle_id, diagnosis.session_id) != (vehicle["vehicle_id"], latest["session_id"]):
                    raise ValueError("wrong pair")
                if diagnosis.anomaly_type is not None and self.catalog.faults.get(diagnosis.anomaly_type) != diagnosis.anomaly_title:
                    raise ValueError("unknown fault")
            except (httpx.HTTPError, TimeoutError, ValueError, ValidationError):
                item["reason"] = "Результат недоступен или не соответствует этой записи."
                return item
            item["diagnosis"] = diagnosis.model_dump()
            item["reason"] = diagnosis.description
            if diagnosis.status == "check_failed" or diagnosis.signal_quality == "bad" or (diagnosis.status == "normal" and diagnosis.signal_quality == "warning"):
                item.update(status="repeat", recommendation="Повторите запись. По этой записи нельзя решить вопрос об эксплуатации.")
            elif diagnosis.status == "normal":
                item.update(status="normal", recommendation="По записи замечаний не обнаружено. Готовность к дальнейшей эксплуатации подтверждает механик после штатного осмотра.")
            else:
                item.update(status="attention", recommendation="Проверить отмеченное отклонение на автомобиле. Срочность и возможность переноса проверки до следующего ТО определяет механик.")
                if diagnosis.signal_quality == "warning":
                    item["recommendation"] += " В записи есть помехи: повторите запись."
            return item

        vehicles = await asyncio.gather(*(check(vehicle) for vehicle in self.catalog.vehicles))
        report = {"id": uuid4().hex, "created_at": datetime.now(timezone.utc).isoformat(), "summary": self._summary(vehicles), "vehicles": vehicles}
        with self._connection() as db:
            db.execute("INSERT INTO fleet_reports VALUES(?,?,?,?)", (report["id"], browser_id, report["created_at"], json.dumps(report, ensure_ascii=False)))
        return report

    @staticmethod
    def _read(db, browser_id, report_id):
        row = db.execute("SELECT data FROM fleet_reports WHERE id=? AND browser_id=?", (report_id, browser_id)).fetchone()
        if row is None:
            raise StoreConflict("Отчёт не найден в этом браузере.")
        return json.loads(row["data"])

    def get(self, browser_id, report_id):
        with self._connection() as db:
            return self._read(db, browser_id, report_id)

    def list(self, browser_id):
        with self._connection() as db:
            rows = db.execute("SELECT id,created_at,data FROM fleet_reports WHERE browser_id=? ORDER BY created_at DESC", (browser_id,)).fetchall()
            return [{"id": row["id"], "created_at": row["created_at"], "summary": json.loads(row["data"])["summary"]} for row in rows]

    def update_decision(self, browser_id, report_id, vehicle_id, decision):
        if not isinstance(decision, str) or decision not in DECISIONS:
            raise StoreConflict("Выберите решение механика из списка.")
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            report = self._read(db, browser_id, report_id)
            item = next((row for row in report["vehicles"] if row["vehicle_id"] == vehicle_id), None)
            if item is None:
                raise StoreConflict("Автомобиль не найден в этом отчёте.")
            item.update(decision=decision, decision_text=DECISIONS[decision], decision_at=datetime.now(timezone.utc).isoformat())
            report["summary"] = self._summary(report["vehicles"])
            db.execute("UPDATE fleet_reports SET data=? WHERE id=? AND browser_id=?", (json.dumps(report, ensure_ascii=False), report_id, browser_id))
            return report


def render_report(report):
    e = lambda value: escape(str(value or "—"))
    rows = []
    for item in report["vehicles"]:
        diagnosis = item.get("diagnosis") or {}
        rows.append(f"<tr><td><strong>{e(item['vehicle_id'])}</strong><br>{e(item['garage_no'])}<br>{e(item['make'])} {e(item['model'])}<br>{e(item['engine_model'])}</td><td>{e(item['checked_at'])}<br>{e(STATUSES[item['status']])}<br>{e(diagnosis.get('anomaly_title'))}<br>{e(item['reason'])}</td><td>{e(item['recommendation'])}</td><td>{e(item['decision_text'])}<br>{e(item['decision_at'])}</td></tr>")
    return f"""<!doctype html><html lang="ru"><meta charset="utf-8"><title>Отчёт автопарка</title><style>body{{font:18px/1.5 system-ui;margin:32px;color:#152b2c}}table{{border-collapse:collapse;width:100%}}th,td{{border:1px solid #b9c9c8;padding:12px;text-align:left;vertical-align:top}}th{{background:#eaf2f0}}@media print{{body{{font-size:11pt;margin:0}}tr{{break-inside:avoid}}thead{{display:table-header-group}}}}</style><h1>Отчёт обо всём автопарке</h1><p>Создан: {e(report['created_at'])}. Машин: {report['summary']['total']}.</p><p>Проверена последняя доступная запись каждой машины. Это анализ записи, а не новый осмотр автомобиля. Решение об эксплуатации и сроках работ принимает механик после осмотра.</p><table><thead><tr><th>Автомобиль</th><th>Запись и результат</th><th>Рекомендация</th><th>Решение механика</th></tr></thead><tbody>{''.join(rows)}</tbody></table></html>"""


class closing_connection:
    def __init__(self, connection): self.connection = connection
    def __enter__(self): return self.connection
    def __exit__(self, kind, error, traceback):
        try:
            if kind is None: self.connection.commit()
            else: self.connection.rollback()
        finally: self.connection.close()
