"""Run the 24-case retrieval and evidence benchmark against the organizer's PDFs."""

from dataclasses import dataclass

from app.config import Settings
from app.knowledge import KnowledgeBase, MANUAL_BY_SLUG


@dataclass(frozen=True)
class Evidence:
    manual: str
    page: int
    excerpts: tuple[str, ...]


@dataclass(frozen=True)
class SupportedCase:
    name: str
    engine: str
    question: str
    expected: tuple[Evidence, ...]


SUPPORTED = (
    SupportedCase("236.1", "ЯМЗ-236М2", "Чем затягивать вертикальные и горизонтальные болты крышек коренных?",
                  (Evidence("yamz-236-re", 68, ("430-470", "100-120")),)),
    SupportedCase("236.2", "ЯМЗ-236М2", "Какой щуп должен проходить между клапаном и коромыслом после настройки?",
                  (Evidence("yamz-236-re", 33, ("0,25 - 0,30 мм",)),)),
    SupportedCase("236.3", "ЯМЗ-236М2", "Как замерить уровень масла щупом сразу после остановки?",
                  (Evidence("yamz-236-re", 34, ("через пять минут после остановки",)),)),
    SupportedCase("236.4", "ЯМЗ-236М2", "Как подтянуть ремни генератора?",
                  (Evidence("yamz-236-re", 30, ("регулировать перемещением генератора",)),)),
    SupportedCase("536.1", "ЯМЗ-536", "Какой предварительный момент и угол доворота крепежа крышек коренных подшипников?",
                  (Evidence("yamz-536-rk", 320, ("135±15 Н м", "120±2")),)),
    SupportedCase("536.2", "ЯМЗ-536", "Когда можно измерять зазор и какой должен быть на выпуске?",
                  (Evidence("yamz-536-re", 173, ("не ранее, чем через один час", "0,40 – 0,50 мм")),)),
    SupportedCase("536.3", "ЯМЗ-536", "Как щупом отрегулировать зазор клапанов первого цилиндра?",
                  (Evidence("yamz-536-re", 175, ("ослабить контргайку 3",)),)),
    SupportedCase("536.4", "ЯМЗ-536", "Как поменять сменные фильтры тонкой очистки топлива?",
                  (Evidence("yamz-536-re", 169, ("Отвернуть сменные фильтры для топлива",)),)),
    SupportedCase("5234.1", "ЗМЗ-5234.10", "С каким моментом протягивают гайки крышек коренных опор?",
                  (Evidence("zmz-5234-rk", 137, ("98…107,8",)),)),
    SupportedCase("5234.2", "ЗМЗ-5234.10", "Каким должен быть промежуток между электродами свечек?",
                  (Evidence("zmz-5234-rk", 65, ("0,85…1,0 мм",)), Evidence("zmz-5234-rk", 158, ("0,85…1,00",)))),
    SupportedCase("5234.3", "ЗМЗ-5234.10", "Как проверить, не протекает ли поплавок карбюратора?",
                  (Evidence("zmz-5234-rk", 40, ("температурой не ниже 80 °С",)),)),
    SupportedCase("5234.4", "ЗМЗ-5234.10", "Как проверить и отрегулировать зазор на свечах?",
                  (Evidence("zmz-5234-rk", 65, ("бать только боковой электрод",)),)),
    SupportedCase("409.1", "ЗМЗ-40904.10", "Каким усилием затянуть болты крышек коренных опор?",
                  (Evidence("zmz-409-rk", 230, ("98…107,9",)),)),
    SupportedCase("409.2", "ЗМЗ-40905.10", "Какой должен быть зазор у свечи между электродами?",
                  (Evidence("zmz-409-rk", 25, ("0,70…0,85 мм",)), Evidence("zmz-409-rk", 77, ("0,70…0,85 мм",)))),
    SupportedCase("409.3", "ЗМЗ-40904.10", "Как правильно поставить гидронатяжитель на двигатель?",
                  (Evidence("zmz-409-rk", 146, ("но не нажимать на гидронатяжитель",)),)),
    SupportedCase("409.4", "ЗМЗ-40905.10", "Как отличить низкое давление масла от сбоя датчика с помощью манометра?",
                  (Evidence("zmz-409-rk", 111, ("провод от датчика", "контрольный манометр")),)),
)

