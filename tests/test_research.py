import copy
import json

import pytest

from app.domain import Diagnosis
from app.research import ResearchDatabase, build_database


DIESEL_A = "ЯМЗ-236М2"
DIESEL_B = "ЯМЗ-536"
PETROL = "ЗМЗ-5234.10"

DIAGNOSIS = {
    "vehicle_id": "A123TT77",
    "session_id": "S-0001",
    "status": "anomaly",
    "anomaly_type": "F01",
    "anomaly_title": "Клапанный механизм",
    "anomaly_score": 0.72,
    "confidence": 0.81,
    "signal_quality": "good",
    "description": "Звонкий стук. Стук на холостом ходу.",
    "model_version": "mock-v1",
}


def write_data(directory, data):
    (directory / "synthetic.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


@pytest.fixture
def dataset(tmp_path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    dataset = {
        "engines": [DIESEL_A, DIESEL_B, PETROL],
        "sources": [
            {
                "id": "manual-a",
                "kind": "manual",
                "title": "Синтетическое руководство первого двигателя",
                "url": "https://example.org/manual-a.pdf",
                "scope": "exact",
            },
            {
                "id": "manual-b",
                "kind": "manual",
                "title": "Синтетическое руководство второго двигателя",
                "url": "https://example.org/manual-b.pdf",
                "scope": "exact",
            },
            {
                "id": "forum",
                "kind": "forum",
                "title": "Синтетическое обсуждение",
                "url": "https://example.org/thread",
                "scope": "unknown",
            },
        ],
        "hypotheses": [
            {
                "id": "valves-a",
                "engines": [DIESEL_A],
                "fault_code": "F01",
                "cause": "Увеличенный зазор клапанов",
                "symptoms": ["звонкий стук", "стук на холостом ходу"],
                "check": "Проверить зазор щупом.",
                "evidence": [
                    {"source_id": "manual-a", "relation": "supports", "page": 33, "note": "Описание проверки."},
                    {"source_id": "forum", "relation": "context", "note": "Практическое обсуждение."},
                ],
            },
            {
                "id": "valves-b",
                "engines": [DIESEL_B],
                "fault_code": "F01",
                "cause": "Повреждение привода клапанов",
                "symptoms": ["звонкий стук", "стук на холостом ходу"],
                "check": "Осмотреть привод клапанов.",
                "evidence": [
                    {"source_id": "manual-b", "relation": "supports", "page": 173, "note": "Описание осмотра."},
                ],
            },
        ],
        "not_applicable": [
            {
                "engines": [DIESEL_A],
                "fault_code": "F12",
                "reason": "Искровое зажигание к этой конфигурации не относится.",
                "evidence": [
                    {"source_id": "manual-a", "relation": "supports", "page": 8, "note": "Тип двигателя."},
                ],
            },
        ],
        "limitations": ["Выводы являются гипотезами до очной проверки."],
    }
    write_data(data_dir, dataset)
    return data_dir, tmp_path / "research.sqlite3", dataset


@pytest.fixture
def research_db(dataset):
    data_dir, path, _ = dataset
    build_database(data_dir, path)
    return ResearchDatabase(path)


def test_ranked_hypotheses_keep_the_exact_engine(research_db):
    result = research_db.analyze(DIESEL_A, Diagnosis.model_validate(DIAGNOSIS), limit=2)
    assert result["state"] == "hypotheses"
    assert [h["cause"] for h in result["hypotheses"]] == ["Увеличенный зазор клапанов"]
    hypothesis = result["hypotheses"][0]
    assert hypothesis["basis"] == "symptoms"
    assert "звонкий стук" in hypothesis["matched_symptoms"]
    assert hypothesis["evidence"]
    other = research_db.analyze(DIESEL_B, DIAGNOSIS)
    assert [h["cause"] for h in other["hypotheses"]] == ["Повреждение привода клапанов"]
    assert research_db.analyze(PETROL, DIAGNOSIS)["state"] == "insufficient"


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"status": "normal", "anomaly_type": None, "anomaly_title": None}, "normal"),
        (
            {
                "status": "check_failed", "anomaly_type": None, "anomaly_title": None,
                "anomaly_score": None, "confidence": None, "signal_quality": "bad",
            },
            "repeat_recording",
        ),
        ({"status": "anomaly", "signal_quality": "bad"}, "repeat_recording"),
    ],
)
def test_non_diagnostic_recordings_do_not_offer_hypotheses(research_db, changes, expected):
    result = research_db.analyze(DIESEL_A, {**DIAGNOSIS, **changes})
    assert result["state"] == expected
    assert result["hypotheses"] == []


@pytest.mark.parametrize(
    ("changes", "keyword"),
    [({"signal_quality": "warning"}, "помех"), ({"confidence": 0.45}, "уверенн")],
)
def test_recording_warning_and_low_confidence_preserve_uncertainty(research_db, changes, keyword):
    result = research_db.analyze(DIESEL_A, {**DIAGNOSIS, **changes})
    assert result["state"] == "hypotheses"
    assert keyword in str(result["caveats"]).casefold()


@pytest.mark.parametrize("description", ["Нет звонкого стука.", "Звонкий стук не обнаружен."])
def test_negated_clue_does_not_count_as_a_positive_match(research_db, description):
    result = research_db.analyze(DIESEL_A, {**DIAGNOSIS, "description": description})
    for hypothesis in result["hypotheses"]:
        assert hypothesis["basis"] == "fault_code"
        assert not hypothesis["matched_symptoms"]


def test_negation_does_not_suppress_a_separate_positive_clue(research_db):
    diagnosis = {**DIAGNOSIS, "description": "Звонкий стук не обнаружен. Стук на холостом ходу."}
    result = research_db.analyze(DIESEL_A, diagnosis)
    assert result["state"] == "hypotheses"
    hypothesis = result["hypotheses"][0]
    assert hypothesis["basis"] == "symptoms"
    assert hypothesis["matched_symptoms"] == ["стук на холостом ходу"]


def test_confirmed_inapplicability_and_missing_evidence_have_distinct_states(research_db):
    result = research_db.analyze(DIESEL_A, {**DIAGNOSIS, "anomaly_type": "F12"})
    assert result["state"] == "not_applicable"
    assert result["hypotheses"] == []
    assert result["reason"] and result["evidence"]
    other_engine = research_db.analyze(DIESEL_B, {**DIAGNOSIS, "anomaly_type": "F12"})
    assert other_engine["state"] == "insufficient"


def test_unrecognized_code_violates_the_diagnosis_contract(research_db):
    with pytest.raises(ValueError, match="anomaly_type"):
        research_db.analyze(DIESEL_A, {**DIAGNOSIS, "anomaly_type": "F99"})


def test_forum_claim_cannot_replace_technical_support_or_overwrite_valid_index(dataset):
    data_dir, path, data = dataset
    build_database(data_dir, path)
    original = path.read_bytes()

    invalid = copy.deepcopy(data)
    hypothesis = invalid["hypotheses"][0]
    hypothesis["evidence"] = [
        {"source_id": "manual-a", "relation": "context", "page": 33, "note": "Только общий контекст."},
        {"source_id": "forum", "relation": "supports", "note": "Непроверенное сообщение."},
    ]
    write_data(data_dir, invalid)
    with pytest.raises(ValueError):
        build_database(data_dir, path)
    assert path.read_bytes() == original
    result = ResearchDatabase(path).analyze(DIESEL_A, DIAGNOSIS)
    assert result["state"] == "hypotheses"
    assert result["hypotheses"][0]["cause"] == "Увеличенный зазор клапанов"
