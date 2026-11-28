import json
import logging
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator


logger = logging.getLogger(__name__)

CleanText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Identifier = Annotated[str, StringConstraints(min_length=1, max_length=128)]
FaultCode = Annotated[str, StringConstraints(pattern=r"^F(0[1-9]|1[0-4])$")]
Score = Annotated[float, Field(strict=True, ge=0, le=1, allow_inf_nan=False)]


class Payload(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ContextRequest(Payload):
    vehicle_id: Identifier
    session_id: Identifier


class ChatRequest(ContextRequest):
    message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


class ConfirmRequest(ContextRequest):
    draft_id: Identifier
    version: int = Field(strict=True, ge=1)


class InspectionSelection(ContextRequest):
    choice_ids: list[Identifier] = Field(min_length=1, max_length=8)


class ChecklistStepUpdate(Payload):
    version: int = Field(strict=True, ge=1)
    completed: bool = Field(strict=True)


class Diagnosis(ContextRequest):
    status: Literal["normal", "anomaly", "check_failed"]
    anomaly_type: FaultCode | None
    anomaly_title: CleanText | None
    anomaly_score: Score | None
    confidence: Score | None
    signal_quality: Literal["good", "warning", "bad"]
    description: str
    model_version: CleanText

    @model_validator(mode="after")
    def check_status_fields(self):
        anomaly = (self.anomaly_type, self.anomaly_title)
        scores = (self.anomaly_score, self.confidence)
        if self.status == "anomaly" and None in (*anomaly, *scores):
            raise ValueError("Не заполнены поля отклонения ML")
        if self.status == "normal" and (any(anomaly) or None in scores):
            raise ValueError("Несогласованные поля нормального результата ML")
        if self.status == "check_failed" and any(value is not None for value in (*anomaly, *scores)):
            raise ValueError("При сбое запись не содержит результата диагностики")
        return self

    @property
    def ticket_eligible(self) -> bool:
        return self.status == "anomaly" and self.signal_quality != "bad"


class Reference(Payload):
    manual: CleanText
    pdf_page: int = Field(strict=True, ge=1)


class TicketRequest(ContextRequest):
    anomaly_type: FaultCode
    conclusion: CleanText
    urgency: Literal["low", "medium", "high"]
    operations: list[CleanText] = Field(min_length=1)
    spare_parts: list[CleanText]
    references: list[Reference] = Field(min_length=1)


class TicketResponse(Payload):
    ticket_id: CleanText
    status: Literal["created"]


class Catalog:
    def __init__(self, vehicles_path: Path, fault_types_path: Path):
        with vehicles_path.open(encoding="utf-8") as file:
            self.vehicles = json.load(file)["vehicles"]
        with fault_types_path.open(encoding="utf-8") as file:
            self.faults = {item["code"]: item["title"] for item in json.load(file)}

        self.by_id = {}
        self.pairs = set()
        for vehicle in self.vehicles:
            vehicle_id = vehicle["vehicle_id"]
            if vehicle_id in self.by_id:
                raise ValueError(f"Дублирующийся vehicle_id: {vehicle_id}")
            self.by_id[vehicle_id] = vehicle
            for session in vehicle["sessions"]:
                pair = (vehicle_id, session["session_id"])
                if pair in self.pairs or session["vehicle_id"] != vehicle_id:
                    raise ValueError("Несогласованный каталог проверок")
                self.pairs.add(pair)

    @classmethod
    def load(cls, vehicles_path: Path, fault_types_path: Path):
        try:
            return cls(vehicles_path, fault_types_path)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            logger.warning("Каталог заказчика недоступен: %s", exc)
            return None


def ticket_priority(diagnosis: Diagnosis) -> tuple[Literal["medium"], str]:
    reason = "Отклонение требует очной проверки. Работы для дефектовки найдены в руководстве."
    if diagnosis.signal_quality == "warning":
        reason += " В записи есть помехи. Перед выводом о неисправности стоит повторить запись."
    elif diagnosis.confidence is not None and diagnosis.confidence < 0.60:
        reason += " Уверенность модели снижена. Подтвердите признаки повторной проверкой."
    return "medium", reason
