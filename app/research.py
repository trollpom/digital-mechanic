"""Versioned troubleshooting hypotheses outside the contest RAG corpus."""

import argparse
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
import sys
from tempfile import NamedTemporaryFile
from typing import Literal
from urllib.parse import urlsplit

import httpx
from pydantic import Field, field_validator

from app.config import ROOT, RUNTIME, Settings
from app.domain import Catalog, CleanText, Diagnosis, FaultCode, Payload
from app.knowledge import MANUALS, MANUAL_BY_NAME, lexical_terms
from snowballstemmer import stemmer


DATA_DIR = ROOT / "data" / "research"
DB_PATH = RUNTIME / "diagnostic_research.sqlite3"
SCHEMA_VERSION = 2
ENGINES = {engine for manual in MANUALS for engine in manual.engines}
_WORD = re.compile(r"[а-яa-z0-9]+")
_SENTENCE_BREAK = re.compile(r"[.!?;,:\n]|\b(?:но|однако)\b")
_REQUIRED_NOTICE = "Это гипотезы для проверки. Причину подтверждает механик по результатам дефектовки."


class Source(Payload):
    id: CleanText
    kind: Literal["manual", "manufacturer", "forum"]
    title: CleanText
    url: CleanText
    scope: Literal["exact", "family", "unknown"]
    note: str = ""

    @field_validator("url")
    @classmethod
    def https_source(cls, url: str) -> str:
        parsed = urlsplit(url)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError("Источник должен иметь открытый HTTPS-адрес.")
        return url


class Evidence(Payload):
    source_id: CleanText
    relation: Literal["supports", "context"]
    page: int | None = Field(default=None, strict=True, ge=1)
    note: str = ""


class Rule(Payload):
    engines: list[CleanText] = Field(min_length=1)
    fault_code: FaultCode
    evidence: list[Evidence] = Field(min_length=1)


class Hypothesis(Rule):
    id: CleanText
    cause: CleanText
    symptoms: list[CleanText] = Field(min_length=1)
    check: CleanText


class Exclusion(Rule):
    reason: CleanText


class Bundle(Payload):
    engines: list[CleanText] = Field(min_length=1)
    sources: list[Source] = Field(min_length=1)
    hypotheses: list[Hypothesis]
    not_applicable: list[Exclusion] = Field(default_factory=list)
    limitations: list[CleanText] = Field(default_factory=list)


def _validate_rule(rule: Rule, declared_engines: set[str], sources: dict[str, Source]) -> None:
    if not set(rule.engines) <= declared_engines or len(set(rule.engines)) != len(rule.engines):
        raise ValueError("Применимость правила выходит за список двигателей набора.")
    supported = False
    for item in rule.evidence:
        source = sources.get(item.source_id)
        if source is None:
            raise ValueError(f"Не найден источник {item.source_id}.")
        if item.relation == "supports":
            if source.kind == "forum" or source.scope == "unknown":
                raise ValueError(f"{source.id}: наблюдение не может подтверждать причину.")
            supported = True
        if source.kind == "manual" and (manual := MANUAL_BY_NAME.get(source.title)):
            if item.page is None or item.page > manual.pages or not set(rule.engines) <= set(manual.engines):
                raise ValueError(f"{source.id}: страница или применимость не совпадает с руководством.")
    if not supported:
        raise ValueError("Правило требует поддержки руководством или изготовителем.")


def _load_bundles(data_dir: Path) -> tuple[list[Bundle], str]:
    files = sorted(data_dir.glob("*.json"))
    if not files:
        raise ValueError(f"В {data_dir} отсутствуют исследовательские данные.")
    digest = sha256()
    bundles = []
    for file in files:
        content = file.read_bytes()
        digest.update(file.name.encode() + b"\0" + content)
        try:
            bundle = Bundle.model_validate_json(content)
            declared = set(bundle.engines)
            if not declared <= ENGINES or len(declared) != len(bundle.engines):
                raise ValueError("Набор должен перечислять точные модели из каталога.")
            sources = {source.id: source for source in bundle.sources}
            if len(sources) != len(bundle.sources):
                raise ValueError("В наборе повторяется идентификатор источника.")
            for rule in [*bundle.hypotheses, *bundle.not_applicable]:
                _validate_rule(rule, declared, sources)
            bundles.append(bundle)
        except ValueError as exc:
            raise ValueError(f"{file.name}: {exc}") from exc
    return bundles, digest.hexdigest()


