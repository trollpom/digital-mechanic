"""Verify research routes with the real catalogue and unchanged customer stubs."""
import sys
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.knowledge import KnowledgeBase
from app.main import create_app
from app.research import ResearchDatabase, build_database

ROOT = Path(__file__).resolve().parents[1]
PAIR = {"vehicle_id": "O658MX98", "session_id": "S-0061"}


@pytest.fixture
def research_product(tmp_path):
    sys.path.insert(0, str(ROOT / "input" / "_prepared"))
    from mock_ml.app import app as ml
    from mock_toir.app import app as toir
    path = tmp_path / "research.sqlite3"
    build_database(ROOT / "data" / "research", path)
    traffic = []
    transports = {
        "ml.test": httpx.ASGITransport(app=ml),
        "toir.test": httpx.ASGITransport(app=toir),
    }

    async def upstream(request):
        if request.method == "POST":
            traffic.append(request.url.path)
        return await transports[request.url.host].handle_async_request(request)

    settings = Settings(
        database_path=tmp_path / "application.sqlite3",
        research_path=path,
        mock_ml_url="http://ml.test",
        mock_toir_url="http://toir.test",
    )
    app = create_app(settings, mock_transport=httpx.MockTransport(upstream))
    with TestClient(app) as client:
        yield client, traffic, path


def select(client, pair=PAIR):
    assert client.post("/api/context", json=pair).status_code == 200


def test_search_finds_external_material_without_ml_or_ticket(research_product):
    client, traffic, _ = research_product
    status = client.get("/api/research/status").json()
    assert status["ready"] is True
    assert (status["hypotheses"], status["sources"], status["forum_sources"]) == (71, 45, 23)
    select(client)
    response = client.post("/api/research/search", json={**PAIR, "message": "траверса"})
    assert response.status_code == 200
    result = response.json()
    assert result["engine_model"] == "ЯМЗ-536"
    assert result["hypotheses"][0]["id"] == "y536_f01_valve_bridge"
    assert all(item["source_id"].startswith("y536_") for item in result["sources"])
    assert any(item["kind"] == "forum" for item in result["sources"])
    assert all(item["basis"] == "query" for item in result["hypotheses"])
    assert traffic == []
    assert client.post("/api/research/analyze", json=PAIR).status_code == 409


def test_analyze_uses_verified_ml_and_opens_original_pdf(research_product):
    client, traffic, _ = research_product
    select(client)
    assert client.post("/api/diagnose", json=PAIR).status_code == 200
    result = client.post("/api/research/analyze", json=PAIR).json()
    assert result["state"] == "hypotheses"
    assert result["hypotheses"][0]["id"] == "y536_f01_valve_lash"
    assert result["hypotheses"][0]["basis"] == "symptoms"
    evidence = result["hypotheses"][0]["evidence"][0]
    assert evidence["url"] == "/api/manuals/yamz-536-re#page=173"
    pdf = client.get(evidence["url"].split("#")[0], headers={"Range": "bytes=0-7"})
    assert pdf.status_code == 206 and pdf.content.startswith(b"%PDF-")
    assert traffic == ["/diagnose"]
    assert client.get("/api/vehicles/O658MX98/tickets").json()["tickets"] == []


@pytest.mark.parametrize(("session", "state"), [
    ("S-0060", "normal"), ("S-0062", "repeat_recording"), ("S-0063", "hypotheses"),
])
def test_quality_controls_apply_to_research(research_product, session, state):
    client, traffic, _ = research_product
    pair = {**PAIR, "session_id": session}
    select(client, pair)
    assert client.post("/api/diagnose", json=pair).status_code == 200
    result = client.post("/api/research/analyze", json=pair).json()
    assert result["state"] == state
    if state != "hypotheses":
        assert result["hypotheses"] == []
    else:
        assert any("помех" in item for item in result["caveats"])
    assert "/tickets" not in traffic


def test_research_rejects_stale_context_forgery_and_cross_origin(research_product):
    client, traffic, _ = research_product
    select(client)
    assert client.post("/api/research/search", json={
        **PAIR, "message": "стук", "engine_model": "ЗМЗ-40905.10",
    }).status_code == 422
    assert client.post("/api/research/search", json={
        **PAIR, "message": "стук",
    }, headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert client.post("/api/research/search", json={
        **PAIR, "session_id": "S-0062", "message": "стук",
    }).status_code == 409
    client.cookies.clear()
    assert client.post("/api/research/search", json={**PAIR, "message": "стук"}).status_code == 409
    assert traffic == []


def test_missing_research_index_does_not_disable_main_workflow(research_product):
    client, _, path = research_product
    path.unlink()
    assert client.get("/api/health").json()["status"] == "ok"
    assert client.get("/api/research/status").json() == {"ready": False}
    select(client)
    assert client.post("/api/research/search", json={**PAIR, "message": "стук"}).status_code == 503


def test_search_filters_exact_modification_and_handles_no_evidence(research_product):
    _, _, path = research_product
    database = ResearchDatabase(path)
    earlier = database.search("ЗМЗ-40904.10", "форсунка")
    later = database.search("ЗМЗ-40905.10", "форсунка")
    assert "z409_05_injector_or_connector" not in {item["id"] for item in earlier["hypotheses"]}
    assert "z409_05_injector_or_connector" in {item["id"] for item in later["hypotheses"]}
    unknown = database.search("ЯМЗ-536", "жираф")
    assert unknown["hypotheses"] == unknown["sources"] == []
    assert unknown["reason"]
