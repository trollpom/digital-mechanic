import asyncio
import json

import httpx
import pytest

from app.agent import Agent
from app.deepseek import DeepSeek
from app.knowledge import KnowledgeUnavailable


VEHICLE = {"engine_model": "ЯМЗ-536", "vehicle_id": "O658MX98"}
DIAGNOSIS = {
    "status": "anomaly",
    "anomaly_type": "F01",
    "anomaly_title": "Клапанный механизм",
    "confidence": 0.53,
    "signal_quality": "warning",
}
MANUAL = "536.3902150 РЭ"
SOURCE_ID = "yamz-536-re:173:1"
SPECIFICATION = "Зазор выпускных клапанов должен составлять 0,40–0,50 мм."
PROCEDURE = "Проверить зазор в приводе клапанов первого цилиндра."
UNRELATED = "Проверить давление масла в системе смазки."
FOREIGN_SCOPE = "Только для ЯМЗ-5363 зазор выпускных клапанов составляет 0,95 мм."


class Knowledge:
    def __init__(self, available=True):
        self.available = available
        self.queries = []

    def search(self, engine_model, query, limit):
        self.queries.append((engine_model, query, limit))
        if not self.available:
            raise KnowledgeUnavailable("test index unavailable")
        return [
            {
                "id": SOURCE_ID,
                "manual": MANUAL,
                "pdf_page": 173,
                "url": "/api/manuals/yamz-536-re#page=173",
                "text": f"{SPECIFICATION}\n{PROCEDURE}\n{UNRELATED}\n{FOREIGN_SCOPE}",
            },
            {
                "id": "foreign:42:1",
                "manual": "Чужой двигатель",
                "pdf_page": 42,
                "url": "/api/manuals/foreign#page=42",
                "text": "Зазор выпускных клапанов должен составлять 9,99 мм.",
            },
        ]

    def validate_reference(self, engine, manual, page):
        return (engine, manual, page) == ("ЯМЗ-536", MANUAL, 173)

    def is_evidence_applicable(self, engine, source_id, quote):
        return engine == "ЯМЗ-536" and source_id == SOURCE_ID and quote != FOREIGN_SCOPE


def tool(name, arguments=None):
    return {"name": name, "arguments": json.dumps(arguments or {}, ensure_ascii=False)}


def invoke(responses, *, intent="chat", diagnosis=None, can_draft=False, knowledge=None):
    requests = []
    executed = []
    knowledge = knowledge or Knowledge()

    async def diagnose():
        executed.append("diagnose")
        return diagnosis or DIAGNOSIS

    async def dispatch(request):
        number = len(requests)
        requests.append(json.loads(request.content))
        assert request.url == httpx.URL("https://api.deepseek.com/chat/completions")
        assert request.headers["authorization"] == "Bearer testing"
        if isinstance(responses[number], int):
            return httpx.Response(responses[number], json={"untrusted": "not disclosed"})
        calls = [
            {"id": f"{number}-{offset}", "type": "function", "function": function}
            for offset, function in enumerate(responses[number])
        ]
        return httpx.Response(200, json={
            "choices": [{"message": {"role": "assistant", "content": None, "tool_calls": calls}}],
            "usage": {"prompt_tokens": 1300, "completion_tokens": 150, "prompt_cache_hit_tokens": 400},
        })

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(dispatch)) as client:
            provider = DeepSeek("testing", "https://api.deepseek.com", "deepseek-flash", client=client)
            return await Agent(knowledge, provider).respond(
                vehicle=VEHICLE,
                session_id="S-0063",
                message="Какой зазор выпускного клапана и как его проверить?",
                diagnosis=diagnosis,
                intent=intent,
                diagnose=diagnose,
                can_draft=can_draft,
            )

    return asyncio.run(run()), requests, executed, knowledge


@pytest.mark.parametrize("intent", ["diagnose", "chat"])
def test_native_diagnosis_and_verified_manual_evidence(intent):
    result, requests, ml, kb = invoke([
        [tool("get_diagnosis"), tool("get_diagnosis")],
        [tool("search_manuals", {"query": "зазор выпускных клапанов"})],
        [tool("answer", {"claims": [{"kind": "check", "source_id": SOURCE_ID, "quote": SPECIFICATION}]})],
    ], intent=intent)
    assert ml == ["diagnose"]
    assert kb.queries == [("ЯМЗ-536", "зазор выпускных клапанов", 6)]
    assert result.mode == "agent"
    assert "помехи" in result.text and "53%" in result.text
    assert SPECIFICATION in result.text and result.sources[0].pdf_page == 173
    assert result.trace == ["get_diagnosis", "search_manuals", "answer"]
    assert [request["thinking"] for request in requests] == [{"type": "disabled"}] * 3
    assert result.usage[0] == {
        "provider": "deepseek", "model": "deepseek-flash", "step": "routing",
        "input_tokens": 1300, "output_tokens": 150, "cached_input_tokens": 400,
    }


