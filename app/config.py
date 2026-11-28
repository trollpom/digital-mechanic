"""Server settings for local execution and the demonstration stand."""

from dataclasses import dataclass
from os import getenv
from pathlib import Path

from dotenv import load_dotenv


ROOT = Path(__file__).resolve().parents[1]
INPUT = ROOT / "input"
RUNTIME = ROOT / "runtime"


def environment_path(name: str, default: Path) -> Path:
    raw = getenv(name)
    path = Path(raw).expanduser() if raw else default
    return path if path.is_absolute() else ROOT / path


@dataclass(frozen=True)
class Settings:
    vehicles_path: Path = INPUT / "_prepared" / "data" / "vehicles.json"
    fault_types_path: Path = INPUT / "_prepared" / "data" / "fault_types.json"
    database_path: Path = RUNTIME / "motormind.sqlite3"
    mock_ml_url: str = "http://127.0.0.1:8001"
    mock_toir_url: str = "http://127.0.0.1:8002"
    mock_timeout: float = 5.0
    manuals_dir: Path = INPUT / "manuals"
    index_path: Path = RUNTIME / "knowledge.sqlite3"
    research_path: Path = RUNTIME / "diagnostic_research.sqlite3"
    web_dist_dir: Path = ROOT / "web" / "dist"
    deepseek_api_key: str | None = None
    deepseek_base_url: str = "https://api.deepseek.com"
    deepseek_model: str = "deepseek-flash"
    deepseek_timeout: float = 25.0
    public_pdf_origin: str | None = None
    secure_cookies: bool = False

    @classmethod
    def from_env(cls) -> "Settings":
        load_dotenv(ROOT / ".env")
        defaults = cls()
        return cls(
            vehicles_path=environment_path("VEHICLES_PATH", defaults.vehicles_path),
            fault_types_path=environment_path("FAULT_TYPES_PATH", defaults.fault_types_path),
            database_path=environment_path("DATABASE_PATH", defaults.database_path),
            mock_ml_url=getenv("MOCK_ML_URL", defaults.mock_ml_url).rstrip("/"),
            mock_toir_url=getenv("MOCK_TOIR_URL", defaults.mock_toir_url).rstrip("/"),
            mock_timeout=float(getenv("MOCK_TIMEOUT", defaults.mock_timeout)),
            manuals_dir=environment_path("MANUALS_DIR", defaults.manuals_dir),
            index_path=environment_path("KNOWLEDGE_INDEX_PATH", defaults.index_path),
            research_path=environment_path("RESEARCH_INDEX_PATH", defaults.research_path),
            web_dist_dir=environment_path("WEB_DIST_DIR", defaults.web_dist_dir),
            deepseek_api_key=getenv("DEEPSEEK_API_KEY") or None,
            deepseek_base_url=getenv("DEEPSEEK_BASE_URL", defaults.deepseek_base_url).rstrip("/"),
            deepseek_model=getenv("DEEPSEEK_MODEL", defaults.deepseek_model),
            deepseek_timeout=float(getenv("DEEPSEEK_TIMEOUT", defaults.deepseek_timeout)),
            public_pdf_origin=(getenv("PUBLIC_PDF_ORIGIN") or "").rstrip("/") or None,
            secure_cookies=getenv("SECURE_COOKIES", "false").lower() in {"1", "true", "yes"},
        )
