from __future__ import annotations

import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import TypedDict

import snowballstemmer

from app.applicability import foreign_window, quote_applies


INDEX_VERSION = 2


@dataclass(frozen=True)
class Manual:
    slug: str
    name: str
    filename: str
    engines: tuple[str, ...]
    pages: int
    sha256: str


MANUALS = (
    Manual(
        "yamz-236-re",
        "236-3902150-Б РЭ",
        "ЯМЗ_236_руководство по эксплуатации.pdf",
        ("ЯМЗ-236М2",),
        172,
        "4268a9519e02a668a826fe6d154de0360f6767015868ca2de7410ba570d73dd1",
    ),
    Manual(
        "yamz-236-rk",
        "236.01.01 РК",
        "ЯМЗ_236_руководство по РЕМОНТУ.pdf",
        ("ЯМЗ-236М2",),
        287,
        "231e067ea9d220dec0ab7629bf19fbbf59d29e01d81e9f3bf5b0b1dee76a141b",
    ),
    Manual(
        "yamz-536-re",
        "536.3902150 РЭ",
        "yamz-536_re_2016.pdf",
        ("ЯМЗ-536",),
        285,
        "402bc070b9f63d9aab3058e44e8418fcfaf5b9198f7a22a4cc93d9bbef94a7c3",
    ),
    Manual(
        "yamz-536-rk",
        "536.01.02 РК",
        "yamz-536_rk_2013.pdf",
        ("ЯМЗ-536",),
        603,
        "9b8b920c6757ee2492d97d0d29159507219997ba05678d835d778ba25e402828",
    ),
    Manual(
        "zmz-5234-rk",
        "Двигатели ЗМЗ-5234.10 со сцеплением. Руководство по ремонту",
        "zmz-5234_rk_2025.pdf",
        ("ЗМЗ-5234.10",),
        158,
        "1abd24d9c7f81167a895bec4372bc439e85995aa6207349d8b6e8edb4eac9c09",
    ),
    Manual(
        "zmz-409-rk",
        "Руководство по эксплуатации, техническому обслуживанию и ремонту",
        "zmz-40904-40905_rk_2025.pdf",
        ("ЗМЗ-40904.10", "ЗМЗ-40905.10"),
        238,
        "99cf64334c578d668ce67bc4c9a1d7b0bb1e9c59ddac982b6061ea18533a7147",
    ),
)
MANUAL_BY_NAME = {manual.name: manual for manual in MANUALS}
MANUAL_BY_SLUG = {manual.slug: manual for manual in MANUALS}

_WORD = re.compile(r"[a-zа-я]+[0-9]*|[0-9]+[a-zа-я]+", re.IGNORECASE)
_WORD_WRAP = re.compile(r"(?<=[а-я])[-\u00ad][ \t]*\n[ \t]*(?=[а-я])", re.IGNORECASE)
_FAULT_CODE = re.compile(r"f[0-9]{2}")
_STOP = frozenset(
    "автомобиль агент безопасно вашем вижу возможно вопрос где дать делать двигатель "
    "двигателя двигателе данный для его если есть еще или как какая какие какой каком "
    "когда который ли мне можно мой машина машины нашей наш нашел него нет нужно "
    "объясни ожидается описать ответ отчет почему по пожалуйста полученный "
    "покажи порядок после при результат руководство страницы сразу "
    "согласно сказать случай сначала сколько такой этот это тому этого что чтобы "
    "этой эти является your the and for with from does how what when where".split()
)

