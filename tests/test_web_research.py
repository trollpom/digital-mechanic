"""Meaningful boundaries for live source selection and grounded web opinions."""
import asyncio
import json
import httpx
import pytest
from app.deepseek import ModelReply
from app.web_research import WebResearch, safe_url, source_scope

TEXT = "Увеличен зазор в клапанном механизме. При этом слышен звонкий стук."
DIAGNOSIS = {"status": "anomaly", "signal_quality": "good", "anomaly_title": "Клапанный механизм", "description": "Звонкий стук в верхней части двигателя", "anomaly_type": "F01"}

class Provider:
    def __init__(self, candidates=None):
        self.calls = 0
        self.candidates = candidates if candidates is not None else [{"cause": "Увеличен зазор", "source_id": "web_1", "excerpt": "Увеличен зазор в клапанном механизме."}]

    async def complete(self, messages, tools):
        self.calls += 1
        assert "O658MX98" not in json.dumps(messages)
        return ModelReply({"tool_calls": [{"function": {"name": "web_opinions", "arguments": json.dumps({"hypotheses": self.candidates})}}]}, {"total_tokens": 123})


def run(candidates=None, items=None, diagnosis=None, status=200, repeat=False, excluded=None):
    async def scenario():
        traffic = []
        def transport(request):
            traffic.append(json.loads(request.content))
            return httpx.Response(status, json={"results": items if items is not None else [{"title": "ЯМЗ-536 причины стука", "url": "https://forum.example.org/topic", "content": TEXT, "snippet": TEXT}]})
        provider = Provider(candidates)
        async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as client:
            service = WebResearch(provider=provider, client=client, api_key="server-test-key", base_url="https://api.deepseek.com/v1")
            result = await service.analyze("ЯМЗ-536", diagnosis or DIAGNOSIS, excluded_causes=excluded)
            if repeat:
                result = await service.analyze("ЯМЗ-536", diagnosis or DIAGNOSIS, excluded_causes=excluded)
            return result, traffic, provider
    return asyncio.run(scenario())


def test_live_search_is_bounded_grounded_and_cached():
    result, traffic, provider = run(repeat=True)
    assert result["state"] == "hypotheses" and result["cached"]
    assert result["checked_at"]
    assert result["hypotheses"][0]["evidence"][0]["excerpt"] in TEXT
    assert result["sources"][0]["content_basis"] == "page"
    assert len(traffic) == provider.calls == 1
    request = traffic[0]
    assert request["count"] == 8 and request["need_content"] is True
    assert "ЯМЗ-536" in request["query"] and "F01" not in request["query"] and len(request["query"]) <= 128
    assert "server-test-key" not in json.dumps(result)


@pytest.mark.parametrize(("status", "quality", "state"), [("normal","good","normal"),("check_failed","bad","repeat_recording"),("anomaly","bad","repeat_recording")])
def test_unsuitable_results_never_contact_search_or_model(status, quality, state):
    result, traffic, provider = run(diagnosis={**DIAGNOSIS,"status":status,"signal_quality":quality})
    assert result["state"] == state and traffic == [] and provider.calls == 0


def test_warning_is_visible_and_missing_page_text_is_honest():
    result, _, _ = run(diagnosis={**DIAGNOSIS,"signal_quality":"warning"}, items=[{"title":"ЯМЗ 536 клапаны","url":"https://forum.example.org/topic","summary":TEXT}])
    assert any("помехи" in text for text in result["caveats"])
    assert result["sources"][0]["content_basis"] == "search_summary"


@pytest.mark.parametrize("candidate", [
    {"cause":"Увеличен зазор","source_id":"invented","excerpt":TEXT},
    {"cause":"Изношен коленчатый вал","source_id":"web_1","excerpt":TEXT},
    {"cause":"Увеличен зазор","source_id":"web_1","excerpt":"Увеличен зазор, и это полностью выдуманная цитата."},
    {"cause":"зазор","source_id":"web_1","excerpt":"Нормативный зазор составляет 0,4 мм."},
])
def test_invented_source_quote_cause_or_norm_is_not_an_opinion(candidate):
    text = TEXT + " Нормативный зазор составляет 0,4 мм."
    result, _, _ = run(candidates=[candidate], items=[{"title":"ЯМЗ-536","url":"https://forum.example.org/topic","content":text}])
    assert result["state"] == "insufficient" and result["hypotheses"] == []


def test_wrong_engine_and_unsafe_url_are_removed_before_model():
    result, _, provider = run(items=[{"title":"ЯМЗ-534 клапаны","url":"https://forum.example.org/534","content":TEXT}, {"title":"ЯМЗ-536","url":"https://127.0.0.1/api","content":TEXT}])
    assert result["sources"] == result["hypotheses"] == [] and provider.calls == 0
    assert source_scope("ЗМЗ-40904.10", {"title":"ЗМЗ-40905.10 замена форсунки"}) is None


@pytest.mark.parametrize("url", ["http://example.org", "javascript:alert(1)", "https://user:pass@example.org", "https://127.0.0.1/x", "https://169.254.169.254/x", "https://service.internal/x", "https://127.1/x", "https://[::1]/x"])
def test_unsafe_source_urls_are_not_published(url):
    assert safe_url(url) is None


@pytest.mark.parametrize("status", [401,402,429,503])
def test_search_failure_has_no_fabricated_sources_or_hypotheses(status):
    result, _, provider = run(status=status)
    assert result["state"] == "unavailable" and result["sources"] == result["hypotheses"] == []
    assert provider.calls == 0 and result["google_url"].startswith("https://www.google.com/search?")

@pytest.mark.parametrize("calls", [{"invalid":"shape"}, [None], [{"function":"invalid"}]])
def test_malformed_model_tool_calls_are_not_reported_as_causes(calls):
    async def scenario():
        class MalformedProvider:
            async def complete(self, messages, tools):
                return ModelReply({"tool_calls":calls}, {})
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(200, json={"results":[{"title":"ЯМЗ-536","url":"https://forum.example.org/topic","content":TEXT}]}))) as client:
            return await WebResearch(provider=MalformedProvider(), client=client, api_key="server-test-key", base_url="https://api.deepseek.com").analyze("ЯМЗ-536", DIAGNOSIS)
    assert asyncio.run(scenario())["hypotheses"] == []


def test_previously_shown_manual_cause_is_not_repeated_as_another_web_variant():
    result, traffic, provider = run(excluded=["Увеличен тепловой зазор в приводе клапанов"])
    assert provider.calls == 1 and len(traffic) == 1
    assert result["hypotheses"] == [] and result["state"] == "insufficient"