def build_database(data_dir: Path, destination: Path) -> dict:
    """Validate a snapshot before atomically replacing a previous database."""
    bundles, digest = _load_bundles(Path(data_dir))
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=destination.parent, delete=False) as temporary:
        temporary_path = Path(temporary.name)
    try:
        with closing(sqlite3.connect(temporary_path)) as db, db:
            db.executescript("""
                PRAGMA foreign_keys = ON;
                CREATE TABLE metadata (data_sha256 TEXT NOT NULL);
                CREATE TABLE engines (model TEXT PRIMARY KEY);
                CREATE TABLE sources (
                    id TEXT PRIMARY KEY, kind TEXT NOT NULL, title TEXT NOT NULL,
                    url TEXT NOT NULL, scope TEXT NOT NULL, note TEXT NOT NULL
                );
                CREATE TABLE source_engines (
                    source_id TEXT REFERENCES sources(id), engine TEXT REFERENCES engines(model),
                    PRIMARY KEY (source_id, engine)
                );
                CREATE TABLE rules (
                    id TEXT PRIMARY KEY, fault_code TEXT NOT NULL, cause TEXT NOT NULL,
                    symptoms TEXT NOT NULL, next_check TEXT NOT NULL, excluded INTEGER NOT NULL
                );
                CREATE TABLE applicability (
                    engine TEXT REFERENCES engines(model), rule_id TEXT REFERENCES rules(id),
                    PRIMARY KEY (engine, rule_id)
                );
                CREATE TABLE evidence (
                    rule_id TEXT REFERENCES rules(id), source_id TEXT REFERENCES sources(id),
                    relation TEXT NOT NULL, page INTEGER, note TEXT NOT NULL
                );
                CREATE TABLE limitations (engine TEXT REFERENCES engines(model), note TEXT NOT NULL);
            """)
            db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            db.execute("INSERT INTO metadata VALUES (?)", (digest,))
            for bundle in bundles:
                db.executemany("INSERT INTO engines VALUES (?)", [(engine,) for engine in bundle.engines])
                db.executemany("INSERT INTO sources VALUES (?,?,?,?,?,?)", [
                    (source.id, source.kind, source.title, source.url, source.scope, source.note)
                    for source in bundle.sources
                ])
                db.executemany("INSERT INTO source_engines VALUES (?,?)", [
                    (source.id, engine) for source in bundle.sources for engine in bundle.engines
                ])
                rules = [(hypothesis.id, hypothesis.cause, hypothesis.symptoms, hypothesis.check, 0, hypothesis)
                         for hypothesis in bundle.hypotheses]
                rules += [(f"excluded:{bundle.engines[0]}:{index}", item.reason, [], "", 1, item)
                          for index, item in enumerate(bundle.not_applicable)]
                for id_, cause, symptoms, check, excluded, rule in rules:
                    db.execute("INSERT INTO rules VALUES (?,?,?,?,?,?)", (
                        id_, rule.fault_code, cause, json.dumps(symptoms, ensure_ascii=False), check, excluded,
                    ))
                    db.executemany("INSERT INTO applicability VALUES (?,?)", [(engine, id_) for engine in rule.engines])
                    db.executemany("INSERT INTO evidence VALUES (?,?,?,?,?)", [
                        (id_, item.source_id, item.relation, item.page, item.note)
                        for item in rule.evidence
                    ])
                db.executemany("INSERT INTO limitations VALUES (?,?)", [
                    (engine, note) for engine in bundle.engines for note in bundle.limitations
                ])
            conflict = db.execute("""
                SELECT engine, fault_code FROM applicability JOIN rules ON rules.id = rule_id
                GROUP BY engine, fault_code
                HAVING SUM(excluded) > 0 AND (SUM(excluded) < COUNT(*) OR SUM(excluded) > 1)
                LIMIT 1
            """).fetchone()
            if conflict:
                raise ValueError(f"Противоречивые правила применимости для {conflict[0]} / {conflict[1]}.")
            result = {
                "engines": db.execute("SELECT COUNT(*) FROM engines").fetchone()[0],
                "sources": db.execute("SELECT COUNT(*) FROM sources").fetchone()[0],
                "hypotheses": db.execute("SELECT COUNT(*) FROM rules WHERE excluded = 0").fetchone()[0],
                "exclusions": db.execute("SELECT COUNT(*) FROM applicability JOIN rules ON rules.id = rule_id WHERE excluded = 1").fetchone()[0],
                "data_sha256": digest,
            }
        temporary_path.replace(destination)
    except sqlite3.IntegrityError as exc:
        raise ValueError("Повторяются модели или идентификаторы правил либо источников.") from exc
    finally:
        temporary_path.unlink(missing_ok=True)
    return result