# Match alternative names of the same unit. Keep these terms out of quotations.
_CONCEPTS = (
    ("темагазораспределения", r"\bгрм\b|газораспределени\w*|газораспределительн\w*"),
    ("темаклапанныхзазоров", r"клапанн\w*\s+механизм|зазор\w*[^.\n]{0,40}клапан|теплов\w*\s+зазор\w*|коромысл"),
    ("темакоренныхопор", r"коренн\w*\s+(?:подшипник|опор)"),
    ("тематопливонасоса", r"\bтнвд\b|топливн\w*\s+насос\w*\s+высок\w*\s+давлен"),
    ("тематурбонаддува", r"турбокомпрессор|турбонаддув|нагнетани\w*\s+воздух"),
    ("темаусилителяруля", r"\bгур\b|гидроусилител"),
    ("темарециркуляции", r"\b(?:egr|рог)\b|рециркуляц\w*\s+отработавш\w*"),
    ("темаохлаждающейжидкости", r"\bож\b|охлаждающ\w*\s+жидкост|антифриз|тосол"),
    ("темадавлениямасла", r"давлени\w*[^.\n]{0,25}масл|маслян\w*\s+голодани"),
    ("темакоробкипередач", r"\bкпп\b|коробк\w*\s+(?:переключения\s+)?передач"),
    ("темаременногопривода", r"рем[её]нн\w*\s+привод|приводн\w*\s+ремен|натяжени\w*\s+ремн"),
    ("темакарбюратора", r"карбюратор"),
    ("темацепногопривода", r"гидронатяжител|цепн\w*\s+привод|цеп[ьи]\s+(?:грм|газораспредел)|натяжител\w*\s+цеп[ьи]"),
)
_CONCEPTS = {term: re.compile(pattern) for term, pattern in _CONCEPTS}
_SPECIFIC_COMPONENTS = {"темакарбюратора", "темацепногопривода"}
_QUERY_ALIASES = (
    ((r"\bзазор\w*", r"\bна\s+выпуске\b"),
     "тепловой зазор выпускного клапана регулировка холодный двигатель после остановки"),
    ((r"\bпоплав\w*", r"\b(?:протека\w*|теч\w*|пропуска\w*)"),
     "проверка герметичности поплавка"),
    ((r"\b(?:поменять|сменить|замена|заменить|менять)\b", r"\bфильтр\w*", r"\bтоплив\w*"),
     "замена сменных фильтров для топлива отвернуть навернуть"),
)


class Fragment(TypedDict):
    id: str
    manual: str
    pdf_page: int
    url: str
    text: str
    ocr: bool


class KnowledgeUnavailable(RuntimeError):
    """The PDF index could not be opened for retrieval."""


def lexical_terms(text: str) -> list[str]:
    normalized = _WORD_WRAP.sub("", text.casefold().replace("ё", "е")).replace("\u00ad", "")
    words = [
        word for word in _WORD.findall(normalized)
        if len(word) >= 3 and word not in _STOP and not _FAULT_CODE.fullmatch(word)
    ]
    terms = snowballstemmer.stemmer("russian").stemWords(words)
    terms.extend(term for term, pattern in _CONCEPTS.items() if pattern.search(normalized))
    return terms


