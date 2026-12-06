"""Konfiguracja aplikacji z zmiennych środowiskowych (oraz opcjonalnego pliku .env)."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _load_dotenv(path: Path) -> None:
    """Minimalny loader .env, żeby nie wymagać dodatkowej zależności."""
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv(Path(__file__).resolve().parent.parent / ".env")


@dataclass(frozen=True)
class Settings:
    ai_provider: str
    gemini_api_key: str
    gemini_model: str
    openai_api_key: str
    openai_model: str
    serpapi_key: str
    max_images: int
    max_image_bytes: int

    @classmethod
    def from_env(cls) -> "Settings":
        provider = os.getenv("AI_PROVIDER", "").strip().lower()
        if not provider:
            if os.getenv("GEMINI_API_KEY"):
                provider = "gemini"
            elif os.getenv("OPENAI_API_KEY"):
                provider = "openai"
            else:
                provider = "demo"
        return cls(
            ai_provider=provider,
            gemini_api_key=os.getenv("GEMINI_API_KEY", ""),
            gemini_model=os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite"),
            openai_api_key=os.getenv("OPENAI_API_KEY", ""),
            openai_model=os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
            serpapi_key=os.getenv("SERPAPI_KEY", ""),
            max_images=int(os.getenv("MAX_IMAGES", "4")),
            max_image_bytes=int(float(os.getenv("MAX_IMAGE_MB", "8")) * 1024 * 1024),
        )


def get_settings() -> Settings:
    return Settings.from_env()
