"""Exercise the product boundary with the original stubs and a scripted model transport."""

import json
import sys
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.agent import Agent
from app.config import Settings
from app.deepseek import DeepSeek
from app.ingest import build_index
from app.knowledge import KnowledgeBase
from app.main import create_app


ROOT = Path(__file__).resolve().parents[1]
ANOMALY = {"vehicle_id": "O658MX98", "session_id": "S-0061"}
FAILED = {**ANOMALY, "session_id": "S-0062"}
NORMAL = {**ANOMALY, "session_id": "S-0060"}
WARNING = {**ANOMALY, "session_id": "S-0063"}
QUESTION = "Когда можно измерять зазор и какой должен быть на выпуске?"
DRAFT = "Создай заявку на дефектовку."


def tool_reply(name: str, arguments: dict, index: int) -> httpx.Response:
    return httpx.Response(200, json={
        "choices": [{"message": {
            "role": "assistant",
            "content": None,
            "tool_calls": [{
                "id": f"test_call_{index}",
                "type": "function",
                "function": {"name": name, "arguments": json.dumps(arguments, ensure_ascii=False)},
            }],
        }}],
        "usage": {"prompt_tokens": 100, "completion_tokens": 40, "prompt_cache_hit_tokens": 0},
    })


def complete(request: httpx.Request) -> httpx.Response:
    body = json.loads(request.content)
    assert request.url.path == "/chat/completions"
    assert body["model"] == "deepseek-flash"
    assert body["thinking"]["type"] == "disabled"
    messages = body["messages"]
    context = json.loads(messages[0]["content"].rsplit("\n\nКонтекст: ", 1)[1])
    last = messages[-1]
    user_message = next(m["content"] for m in reversed(messages) if m["role"] == "user")
    index = len(messages)
    if last["role"] == "user" and context["intent"] == "diagnose":
        return tool_reply("get_diagnosis", {}, index)
    payload = json.loads(last["content"]) if last["role"] == "tool" else None
    if not isinstance(payload, list):
        return tool_reply("search_manuals", {
            "query": "проверка тепловых зазоров клапанов регулировка щуп выпуск",
        }, index)

    if "заявк" in user_message.lower():
        subject = "зазор по предельным щупам"
        source = next(fragment for fragment in payload if subject in " ".join(fragment["text"].split()))
        excerpt = "проверить зазор по предельным щупам: при правильно установленных зазорах щуп"
        return tool_reply("prepare_draft", {"operations": [{
            "action": "check", "subject": subject, "source_id": source["id"], "quote": excerpt,
        }], "spare_parts": []}, index)

    source = next(fragment for fragment in payload if "yamz-536-re:173:" in fragment["id"])
    excerpt = "для выпускных клапанов: 0,40 – 0,50 мм."
    return tool_reply("answer", {"claims": [{
        "kind": "check", "source_id": source["id"], "quote": excerpt,
    }]}, index)


@pytest.fixture(scope="module")
def customer_inputs(tmp_path_factory):
    sys.path.insert(0, str(ROOT / "input" / "_prepared"))
    from mock_ml.app import app as mock_ml
    from mock_toir.app import app as mock_toir

    default_index = ROOT / "runtime" / "knowledge.sqlite3"
    knowledge = KnowledgeBase(default_index, ROOT / "input" / "manuals")
    if not knowledge.ready:
        index = tmp_path_factory.mktemp("knowledge") / "knowledge.sqlite3"
        build_index(ROOT / "input" / "manuals", index)
        knowledge = KnowledgeBase(index, ROOT / "input" / "manuals")
    return knowledge, mock_ml, mock_toir


@pytest.fixture
def product(customer_inputs, tmp_path):
    knowledge, mock_ml, mock_toir = customer_inputs
    transports = {
        "ml.test": httpx.ASGITransport(app=mock_ml),
        "toir.test": httpx.ASGITransport(app=mock_toir),
    }
    traffic = {"diagnoses": [], "tickets": [], "lose_ack": False}

    async def upstream(request):
        if request.url.path == "/diagnose":
            traffic["diagnoses"].append(json.loads(request.content))
        if request.url.path == "/tickets":
            traffic["tickets"].append(json.loads(request.content))
        response = await transports[request.url.host].handle_async_request(request)
        if request.url.path == "/tickets" and traffic["lose_ack"]:
            await response.aclose()
            raise httpx.ReadTimeout("test lost acknowledgement", request=request)
        return response

    settings = Settings(
        database_path=tmp_path / "motormind.sqlite3",
        index_path=knowledge.index_path,
        mock_ml_url="http://ml.test",
        mock_toir_url="http://toir.test",
    )
    model_client = httpx.AsyncClient(transport=httpx.MockTransport(complete))
    agent = Agent(knowledge, DeepSeek("test-only", "https://model.test", "deepseek-flash", client=model_client))
    app = create_app(settings, mock_transport=httpx.MockTransport(upstream), agent=agent, knowledge=knowledge)
    with TestClient(app) as client:
        yield client, traffic
        client.portal.call(model_client.aclose)