def test_prefetched_anomaly_goes_straight_to_manual_search():
    result, requests, ml, _ = invoke([
        [tool("search_manuals", {"query": "зазор выпускных клапанов"})],
        [tool("answer", {"claims": [{"kind": "check", "source_id": SOURCE_ID, "quote": SPECIFICATION}]})],
    ], intent="diagnose", diagnosis=DIAGNOSIS)
    assert not ml
    assert len(requests) == 2
    assert all(
        definition["function"]["name"] != "get_diagnosis"
        for request in requests for definition in request["tools"]
    )
    assert result.trace == ["search_manuals", "answer"]
    assert result.mode == "agent" and SPECIFICATION in result.text and "53%" in result.text


def test_rejects_invented_number_untrusted_page_and_clipped_precision():
    result, requests, _, _ = invoke([
        [tool("search_manuals", {"query": "зазор выпускных клапанов"})],
        [tool("answer", {"claims": [
            {"kind": "finding", "source_id": SOURCE_ID, "quote": SPECIFICATION.replace("0,50", "0,512")},
            {"kind": "finding", "source_id": "foreign:42:1",
             "quote": "Зазор выпускных клапанов должен составлять 9,99 мм."},
            {"kind": "finding", "source_id": SOURCE_ID, "quote": SPECIFICATION.split("0,50")[0] + "0"},
        ]})],
        [tool("answer", {"claims": []})],
    ])
    assert result.mode == "no_evidence"
    assert result.sources == [] and all(value not in result.text for value in ("9,99", "0,512", "0,40"))
    payload = json.loads(requests[1]["messages"][-1]["content"])
    assert [hit["id"] for hit in payload] == [SOURCE_ID]
    assert "Утверждения не подтверждены" in requests[2]["messages"][-1]["content"]


def test_rejects_manual_excerpt_for_a_different_variant_in_a_shared_document():
    result, _, _, _ = invoke([
        [tool("search_manuals", {"query": "зазор выпускных клапанов"})],
        [tool("answer", {"claims": [{"kind": "finding", "source_id": SOURCE_ID, "quote": FOREIGN_SCOPE}]})],
        [tool("answer", {"claims": []})],
    ])
    assert result.mode == "no_evidence"
    assert result.sources == [] and "0,95" not in result.text


def test_bad_recording_stops_before_rag_even_if_model_proposes_search():
    result, requests, ml, kb = invoke([
        [tool("get_diagnosis"), tool("search_manuals", {"query": "зазоры"})],
    ], intent="diagnose", diagnosis={"status": "anomaly", "signal_quality": "bad"})
    assert ml == [] and requests == [] and kb.queries == []
    assert "Повторите запись" in result.text
    assert result.sources == [] and result.draft is None


def test_draft_uses_a_relevant_documented_inspection():
    supported = {"action": "check", "subject": "зазор в приводе клапанов первого цилиндра",
                 "source_id": SOURCE_ID, "quote": PROCEDURE}
    unrelated = {"action": "check", "subject": "давление масла",
                 "source_id": SOURCE_ID, "quote": UNRELATED}
    result, requests, ml, _ = invoke([
        [tool("search_manuals", {"query": "проверка клапанного механизма"})],
        [tool("prepare_draft", {"operations": [supported, unrelated], "spare_parts": []})],
    ], intent="draft", diagnosis=DIAGNOSIS, can_draft=True)
    assert ml == []
    assert any(definition["function"]["name"] == "prepare_draft" for definition in requests[0]["tools"])
    assert result.draft is not None
    assert result.draft.operations == ["Проверить зазор в приводе клапанов первого цилиндра"]
    assert result.draft.references[0].excerpt == PROCEDURE
    assert result.draft.spare_parts == []
    assert "подтвердите" in result.text and "TKT-" not in result.text


def test_draft_requires_a_relevant_supported_check():
    unrelated = {"action": "check", "subject": "давление масла",
                 "source_id": SOURCE_ID, "quote": UNRELATED}
    mixed_quote = {**unrelated, "quote": f"{PROCEDURE} {UNRELATED}"}
    fake = {"action": "check", "subject": "зазор в приводе клапанов",
            "source_id": SOURCE_ID, "quote": "Проверить зазор в приводе клапанов контрольным омметром."}
    result, requests, _, _ = invoke([
        [tool("search_manuals", {"query": "проверка клапанного механизма"})],
        [tool("prepare_draft", {"operations": [unrelated, mixed_quote, fake], "spare_parts": []})],
        [tool("answer", {"claims": []})],
    ], intent="draft", diagnosis=DIAGNOSIS, can_draft=True)
    assert result.mode == "no_evidence"
    assert result.draft is None and "Черновик не сформирован" in result.text
    assert "проверяемая выдержка" in requests[2]["messages"][-1]["content"]


def test_explicit_draft_without_eligible_diagnosis_uses_no_provider_or_mock():
    result, requests, ml, _ = invoke([], intent="draft", can_draft=True)
    assert result.mode == "blocked"
    assert result.draft is None and not requests and not ml


def test_provider_failure_preserves_diagnosis_and_missing_index_state():
    result, _, ml, _ = invoke([503], intent="diagnose", knowledge=Knowledge(available=False))
    assert ml == ["diagnose"]
    assert result.mode == "search_unavailable"
    assert "Модель отметила отклонение" in result.text and "Поиск по руководствам сейчас недоступен" in result.text
    assert result.trace == ["provider_unavailable", "get_diagnosis", "search_manuals"]