MISSING = (
    ("236.5", "ЯМЗ-236М2", "Как заменить гидронатяжитель цепи ГРМ?"),
    ("536.5", "ЯМЗ-536", "Как отрегулировать поплавок карбюратора?"),
    ("5234.5", "ЗМЗ-5234.10", "Как правильно заменить гидронатяжитель цепи ГРМ?"),
    ("409.5", "ЗМЗ-40905.10", "Как отрегулировать поплавок карбюратора?"),
)

FOREIGN = (
    ("236.6", "ЯМЗ-236М2", "yamz-236-re:34:1", "1–5–4–2–6–3–7–8"),
    ("536.6", "ЯМЗ-536", "zmz-409-rk:230:1", "98…107,9"),
    ("5234.6", "ЗМЗ-5234.10", "zmz-409-rk:77:1", "0,70…0,85 мм"),
    ("409.6", "ЗМЗ-40904.10", "zmz-5234-rk:65:1", "0,85…1,0 мм"),
)


def ranks(knowledge: KnowledgeBase, case: SupportedCase, limit: int) -> tuple[list[int], list[int]]:
    pages = []
    applicable = []
    for rank, hit in enumerate(knowledge.search(case.engine, case.question, limit=limit), 1):
        if not knowledge.validate_reference(case.engine, hit["manual"], hit["pdf_page"]):
            raise ValueError(f"{case.name}: неподходящая ссылка {hit['id']}")
        for expected in case.expected:
            if (hit["manual"], hit["pdf_page"]) != (MANUAL_BY_SLUG[expected.manual].name, expected.page):
                continue
            pages.append(rank)
            if all(knowledge.is_evidence_applicable(case.engine, hit["id"], quote) for quote in expected.excerpts):
                applicable.append(rank)
    return pages, applicable


def main() -> None:
    settings = Settings.from_env()
    knowledge = KnowledgeBase(settings.index_path, settings.manuals_dir)
    if not knowledge.ready:
        raise SystemExit("Индекс не готов. Выполните python -m app.ingest.")

    retrieved = 0
    applicable = 0
    first_six = 0
    failures = []
    for case in SUPPORTED:
        ranked, certified = ranks(knowledge, case, 8)
        _, agent_certified = ranks(knowledge, case, 6)
        retrieved += bool(ranked)
        applicable += bool(certified)
        first_six += bool(agent_certified)
        print(f"{case.name:7} страница {min(ranked, default='—')!s:>2}  выдержки {min(certified, default='—')!s:>2}")

    for name, engine, question in MISSING:
        if references := knowledge.search(engine, question, limit=8):
            failures.append(f"{name}: есть нерелевантные результаты ({references[0]['id']})")
    for name, engine, fragment, quote in FOREIGN:
        if knowledge.is_evidence_applicable(engine, fragment, quote):
            failures.append(f"{name}: пропущена выдержка из чужого двигателя ({fragment})")
    if not knowledge.is_evidence_applicable("ЯМЗ-236М2", "yamz-236-re:34:1", "1–4–2–5–3–6"):
        failures.append("236.6: после проверки чужой колонки исчезла допустимая колонка")

    print(f"Эталонная страница top-8: {retrieved}/16. Применимые выдержки top-8: {applicable}/16, top-6: {first_six}/16.")
    print(f"Проверки границ и применимости: {len(failures)} ошибок.")
    for failure in failures:
        print(failure)
    if failures or retrieved < 15 or applicable < 15:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