def _stem_tokens(text: str, russian) -> list[str]:
    return russian.stemWords(_WORD.findall(text.lower().replace("ё", "е")))


def _matching_symptoms(description: str, symptoms: list[str]) -> list[tuple[str, int]]:
    russian = stemmer("russian")
    parts = [_stem_tokens(part, russian) for part in _SENTENCE_BREAK.split(description.lower())]
    negatives = set(_stem_tokens("нет без не отсутствует никаких", russian))
    following_negatives = set(_stem_tokens("нет отсутствует", russian))
    absent_verbs = set(_stem_tokens(
        "обнаружен обнаружено обнаружили наблюдается замечено слышен проявляется зафиксирован", russian,
    ))

    def is_negative(part: list[str], start: int, end: int) -> bool:
        if negatives.intersection(part[max(0, start - 4):start]):
            return True
        following = part[end:end + 2]
        return bool(following and (
            following[0] in following_negatives
            or (len(following) == 2 and following[0] == "не" and following[1] in absent_verbs)
        ))

    matches = []
    for symptom in symptoms:
        words = _stem_tokens(symptom, russian)
        if not words:
            continue
        if any(
            part[start:start + len(words)] == words
            and not is_negative(part, start, start + len(words))
            for part in parts
            for start in range(len(part) - len(words) + 1)
        ):
            matches.append((symptom, len(words)))
    return matches