def test_draft_recognizes_irregular_rocker_plural():
    quote = "Проверить крепление стоек оси коромысел."
    class RockerKnowledge(Knowledge):
        def search(self, engine_model, query, limit):
            hits = super().search(engine_model, query, limit)
            hits[0]["text"] += chr(10) + quote
            return hits
    result, _, _, _ = invoke([
        [tool("search_manuals", {"query": "крепление коромысел"})],
        [tool("prepare_draft", {"operations": [{
            "action": "check", "subject": "крепление стоек оси коромысел",
            "source_id": SOURCE_ID, "quote": quote,
        }], "spare_parts": []})],
    ], intent="draft", diagnosis=DIAGNOSIS, can_draft=True, knowledge=RockerKnowledge())
    assert result.draft is not None
    assert result.draft.operations == ["Проверить крепление стоек оси коромысел"]


def test_draft_feedback_corrects_subject_without_weakening_quote_checks():
    item = {"action": "check", "subject": "тепловой зазор в приводе клапанов первого цилиндра",
            "source_id": SOURCE_ID, "quote": PROCEDURE}
    corrected = {**item, "subject": "зазор в приводе клапанов первого цилиндра"}
    result, requests, _, _ = invoke([
        [tool("search_manuals", {"query": "проверка клапанного механизма"})],
        [tool("prepare_draft", {"operations": [item], "spare_parts": []})],
        [tool("prepare_draft", {"operations": [corrected], "spare_parts": []})],
    ], intent="draft", diagnosis=DIAGNOSIS, can_draft=True)
    assert result.draft is not None
    feedback = json.loads(requests[2]["messages"][-1]["content"])
    assert "subject" in feedback["requirements"][0]["problem"]


def test_uncitable_draft_is_distinct_from_provider_outage():
    invalid = {"action": "check", "subject": "зазор клапанов",
               "source_id": SOURCE_ID, "quote": "Проверить зазор клапанов несуществующим прибором."}
    failure = [tool("prepare_draft", {"operations": [invalid], "spare_parts": []})]
    result, _, _, _ = invoke([
        [tool("search_manuals", {"query": "проверка клапанов"})],
        failure, failure, failure,
    ], intent="draft", diagnosis=DIAGNOSIS, can_draft=True)
    assert result.mode == "grounding_failed"
    assert result.draft is None
    assert "проверку оснований" in result.text
    assert "Модель сейчас недоступна" not in result.text


def test_real_provider_failure_during_draft_keeps_outage_state():
    result, _, _, _ = invoke([503], intent="draft", diagnosis=DIAGNOSIS, can_draft=True)
    assert result.mode == "provider_unavailable"
    assert result.draft is None


@pytest.mark.parametrize("operations", [None, {}, "check", [{
    "action": [], "subject": "зазор в приводе клапанов первого цилиндра",
    "source_id": SOURCE_ID, "quote": PROCEDURE,
}]])
def test_draft_feedback_handles_malformed_model_arguments(operations):
    result, _, _, _ = invoke([
        [tool("search_manuals", {"query": "проверка клапанов"})],
        [tool("prepare_draft", {"operations": operations, "spare_parts": []})],
        [tool("answer", {"claims": []})],
    ], intent="draft", diagnosis=DIAGNOSIS, can_draft=True)
    assert result.draft is None
    assert result.mode == "no_evidence"


def test_mixed_valid_and_fabricated_claims_require_correction_before_answer():
    condition = {"kind": "check", "source_id": SOURCE_ID, "quote": PROCEDURE}
    wrong = {"kind": "finding", "source_id": SOURCE_ID, "quote": SPECIFICATION.replace("0,50", "0,80")}
    correct = {**wrong, "quote": SPECIFICATION}
    result, requests, _, _ = invoke([
        [tool("search_manuals", {"query": "зазор выпускных клапанов"})],
        [tool("answer", {"claims": [wrong, condition]})],
        [tool("answer", {"claims": [correct, condition]})],
    ])
    assert len(requests) == 3
    assert SPECIFICATION in result.text and PROCEDURE in result.text
    assert "0,80" not in result.text
    feedback = json.loads(requests[2]["messages"][-1]["content"])
    assert feedback["requirements"][0]["claim"] == 1
    assert result.trace == ["search_manuals", "answer"]


def test_unrepaired_partial_answer_does_not_silently_drop_requested_norm():
    result, requests, _, _ = invoke([
        [tool("search_manuals", {"query": "зазор выпускных клапанов"})],
        [tool("answer", {"claims": [
            {"kind": "finding", "source_id": SOURCE_ID, "quote": SPECIFICATION.replace("0,50", "0,80")},
            {"kind": "check", "source_id": SOURCE_ID, "quote": PROCEDURE},
        ]})],
        [tool("answer", {"claims": []})],
    ])
    assert len(requests) == 3 and result.mode == "no_evidence"
    assert result.sources == [] and PROCEDURE not in result.text and "0,80" not in result.text
