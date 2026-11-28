"""Check a MotorMind deployment from a new visitor session."""

import argparse
import json
import re
from urllib.parse import urldefrag, urljoin

import httpx


DEMO_VEHICLE = "O658MX98"
REFERENCE_QUESTION = "Какой тепловой зазор выпускных клапанов у двигателя ЯМЗ-536?"
MANUAL = "536.3902150 РЭ"
CANONICAL_PDF = "/api/manuals/yamz-536-re#page=173"
EXHAUST_RANGE = re.compile(r"0[,.]40\s*[–—−-]\s*0[,.]50\s*мм", re.IGNORECASE)


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def get_json(client: httpx.Client, path: str) -> dict:
    response = client.get(path)
    response.raise_for_status()
    require("no-store" in response.headers.get("Cache-Control", ""), f"{path} должен отдавать Cache-Control: no-store.")
    return response.json()


def post_json(client: httpx.Client, path: str, body: dict) -> dict:
    response = client.post(path, json=body, headers={"Sec-Fetch-Site": "same-origin"})
    response.raise_for_status()
    return response.json()


def select(client: httpx.Client, session_id: str) -> dict:
    context = {"vehicle_id": DEMO_VEHICLE, "session_id": session_id}
    selection = post_json(client, "/api/context", context)
    require(selection.get("session_id") == session_id, "Сервер не подтвердил выбранную проверку.")
    require(bool(client.cookies.get("motormind_session")), "Публичный адрес не сохранил cookie механика.")
    return context


def verify_pdf(client: httpx.Client, link: str, page: int) -> None:
    url, fragment = urldefrag(urljoin(str(client.base_url), link))
    require(fragment == f"page={page}", "Ссылка не указывает на физическую страницу PDF.")
    with client.stream("GET", url, headers={"Range": "bytes=0-7"}) as response:
        require(response.status_code == 206, "Сервер PDF не обработал запрос Range.")
        require(response.headers.get("Content-Type", "").startswith("application/pdf"), "Ссылка не ведёт на PDF.")
        require(next(response.iter_bytes(chunk_size=8), b"").startswith(b"%PDF-"), "Ответ не содержит сигнатуру PDF.")


def verify_diagnosis(client: httpx.Client, session_id: str, status: str, quality: str) -> tuple[dict, dict]:
    context = select(client, session_id)
    result = post_json(client, "/api/diagnose", context)
    diagnosis = result.get("diagnosis") or {}
    require(all(diagnosis.get(name) == value for name, value in context.items()), "ML-ответ относится к другой проверке.")
    require(diagnosis.get("status") == status, f"{session_id}: неверный статус диагностики.")
    require(diagnosis.get("signal_quality") == quality, f"{session_id}: неверное качество записи.")
    require(result.get("draft") is None, "Диагностика сама подготовила заявку.")
    return context, result


def verify_model_reply(client: httpx.Client, context: dict) -> None:
    answer = post_json(client, "/api/chat", {**context, "message": REFERENCE_QUESTION})
    require(answer.get("mode") == "agent" and bool(answer.get("usage")), "DeepSeek не дал подтверждённый ответ с метриками.")
    require(EXHAUST_RANGE.search(answer.get("text", "")) is not None, "Ответ не содержит норматив 0,40–0,50 мм для выпускных клапанов.")
    # Both factory books document this same joint, range and cold-engine condition.
    allowed = {(MANUAL, 173), ("536.01.02 РК", 411)}
    source = next(
        (item for item in answer.get("sources", [])
         if (item.get("manual"), item.get("pdf_page")) in allowed
         and EXHAUST_RANGE.search(item.get("excerpt", "")) is not None),
        None,
    )
    require(source is not None, "Норматив не подтверждён выдержкой РЭ/173 или РК/411 двигателя ЯМЗ-536.")
    verify_pdf(client, source["url"], source["pdf_page"])