class ResearchDatabase:
    def __init__(self, path: Path = DB_PATH):
        self.path = Path(path)

    def _connection(self):
        connection = sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True)
        connection.row_factory = sqlite3.Row
        return connection

    @property
    def ready(self) -> bool:
        try:
            self.summary()
            return True
        except (OSError, sqlite3.Error, ValueError):
            return False

    def summary(self) -> dict:
        with closing(self._connection()) as db:
            if db.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION:
                raise ValueError("Неподдерживаемая версия исследовательской базы.")
            return {
                "ready": True,
                "engines": db.execute("SELECT COUNT(*) FROM engines").fetchone()[0],
                "hypotheses": db.execute("SELECT COUNT(*) FROM rules WHERE excluded = 0").fetchone()[0],
                "sources": db.execute("SELECT COUNT(*) FROM sources").fetchone()[0],
                "forum_sources": db.execute("SELECT COUNT(*) FROM sources WHERE kind = 'forum'").fetchone()[0],
                "data_sha256": db.execute("SELECT data_sha256 FROM metadata").fetchone()[0],
            }

    def search(self, engine_model: str, query: str, limit: int = 6) -> dict:
        if not 1 <= limit <= 10 or not 1 <= len(query.strip()) <= 2000:
            raise ValueError("Укажите поисковый запрос до 2000 знаков и лимит от 1 до 10.")
        terms = set(lexical_terms(query)) - set(lexical_terms(engine_model))
        result = {
            "state": "search", "engine_model": engine_model, "query": query,
            "hypotheses": [], "sources": [], "caveats": [_REQUIRED_NOTICE],
        }
        with closing(self._connection()) as db:
            if db.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION:
                raise ValueError("Неподдерживаемая версия исследовательской базы.")
            result["limitations"] = [row[0] for row in db.execute(
                "SELECT note FROM limitations WHERE engine = ?", (engine_model,),
            )]
            rows = db.execute("""
                SELECT rules.* FROM applicability JOIN rules ON rules.id = rule_id
                WHERE engine = ? AND excluded = 0 ORDER BY rules.id
            """, (engine_model,)).fetchall()
            ranked = []
            for row in rows:
                evidence = self._evidence(db, row["id"])
                cause_terms = set(lexical_terms(row["cause"]))
                symptom_terms = set(lexical_terms(" ".join(json.loads(row["symptoms"]))))
                other_terms = set(lexical_terms(row["next_check"] + " " + " ".join(
                    item["note"] for item in evidence
                )))
                weight = (4 * len(terms & cause_terms) + 2 * len(terms & symptom_terms)
                          + len(terms & other_terms))
                if weight:
                    ranked.append((weight, row, evidence))
            ranked.sort(key=lambda item: (-item[0], item[1]["id"]))
            result["hypotheses"] = [{
                "id": row["id"], "fault_code": row["fault_code"], "cause": row["cause"],
                "check": row["next_check"], "basis": "query", "matched_symptoms": [],
                "evidence": evidence,
            } for _, row, evidence in ranked[:limit]]
            linked = {item["source_id"] for hypothesis in result["hypotheses"] for item in hypothesis["evidence"]}
            source_rows = db.execute("""
                SELECT sources.* FROM sources JOIN source_engines ON sources.id = source_id
                WHERE engine = ? ORDER BY sources.id
            """, (engine_model,)).fetchall()
            ranked_sources = []
            for row in source_rows:
                weight = len(terms & set(lexical_terms(row["title"] + " " + row["note"])))
                if weight or row["id"] in linked:
                    ranked_sources.append((weight, dict(row)))
            ranked_sources.sort(key=lambda item: (-item[0], item[1]["id"]))
            result["sources"] = [{
                **source, "source_id": source["id"],
            } for _, source in ranked_sources[:8]]
        if not result["hypotheses"] and not result["sources"]:
            result["reason"] = "В сохранённых карточках этого двигателя совпадений нет. Уточните признаки или обратитесь к профессиональной дефектовке."
        return result

    @staticmethod
    def _evidence(db: sqlite3.Connection, rule_id: str) -> list[dict]:
        items = [dict(row) for row in db.execute("""
            SELECT sources.id AS source_id, kind, title, url, scope, sources.note AS source_note,
                   relation, page, evidence.note
            FROM evidence JOIN sources ON sources.id = source_id
            WHERE rule_id = ?
            ORDER BY relation DESC, evidence.rowid
        """, (rule_id,))]
        for item in items:
            manual = MANUAL_BY_NAME.get(item["title"])
            if manual and item["page"] is not None:
                item["url"] = f"/api/manuals/{manual.slug}#page={item['page']}"
        return items

    def analyze(self, engine_model: str, diagnosis: dict | Diagnosis, limit: int = 3) -> dict:
        diagnosis = Diagnosis.model_validate(diagnosis)
        if not 1 <= limit <= 10:
            raise ValueError("Лимит гипотез должен быть от 1 до 10.")
        result = {
            "state": "insufficient", "engine_model": engine_model,
            "vehicle_id": diagnosis.vehicle_id, "session_id": diagnosis.session_id,
            "fault_code": diagnosis.anomaly_type, "signal_quality": diagnosis.signal_quality,
            "confidence": diagnosis.confidence, "hypotheses": [], "caveats": [],
        }
        if diagnosis.status == "check_failed" or diagnosis.signal_quality == "bad":
            return {**result, "state": "repeat_recording", "fault_code": None,
                    "reason": "Запись непригодна для анализа. Повторите запись."}
        if diagnosis.status == "normal":
            return {**result, "state": "normal",
                    "reason": "По этой записи значимых отклонений не обнаружено."}
        caveats = result["caveats"]
        caveats.append(_REQUIRED_NOTICE)
        if diagnosis.signal_quality == "warning":
            caveats.append("В записи есть помехи. Для проверки гипотез повторите запись.")
        if diagnosis.confidence is not None and diagnosis.confidence < 0.60:
            caveats.append("Уверенность модели снижена.")

        with closing(self._connection()) as db:
            if db.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION:
                raise ValueError("Неподдерживаемая версия исследовательской базы.")
            rules = db.execute("""
                SELECT rules.* FROM applicability JOIN rules ON rules.id = rule_id
                WHERE engine = ? AND fault_code = ? ORDER BY rules.id
            """, (engine_model, diagnosis.anomaly_type)).fetchall()
            if not rules:
                return {**result, "reason": "По этой модели и коду нет подтверждённой гипотезы в базе."}
            if rules[0]["excluded"]:
                return {**result, "state": "not_applicable", "reason": rules[0]["cause"],
                        "evidence": self._evidence(db, rules[0]["id"])}
            ranked = []
            for row in rules:
                matches = _matching_symptoms(diagnosis.description, json.loads(row["symptoms"]))
                rank = (max((length for _, length in matches), default=0), len(matches))
                ranked.append((rank, row, [symptom for symptom, _ in matches]))
            ranked.sort(key=lambda item: (-item[0][0], -item[0][1], item[1]["id"]))
            result["hypotheses"] = [{
                "id": row["id"], "cause": row["cause"], "check": row["next_check"],
                "basis": "symptoms" if matches else "fault_code",
                "matched_symptoms": matches, "evidence": self._evidence(db, row["id"]),
            } for _, row, matches in ranked[:limit]]
        return {**result, "state": "hypotheses"}


