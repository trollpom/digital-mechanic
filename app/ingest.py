from __future__ import annotations

import argparse
import hashlib
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
from collections import Counter
from contextlib import closing
from pathlib import Path

from app.config import Settings
from app.knowledge import INDEX_VERSION, MANUALS, KnowledgeBase, Manual, lexical_terms


_CYRILLIC = re.compile(r"[а-яё]", re.IGNORECASE)
_WINDOW_SIZE = 1400
_WINDOW_OVERLAP = 3

_SCHEMA = """
CREATE TABLE manuals (
    slug TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    filename TEXT NOT NULL,
    pages INTEGER NOT NULL CHECK (pages > 0),
    sha256 TEXT NOT NULL
);
CREATE TABLE pages (
    slug TEXT NOT NULL REFERENCES manuals(slug),
    pdf_page INTEGER NOT NULL CHECK (pdf_page > 0),
    body TEXT NOT NULL,
    needs_review INTEGER NOT NULL CHECK (needs_review IN (0, 1)),
    ocr_review_text TEXT,
    PRIMARY KEY (slug, pdf_page)
);
CREATE TABLE fragments (
    rowid INTEGER PRIMARY KEY,
    id TEXT NOT NULL UNIQUE,
    slug TEXT NOT NULL,
    pdf_page INTEGER NOT NULL,
    body TEXT NOT NULL,
    FOREIGN KEY (slug, pdf_page) REFERENCES pages (slug, pdf_page)
);
CREATE INDEX fragment_page ON fragments (slug, pdf_page);
CREATE VIRTUAL TABLE lexical_index USING fts5(terms, tokenize = 'unicode61');
"""


def _run(command: list[str], *, input_data: bytes | None = None) -> bytes:
    try:
        return subprocess.run(
            command, input=input_data, capture_output=True, check=True, timeout=120
        ).stdout
    except subprocess.CalledProcessError as exc:
        message = exc.stderr.decode("utf-8", errors="replace").strip()
        raise ValueError(f"{command[0]} завершился с ошибкой. {message[:400]}") from exc


def _extract(manual: Manual, source: Path) -> list[str]:
    with source.open("rb") as file:
        checksum = hashlib.file_digest(file, "sha256").hexdigest()
    if checksum != manual.sha256:
        raise ValueError(f"Контрольная сумма не совпадает для {source.name}")

    text = _run(["pdftotext", "-enc", "UTF-8", "-layout", str(source), "-"]).decode("utf-8")
    pages = text.split("\f")
    if len(pages) != manual.pages + 1 or pages[-1].strip():
        raise ValueError(f"Не удалось подтвердить физическую нумерацию {source.name}")
    return [page.strip("\r\n") for page in pages[:-1]]


def _ocr_text(source: Path, page: int) -> str:
    page_number = str(page)
    image = _run([
        "pdftoppm", "-f", page_number, "-l", page_number, "-r", "180",
        "-singlefile", "-gray", "-png", str(source),
    ])
    text = _run(
        ["tesseract", "stdin", "stdout", "-l", "rus+eng", "--psm", "1"],
        input_data=image,
    )
    return text.decode("utf-8").strip()


def _chunk_windows(page: str):
    lines = page.splitlines()
    start = 0
    while start < len(lines):
        end = start
        size = 0
        while end < len(lines) and size < _WINDOW_SIZE:
            size += len(lines[end].strip()) + 1
            end += 1

        if end < len(lines):
            # Prefer a paragraph boundary close to the target length.
            for candidate in range(end - 1, max(start + 3, end - 6), -1):
                if not lines[candidate].strip():
                    end = candidate
                    break

        window = "\n".join(lines[start:end]).strip("\r\n")
        if window.strip():
            yield window
        if end == len(lines):
            break
        start = max(start + 1, end - _WINDOW_OVERLAP)