class KnowledgeBase:
    def __init__(self, index_path: Path, manuals_dir: Path):
        self.index_path = Path(index_path)
        self.manuals_dir = Path(manuals_dir)

    def _open(self) -> sqlite3.Connection:
        return sqlite3.connect(self.index_path.resolve().as_uri() + "?mode=ro", uri=True)

    @property
    def ready(self) -> bool:
        try:
            with closing(self._open()) as db:
                version = db.execute("PRAGMA user_version").fetchone()[0]
                catalog = set(db.execute("SELECT slug, pages, sha256 FROM manuals"))
                searchable = db.execute("SELECT rowid FROM lexical_index LIMIT 1").fetchone()
            expected = {(manual.slug, manual.pages, manual.sha256) for manual in MANUALS}
            return (
                version == INDEX_VERSION
                and catalog == expected
                and searchable is not None
                and all(self.resolve_manual(manual.slug) for manual in MANUALS)
            )
        except (OSError, sqlite3.Error):
            return False

    def is_evidence_applicable(self, engine_model: str, fragment_id: str, quote: str) -> bool:
        try:
            with closing(self._open()) as db:
                source = db.execute(
                    """
                    SELECT f.slug, f.body, p.body FROM fragments AS f JOIN pages AS p
                    ON p.slug = f.slug AND p.pdf_page = f.pdf_page WHERE f.id = ?
                    """,
                    (fragment_id,),
                ).fetchone()
        except (OSError, sqlite3.Error):
            return False
        if source is None:
            return False
        slug, fragment, page = source
        return (
            engine_model in MANUAL_BY_SLUG[slug].engines
            and quote_applies(engine_model, fragment, quote)
            and quote_applies(engine_model, page, quote)
        )

    def resolve_manual(self, manual: str) -> Path | None:
        entry = MANUAL_BY_NAME.get(manual) or MANUAL_BY_SLUG.get(manual)
        if entry is None:
            return None
        path = self.manuals_dir / entry.filename
        return path if path.is_file() else None

    def reference_url(self, manual: str, pdf_page: int) -> str:
        entry = MANUAL_BY_NAME[manual]
        return f"/api/manuals/{entry.slug}#page={pdf_page}"

    def validate_reference(self, engine_model: str, manual: str, pdf_page: int) -> bool:
        entry = MANUAL_BY_NAME.get(manual)
        if entry is None or engine_model not in entry.engines or type(pdf_page) is not int:
            return False
        if not 1 <= pdf_page <= entry.pages or self.resolve_manual(manual) is None:
            return False
        try:
            with closing(self._open()) as db:
                return db.execute(
                    "SELECT 1 FROM fragments WHERE slug = ? AND pdf_page = ? LIMIT 1",
                    (entry.slug, pdf_page),
                ).fetchone() is not None
        except (OSError, sqlite3.Error):
            return False

    def fragment(self, engine_model: str, fragment_id: str) -> Fragment | None:
        """Load an audited procedure fragment, with the same engine boundary as search."""
        try:
            with closing(self._open()) as db:
                row = db.execute("SELECT slug, pdf_page, body FROM fragments WHERE id = ?", (fragment_id,)).fetchone()
        except (OSError, sqlite3.Error) as error:
            raise KnowledgeUnavailable("Индекс руководств недоступен") from error
        if row is None or engine_model not in MANUAL_BY_SLUG[row[0]].engines:
            return None
        manual = MANUAL_BY_SLUG[row[0]].name
        return {"id": fragment_id, "manual": manual, "pdf_page": row[1], "text": row[2], "url": self.reference_url(manual, row[1]), "ocr": False}

    def search(self, engine_model: str, query: str, limit: int = 8) -> list[Fragment]:
        manuals = [entry for entry in MANUALS if engine_model in entry.engines]
        query = query[:2000]
        aliases = [
            alias for markers, alias in _QUERY_ALIASES
            if all(re.search(marker, query, re.IGNORECASE) for marker in markers)
        ]
        terms = list(dict.fromkeys(lexical_terms(" ".join([query, *aliases]))))[:32]
        if not manuals or not terms or limit < 1:
            return []

        query_expression = " OR ".join(f'"{term}"' for term in terms)
        placeholders = ", ".join("?" for _ in manuals)
        parameters = (query_expression, *(entry.slug for entry in manuals), 120)
        sql = f"""
            SELECT f.id, f.slug, f.pdf_page, f.body, lexical_index.terms, bm25(lexical_index)
            FROM lexical_index
            JOIN fragments AS f ON f.rowid = lexical_index.rowid
            WHERE lexical_index MATCH ? AND f.slug IN ({placeholders})
            ORDER BY bm25(lexical_index), f.rowid
            LIMIT ?
        """
        try:
            with closing(self._open()) as db:
                candidates = db.execute(sql, parameters).fetchall()
        except (OSError, sqlite3.Error) as exc:
            raise KnowledgeUnavailable("Индекс руководств недоступен") from exc

        query_terms = set(terms)
        concept_terms = _CONCEPTS.keys() & query_terms
        component_terms = concept_terms & _SPECIFIC_COMPONENTS
        ranked = []
        for fragment_id, slug, page, body, indexed_terms, bm25 in candidates:
            matches = query_terms.intersection(indexed_terms.split())
            concepts = matches & concept_terms
            if component_terms and not matches & component_terms:
                continue
            if len(matches) < min(2, len(query_terms)) and not concepts:
                continue
            if foreign_window(engine_model, body):
                continue
            lead = " ".join(body[:1200].casefold().split())[:420]
            lead_matches = sum(bool(_CONCEPTS[term].search(lead)) for term in concepts)
            score = -bm25 * (1 + 0.16 * len(matches) + 0.7 * len(concepts) + 1.2 * lead_matches)
            ranked.append((score, len(matches), fragment_id, slug, page, body))
        ranked.sort(key=lambda hit: (-hit[0], -hit[1], hit[2]))

        # Spread the shortlist across pages before returning additional windows.
        first_by_page = {}
        for hit in ranked:
            key = (hit[3], hit[4])
            first_by_page.setdefault(key, hit)
        unique_pages = list(first_by_page.values())
        selected = unique_pages[:max(4, limit - 2)]
        selected_ids = {hit[2] for hit in selected}
        selected.extend(hit for hit in ranked if hit[2] not in selected_ids)

        return [
            {
                "id": fragment_id,
                "manual": MANUAL_BY_SLUG[slug].name,
                "pdf_page": page,
                "url": self.reference_url(MANUAL_BY_SLUG[slug].name, page),
                "text": body,
                "ocr": False,
            }
            for _, _, fragment_id, slug, page, body in selected[:min(limit, 24)]
        ]