def verify_ticket(client: httpx.Client, context: dict) -> str:
    history_url = f"/api/vehicles/{DEMO_VEHICLE}/tickets"
    new_draft = post_json(client, "/api/tickets/draft", context)
    draft = new_draft.get("draft")
    require(draft is not None, "Агент не подготовил подтверждённый черновик.")
    require(bool(draft.get("operations")) and bool(draft.get("references")), "В черновике нет работ или ссылок.")
    require(not get_json(client, history_url).get("tickets"), "ТОиР показал заявку до подтверждения.")
    request = {**context, "draft_id": draft["id"], "version": draft["version"]}
    receipt = post_json(client, "/api/tickets/confirm", request)
    ticket_id = receipt.get("ticket_id", "")
    require(receipt.get("status") == "created" and re.fullmatch(r"TKT-\d+", ticket_id) is not None, "Не получен номер от ТОиР.")
    require(post_json(client, "/api/tickets/confirm", request) == receipt, "Повторное подтверждение вернуло другой номер.")
    tickets = get_json(client, history_url).get("tickets", [])
    require([item["ticket_id"] for item in tickets] == [ticket_id], "В журнале возникла лишняя заявка.")
    return ticket_id


def verify_frontend(client: httpx.Client) -> None:
    page = client.get("/")
    page.raise_for_status()
    require("text/html" in page.headers.get("Content-Type", ""), "Адрес стенда не отдаёт HTML.")
    require(any(name in page.text for name in ("MotorMind AI", "Цифровой механик")),
            "Публичный адрес не показывает интерфейс проекта.")
    require('id="root"' in page.text, "В странице нет корневого элемента приложения.")
    bundles = re.findall(r'<script\b[^>]*\bsrc=[\"\'](/assets/[^\"\']+\.js)[\"\']', page.text)
    require(bool(bundles), "В странице нет собранного интерфейса. Выполните npm --prefix web run build.")
    for bundle in bundles:
        response = client.get(bundle)
        response.raise_for_status()
        require(bool(response.content) and "javascript" in response.headers.get("Content-Type", ""),
                "Файл интерфейса недоступен или вместо JavaScript возвращается HTML.")


def verify(base_url: str, with_model: bool = False, submit_demo_ticket: bool = False) -> dict:
    with httpx.Client(base_url=base_url, timeout=45) as client:
        verify_frontend(client)
        health = get_json(client, "/api/health")
        require(health.get("status") == "ok", "Стенд не готов. Проверьте каталог, индекс и заглушки.")
        if with_model:
            require(health.get("model_configured") is True, "Настройте серверный секрет DEEPSEEK_API_KEY.")
        vehicles = get_json(client, "/api/vehicles")["vehicles"]
        session_count = sum(len(vehicle["sessions"]) for vehicle in vehicles)
        require(len(vehicles) == 50 and session_count == 195, "Каталог не совпал с комплектом заказчика.")
        _, normal = verify_diagnosis(client, "S-0060", "normal", "good")
        require(bool(normal.get("text")), "Норма не получила заключения.")
        _, failed = verify_diagnosis(client, "S-0062", "check_failed", "bad")
        require("повтор" in failed.get("text", "").lower(), "При сбое нет предложения повторить запись.")
        require(not failed.get("sources"), "При непригодной записи сформированы технические выводы.")
        _, warning = verify_diagnosis(client, "S-0063", "anomaly", "warning")
        require("помех" in warning.get("text", "").lower(), "В предупреждении нет оговорки о помехах.")
        context, anomaly = verify_diagnosis(client, "S-0061", "anomaly", "good")
        require(anomaly["diagnosis"].get("anomaly_type") == "F01", "В демонстрационной проверке ожидался F01.")
        if with_model:
            require(anomaly.get("mode") == "agent" and bool(anomaly.get("sources")), "Аномалия не получила объяснение с опорой на руководства.")
            verify_model_reply(client, context)
        else:
            verify_pdf(client, CANONICAL_PDF, 173)
        ticket_id = verify_ticket(client, context) if submit_demo_ticket else None
    return {
        "vehicles": len(vehicles),
        "sessions": session_count,
        "pdf_range": True,
        "model_workflow_checked": with_model,
        "ticket_id": ticket_id,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--with-model", action="store_true", help="проверить живой ответ модели по руководству")
    parser.add_argument("--submit-demo-ticket", action="store_true", help="подтвердить одну тестовую заявку в Mock ТОиР")
    args = parser.parse_args()
    if args.submit_demo_ticket and not args.with_model:
        parser.error("--submit-demo-ticket requires --with-model")
    try:
        result = verify(args.base_url, args.with_model, args.submit_demo_ticket)
    except (httpx.HTTPError, ValueError, KeyError) as error:
        raise SystemExit(f"Проверка не пройдена. {error}") from error
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