def _common_lines(pages: list[str]) -> set[str]:
    counts = Counter(
        line for page in pages for line in {" ".join(line.split()) for line in page.splitlines()}
        if 8 <= len(line) <= 180
    )
    return {line for line, count in counts.items() if count >= max(15, len(pages) // 7)}


def _store_manual(db: sqlite3.Connection, manual: Manual, source: Path, *, ocr: bool) -> tuple[int, int]:
    pages = _extract(manual, source)
    boilerplate = _common_lines(pages)
    db.execute(
        "INSERT INTO manuals VALUES (?, ?, ?, ?, ?)",
        (manual.slug, manual.name, manual.filename, manual.pages, manual.sha256),
    )

    fragment_count = 0
    review_count = 0
    for pdf_page, page in enumerate(pages, start=1):
        needs_review = len(_CYRILLIC.findall(page)) < 30
        ocr_review = _ocr_text(source, pdf_page) if ocr and needs_review else None
        review_count += needs_review
        db.execute(
            "INSERT INTO pages VALUES (?, ?, ?, ?, ?)",
            (manual.slug, pdf_page, page, needs_review, ocr_review),
        )

        for ordinal, body in enumerate(_chunk_windows(page), start=1):
            search_body = "\n".join(
                line for line in body.splitlines() if " ".join(line.split()) not in boilerplate
            )
            terms = lexical_terms(search_body)
            if not terms:
                continue
            fragment_id = f"{manual.slug}:{pdf_page}:{ordinal}"
            rowid = db.execute(
                "INSERT INTO fragments (id, slug, pdf_page, body) VALUES (?, ?, ?, ?)",
                (fragment_id, manual.slug, pdf_page, body),
            ).lastrowid
            db.execute("INSERT INTO lexical_index (rowid, terms) VALUES (?, ?)", (rowid, " ".join(terms)))
            fragment_count += 1

    return fragment_count, review_count


def build_index(manuals_dir: Path, index_path: Path, *, ocr: bool = False) -> None:
    for command in (["pdftotext", "pdftoppm", "tesseract"] if ocr else ["pdftotext"]):
        if not shutil.which(command):
            raise ValueError(f"Требуется установить {command}")
    if ocr:
        languages = _run(["tesseract", "--list-langs"]).decode("utf-8").splitlines()
        if not {"rus", "eng", "osd"}.issubset(languages):
            raise ValueError("Для OCR нужны языковые пакеты Tesseract rus, eng и osd")

    index_path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f".{index_path.name}.", suffix=".tmp", dir=index_path.parent)
    os.close(fd)
    staging_path = Path(temporary)
    try:
        with closing(sqlite3.connect(staging_path)) as db, db:
            db.execute("PRAGMA foreign_keys = ON")
            db.executescript(_SCHEMA)
            for manual in MANUALS:
                source = manuals_dir / manual.filename
                fragments, review = _store_manual(db, manual, source, ocr=ocr)
                print(f"{manual.name} — {manual.pages} стр., {fragments} фрагм., {review} для проверки")
            db.execute("INSERT INTO lexical_index (lexical_index) VALUES ('optimize')")
            db.execute(f"PRAGMA user_version = {INDEX_VERSION}")
        staging_path.replace(index_path)
    finally:
        staging_path.unlink(missing_ok=True)


def main() -> None:
    settings = Settings.from_env()
    parser = argparse.ArgumentParser(description="Локальный индекс PDF для MotorMind AI")
    parser.add_argument("--manuals-dir", type=Path, default=settings.manuals_dir)
    parser.add_argument("--index", type=Path, default=settings.index_path)
    parser.add_argument("--if-needed", action="store_true", help="пропустить сборку готового индекса")
    parser.add_argument(
        "--ocr", action="store_true",
        help="сохранить черновой OCR малотекстовых страниц отдельно от поискового индекса",
    )
    args = parser.parse_args()
    if args.if_needed and KnowledgeBase(args.index, args.manuals_dir).ready:
        print(f"Индекс уже готов. {args.index}")
        return
    try:
        build_index(args.manuals_dir, args.index, ocr=args.ocr)
    except (OSError, sqlite3.Error, ValueError, subprocess.TimeoutExpired) as exc:
        parser.exit(1, f"Не удалось построить индекс. {exc}\n")
    print(f"Индекс готов. {args.index}")


if __name__ == "__main__":
    main()
