"""Verify original customer inputs, with an opt-in download from their public share."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path, PurePosixPath
from shutil import copyfileobj
from tempfile import NamedTemporaryFile
from urllib.parse import urlencode
from urllib.request import urlopen
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]
INPUT = ROOT / "input"
SHARE = "https://disk.yandex.ru/d/QdAA8p4m0ySe8Q"
ARCHIVE = "neurodvs_hackathon_mock_2026-11-16.zip"
EXPECTED = {
    f"customer_archive/{ARCHIVE}": "a76b22573a0b7185229827fe148d94c35a93a2b4ec8bc47daedbb3f100490e1e",
    "manuals/yamz-536_re_2016.pdf": "402bc070b9f63d9aab3058e44e8418fcfaf5b9198f7a22a4cc93d9bbef94a7c3",
    "manuals/yamz-536_rk_2013.pdf": "9b8b920c6757ee2492d97d0d29159507219997ba05678d835d778ba25e402828",
    "manuals/zmz-40904-40905_rk_2025.pdf": "99cf64334c578d668ce67bc4c9a1d7b0bb1e9c59ddac982b6061ea18533a7147",
    "manuals/zmz-5234_rk_2025.pdf": "1abd24d9c7f81167a895bec4372bc439e85995aa6207349d8b6e8edb4eac9c09",
    "manuals/ЯМЗ_236_руководство по РЕМОНТУ.pdf": "231e067ea9d220dec0ab7629bf19fbbf59d29e01d81e9f3bf5b0b1dee76a141b",
    "manuals/ЯМЗ_236_руководство по эксплуатации.pdf": "4268a9519e02a668a826fe6d154de0360f6767015868ca2de7410ba570d73dd1",
}


def digest(path: Path) -> str:
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def download(path: Path, expected_hash: str) -> None:
    params = urlencode({"public_key": SHARE, "path": f"/{path.name}"})
    api = f"https://cloud-api.yandex.net/v1/disk/public/resources/download?{params}"
    with urlopen(api, timeout=30) as response:
        url = json.load(response)["href"]
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        temp_path = Path(temp.name)
    try:
        with urlopen(url, timeout=120) as response, temp_path.open("wb") as target:
            copyfileobj(response, target)
        if digest(temp_path) != expected_hash:
            raise ValueError(f"SHA-256 скачанного файла не совпадает: {path.name}")
        temp_path.replace(path)
    finally:
        temp_path.unlink(missing_ok=True)


def verify(item: tuple[str, str], allow_download: bool) -> Path:
    relative, expected_hash = item
    path = INPUT / relative
    if not path.exists() and allow_download:
        download(path, expected_hash)
    if not path.is_file():
        raise FileNotFoundError(f"{relative} отсутствует. Добавьте оригинал или запустите с --download.")
    if digest(path) != expected_hash:
        raise ValueError(f"SHA-256 оригинала не совпадает: {relative}")
    return path


def extract_archive(archive: Path, destination: Path) -> None:
    with ZipFile(archive) as source:
        for entry in source.infolist():
            relative = PurePosixPath(entry.filename)
            if len(relative.parts) < 2 or relative.parts[0] != archive.stem or ".." in relative.parts:
                raise ValueError(f"Непредвиденный путь в архиве: {entry.filename}")
            target = destination.joinpath(*relative.parts[1:])
            if entry.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            payload = source.read(entry)
            if target.exists():
                if target.read_bytes() != payload:
                    raise ValueError(f"Копия заглушек отличается от оригинала: {target}")
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile(dir=target.parent, delete=False) as temp:
                temp_path = Path(temp.name)
                try:
                    temp.write(payload)
                    temp.close()
                    temp_path.replace(target)
                finally:
                    temp_path.unlink(missing_ok=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--download", action="store_true", help="скачать отсутствующие оригиналы с Яндекс Диска")
    options = parser.parse_args()
    with ThreadPoolExecutor(max_workers=4) as executor:
        paths = list(executor.map(lambda item: verify(item, options.download), EXPECTED.items()))
    archive = INPUT / "customer_archive" / ARCHIVE
    extract_archive(archive, INPUT / "_prepared")
    print(f"Проверено файлов: {len(paths)}. Заглушки готовы в input/_prepared.")


if __name__ == "__main__":
    main()
