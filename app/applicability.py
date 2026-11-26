from __future__ import annotations

import re
import unicodedata


_ENGINE = re.compile(
    r"\b(ЯМЗ|ЗМЗ)[ \t]*[-‑–]?[ \t]*(\d{3,5}(?:[А-Я]{1,2}\d{0,2})?(?:\.\d{1,2})?)(?![a-zа-я0-9])",
    re.IGNORECASE,
)
_PARAGRAPH = re.compile(r"\n[ \t]*\n+")
_TABLE = re.compile(r"^\s*Таблица\b", re.IGNORECASE)
_COLUMNS = re.compile(r"\S[ \t]{3,}\S")
_SCOPE = re.compile(r"\b(?:для|на|у)\s+двигател[а-я]*\s+(?=ЯМЗ|ЗМЗ)", re.IGNORECASE)
_COLUMN_PREFIX = re.compile(r"\b(ЯМЗ|ЗМЗ)-\s*(?=[а-я]|$)", re.IGNORECASE)
_COLUMN_NUMBER = re.compile(r"(?<!\w)\d{3,5}(?:[а-я]{1,2}\d{0,2})?(?:\.\d{1,2})?(?!\w)", re.IGNORECASE)
_COLUMN_GAP = re.compile(r"[ \t]{3,}")
_EXPLICIT_HEADER = re.compile(r"^(?:для двигателя\s+)?(?:ЯМЗ|ЗМЗ)", re.IGNORECASE)
_NUMERIC_CELL = re.compile(r"[\d\s.,…°±+–‑-]+")


def _models(text: str) -> set[str]:
    return {f"{family.upper()}-{number.upper()}" for family, number in _ENGINE.findall(_normalized(text))}


def _allowed(engine: str) -> set[str]:
    return {engine, "ЯМЗ-236"} if engine == "ЯМЗ-236М2" else {engine}


def _normalized(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text).replace("\u00ad", "").split())


def _scope_models(paragraph: str) -> set[str]:
    text = _normalized(paragraph)
    if _TABLE.match(text):
        return _models(text[:180])
    match = _SCOPE.search(text)
    return _models(text[match.end():match.end() + 120]) if match else set()


def _column_models(block: str) -> set[str]:
    lines = block.splitlines()
    for header, subheader in zip(lines[:15], lines[1:16]):
        families = _COLUMN_PREFIX.findall(header)
        numbers = _COLUMN_NUMBER.findall(subheader)
        if len(families) > 1 and len(families) == len(numbers):
            return {f"{family.upper()}-{number.upper()}" for family, number in zip(families, numbers)}
    return set()


def _quotes_foreign_cell(block: str, quote: str, allowed: set[str]) -> bool:
    """Check a numeric row immediately below side-by-side full model labels."""
    lines = block.splitlines()
    for header, row in zip(lines, lines[1:]):
        labels = _COLUMN_GAP.split(header.strip())
        cells = _COLUMN_GAP.split(row.strip())
        if len(labels) < 2 or len(labels) != len(cells):
            continue
        models = [_models(label) for label in labels]
        if not all(
            len(models_in_column) == 1 and _EXPLICIT_HEADER.match(label)
            for label, models_in_column in zip(labels, models)
        ):
            continue
        if not all(_NUMERIC_CELL.fullmatch(cell) and re.search(r"\d", cell) for cell in cells):
            continue
        cells = [_normalized(cell) for cell in cells]
        shared_values = {cell for cell, models_in_column in zip(cells, models) if models_in_column & allowed}
        for cell, models_in_column in zip(cells, models):
            if not models_in_column & allowed and cell not in shared_values and (cell in quote or quote in cell):
                return True
    return False


def foreign_window(engine: str, window: str) -> bool:
    """Avoid searching a window consisting only of a foreign variant's caption or passage."""
    paragraphs = [block for block in _PARAGRAPH.split(window) if re.search(r"[а-яА-Я]{3}", block)]
    if not paragraphs:
        return False
    allowed = _allowed(engine)
    scopes = [_scope_models(block) for block in paragraphs]
    if _TABLE.match(paragraphs[0]) and scopes[0] and not scopes[0] & allowed:
        return not any(scope & allowed for scope in scopes[1:])
    return all(scope and not scope & allowed for scope in scopes)


def quote_applies(engine: str, page: str, quote: str) -> bool:
    """Check explicit model qualifiers and model-specific printed table columns."""
    quote = _normalized(quote)
    if not quote:
        return False
    blocks = [(body, _normalized(body)) for body in _PARAGRAPH.split(page) if body.strip()]
    page_text = " ".join(normalized for _, normalized in blocks)
    spans = [match.span() for match in re.finditer(re.escape(quote), page_text)]
    if not spans:
        return False
    allowed = _allowed(engine)
    quote_models = _models(quote)
    if quote_models and not quote_models & allowed:
        return False
    quote_has_value = bool(re.search(r"\d", _ENGINE.sub("", quote)))
    if quote_has_value and quote_models - allowed:
        return False

    table_models: set[str] = set()
    offset = 0
    for block, normalized in blocks:
        scope = _scope_models(block)
        column_models = _column_models(block)
        if _TABLE.match(block):
            table_models = scope or _models(block[:240])
        elif column_models:
            table_models = column_models
        start, stop = offset, offset + len(normalized)
        offset = stop + 1
        if not any(start < end and left < stop for left, end in spans):
            continue
        if scope and not scope & allowed:
            return False
        if quote_has_value and _quotes_foreign_cell(block, quote, allowed):
            return False
        if quote_has_value and table_models and (_TABLE.match(block) or _COLUMNS.search(block)):
            if not table_models & allowed or (table_models - allowed and not quote_models & allowed):
                return False

    return True