def request_ticket(client: TestClient) -> dict:
    assert client.post("/api/context", json=ANOMALY).status_code == 200
    diagnosis = client.post("/api/diagnose", json=ANOMALY)
    assert diagnosis.status_code == 200, diagnosis.text
    assert diagnosis.json()["diagnosis"]["anomaly_type"] == "F01"

    prepared = client.post("/api/chat", json={**ANOMALY, "message": DRAFT})
    assert prepared.status_code == 200, prepared.text
    draft = prepared.json()["draft"]
    assert draft is not None, prepared.text
    assert draft["operations"] and draft["references"]
    assert draft["spare_parts"] == []
    return {**ANOMALY, "draft_id": draft["id"], "version": draft["version"]}


def test_real_customer_adapters_and_grounded_ticket(product):
    client, traffic = product
    health = client.get("/api/health").json()
    assert health["status"] == "ok"
    vehicles = client.get("/api/vehicles").json()["vehicles"]
    assert len(vehicles) == 50
    assert sum(len(vehicle["sessions"]) for vehicle in vehicles) == 195

    confirmation = request_ticket(client)
    assert len(traffic["diagnoses"]) == 1
    assert not traffic["tickets"]

    answer = client.post("/api/chat", json={**ANOMALY, "message": QUESTION}).json()
    assert "0,40 – 0,50 мм" in answer["text"]
    assert "search_manuals" in answer["trace"]
    assert len(traffic["diagnoses"]) == 1
    source = next(source for source in answer["sources"] if source["pdf_page"] == 173)
    assert source["manual"] == "536.3902150 РЭ"
    assert source["url"].endswith("#page=173")
    file = client.get(source["url"].split("#")[0], headers={"Range": "bytes=0-15"})
    assert file.status_code == 206 and file.content.startswith(b"%PDF")

    receipt = client.post("/api/tickets/confirm", json=confirmation)
    assert receipt.status_code == 200, receipt.text
    assert receipt.json()["ticket_id"].startswith("TKT-")
    assert client.post("/api/tickets/confirm", json=confirmation).json() == receipt.json()
    assert len(traffic["tickets"]) == 1
    assert set(traffic["tickets"][0]) == {
        "vehicle_id", "session_id", "anomaly_type", "conclusion",
        "urgency", "operations", "spare_parts", "references",
    }
    assert set(traffic["tickets"][0]["references"][0]) == {"manual", "pdf_page"}
    assert client.get(f"/api/vehicles/{ANOMALY['vehicle_id']}/tickets").json()["tickets"][0][
        "ticket_id"
    ] == receipt.json()["ticket_id"]

    client.cookies.clear()
    assert client.post("/api/context", json=ANOMALY).status_code == 200
    assert client.get(f"/api/vehicles/{ANOMALY['vehicle_id']}/tickets").json() == {"tickets": []}
    assert client.post("/api/tickets/confirm", json=confirmation).status_code == 409
    assert len(traffic["tickets"]) == 1


def test_statuses_and_stale_confirmation(product):
    client, traffic = product
    confirmation = request_ticket(client)

    for pair, status, phrase in (
        (FAILED, "check_failed", "Повторите запись"),
        (NORMAL, "normal", "Значимых отклонений"),
        (WARNING, "anomaly", "помехи"),
    ):
        assert client.post("/api/context", json=pair).status_code == 200
        result = client.post("/api/diagnose", json=pair).json()
        assert result["diagnosis"]["status"] == status
        assert phrase in result["text"]
        assert result["draft"] is None
        if pair in (FAILED, NORMAL):
            blocked = client.post("/api/tickets/draft", json=pair).json()
            assert blocked["draft"] is None

    assert client.post("/api/context", json=ANOMALY).status_code == 200
    assert client.post("/api/tickets/confirm", json=confirmation).status_code == 409
    assert client.post("/api/diagnose", json={**ANOMALY, "session_id": "S-0001"}).status_code == 404
    assert not traffic["tickets"]


def test_unknown_ticket_acknowledgement_does_not_retry(product):
    client, traffic = product
    confirmation = request_ticket(client)
    traffic["lose_ack"] = True

    failed = client.post("/api/tickets/confirm", json=confirmation)
    assert failed.status_code == 504
    assert "TKT-" not in failed.text
    assert client.post("/api/tickets/confirm", json=confirmation).status_code == 409
    assert len(traffic["tickets"]) == 1
