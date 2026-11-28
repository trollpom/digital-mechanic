"""Mechanic-selected questions for physical inspection, never a remote diagnosis."""
from app.domain import Reference, TicketRequest, ticket_priority
from app.knowledge import MANUAL_BY_NAME
from app.store import StoreConflict


def official_options(engine, diagnosis, research, knowledge, answer_sources):
    options, references = [], []
    reason = ""
    if research.ready:
        report = research.analyze(engine, diagnosis, limit=5)
        reason = report.get("reason", "")
        if report["state"] == "hypotheses":
            for hypothesis in report["hypotheses"]:
                evidence = []
                for source in hypothesis["evidence"]:
                    manual = MANUAL_BY_NAME.get(source["title"])
                    if source["kind"] != "manual" or source["relation"] != "supports" or not manual:
                        continue
                    page = source["page"]
                    if not knowledge.validate_reference(engine, manual.name, page):
                        continue
                    ref = {"manual": manual.name, "pdf_page": page, "url": knowledge.reference_url(manual.name, page)}
                    evidence.append(ref)
                    if ref not in references:
                        references.append(ref)
                if evidence:
                    options.append({"label": hypothesis["cause"].rstrip("."), "origin": "manual", "check": hypothesis["check"], "references": evidence, "evidence": []})
    for source in answer_sources:
        if knowledge.validate_reference(engine, source["manual"], source["pdf_page"]):
            ref = {"manual": source["manual"], "pdf_page": source["pdf_page"], "url": knowledge.reference_url(source["manual"], source["pdf_page"])}
            if ref not in references:
                references.append(ref)
    return options, references, reason


def web_options(result):
    return [{"label": item["cause"], "origin": "web", "check": "Проверить на месте, подходит ли эта версия к двигателю, и подтвердить или исключить её при дефектовке.",
             "references": [], "evidence": item["evidence"]} for item in result.get("hypotheses", [])]


def selected_ticket(context, engine, selected, context_references, knowledge, checklist):
    diagnosis = context.diagnosis
    if diagnosis is None or not diagnosis.ticket_eligible:
        raise StoreConflict("По этой записи нельзя подготовить дефектовку. Получите пригодный результат проверки.")
    if not checklist or {step["cause_id"] for step in checklist} != {item["id"] for item in selected}:
        raise StoreConflict("Не для всех выбранных причин найдены конкретные работы в руководстве. Уточните выбор причин.")
    references = []
    operations = []
    for step in checklist:
        for source in step["references"]:
            if not knowledge.validate_reference(engine, source["manual"], source["pdf_page"]):
                raise StoreConflict("Источник работы не относится к выбранному двигателю.")
            reference = Reference(manual=source["manual"], pdf_page=source["pdf_page"])
            if reference not in references:
                references.append(reference)
        # The exact same actions and parameters are reviewed in the ticket and checklist.
        operations.append(f"{step['action']}.\n{step['instruction']}")
    if not references:
        raise StoreConflict("Не найдено подходящее руководство для очной проверки. Оформите дефектовку вручную.")
    causes = "; ".join(item["label"] for item in selected)
    conclusion = f"По записи отмечено отклонение «{diagnosis.anomaly_title}». Причина не подтверждена. Выбранные механиком версии для физической проверки: {causes}. Исправления выполнять только после подтверждения соответствующего дефекта."
    priority, reason = ticket_priority(diagnosis)
    return TicketRequest(vehicle_id=context.vehicle_id, session_id=context.session_id, anomaly_type=diagnosis.anomaly_type,
        conclusion=conclusion, urgency=priority, operations=operations, spare_parts=[], references=references), reason