def _from_mock(vehicle_id: str, session_id: str) -> tuple[str, Diagnosis]:
    settings = Settings.from_env()
    catalog = Catalog(settings.vehicles_path, settings.fault_types_path)
    if (vehicle_id, session_id) not in catalog.pairs:
        raise ValueError("Пара машины и проверки отсутствует в каталоге.")
    response = httpx.post(
        f"{settings.mock_ml_url}/diagnose",
        json={"vehicle_id": vehicle_id, "session_id": session_id},
        timeout=settings.mock_timeout,
    )
    response.raise_for_status()
    diagnosis = Diagnosis.model_validate_json(response.content)
    if (diagnosis.vehicle_id, diagnosis.session_id) != (vehicle_id, session_id):
        raise ValueError("Mock ML вернул результат другой проверки.")
    if diagnosis.anomaly_type and catalog.faults.get(diagnosis.anomaly_type) != diagnosis.anomaly_title:
        raise ValueError("Код и название отклонения не совпадают со справочником заказчика.")
    return catalog.by_id[vehicle_id]["engine_model"], diagnosis


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("build", help="построить SQLite из проверенных карточек")
    build.add_argument("--data-dir", type=Path, default=DATA_DIR)
    build.add_argument("--db", type=Path, default=DB_PATH)
    build.add_argument("--if-needed", action="store_true")
    analyze = commands.add_parser("analyze", help="сопоставить результат ML с гипотезами")
    analyze.add_argument("--db", type=Path, default=DB_PATH)
    source = analyze.add_mutually_exclusive_group(required=True)
    source.add_argument("--ml-json", help="путь к JSON ответа ML либо '-' для stdin")
    source.add_argument("--vehicle-id", help="идентификатор машины из каталога")
    analyze.add_argument("--session-id")
    analyze.add_argument("--engine", choices=sorted(ENGINES))
    analyze.add_argument("--limit", type=int, default=3)
    args = parser.parse_args()

    try:
        if args.command == "build":
            database = ResearchDatabase(args.db)
            _, digest = _load_bundles(args.data_dir)
            result = (database.summary() if args.if_needed and database.ready
                      and database.summary()["data_sha256"] == digest
                      else build_database(args.data_dir, args.db))
        elif args.ml_json:
            if not args.engine or args.session_id:
                analyze.error("--ml-json требует --engine и используется без --session-id")
            content = sys.stdin.read() if args.ml_json == "-" else Path(args.ml_json).read_text(encoding="utf-8")
            diagnosis = Diagnosis.model_validate_json(content)
            result = ResearchDatabase(args.db).analyze(args.engine, diagnosis, args.limit)
        else:
            if not args.session_id or args.engine:
                analyze.error("--vehicle-id требует --session-id и определяет двигатель по каталогу")
            engine, diagnosis = _from_mock(args.vehicle_id, args.session_id)
            result = ResearchDatabase(args.db).analyze(engine, diagnosis, args.limit)
    except (OSError, sqlite3.Error, httpx.HTTPError, ValueError) as exc:
        parser.exit(1, f"Исследовательская база. {exc}\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
