"""Konfiguracja aplikacji z zmiennych środowiskowych (oraz opcjonalnego pliku .env)."""
from __future__ import annotations

import hashlib
import os
import re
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
    # limity i kody wsparcia
    free_daily_limit: int
    free_ip_daily_limit: int
    supporter_daily_limit: int
    supporter_code_days: int
    admin_key: str
    code_secret: str
    revoked_codes: frozenset[str]
    redis_url: str
    timezone: str
    support_url: str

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
        admin_key = os.getenv("ADMIN_KEY", "").strip()
        # Sekret do podpisywania kodów; domyślnie wyprowadzony z ADMIN_KEY.
        code_secret = os.getenv("CODE_SECRET", "").strip() or (
            hashlib.sha256(f"handlarz-code-secret:{admin_key}".encode()).hexdigest() if admin_key else ""
        )
        return cls(
            ai_provider=provider,
            gemini_api_key=os.getenv("GEMINI_API_KEY", ""),
            gemini_model=os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite"),
            openai_api_key=os.getenv("OPENAI_API_KEY", ""),
            openai_model=os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
            serpapi_key=os.getenv("SERPAPI_KEY", ""),
            max_images=int(os.getenv("MAX_IMAGES", "4")),
            max_image_bytes=int(float(os.getenv("MAX_IMAGE_MB", "8")) * 1024 * 1024),
            free_daily_limit=int(os.getenv("FREE_DAILY_LIMIT", "5")),
            free_ip_daily_limit=int(os.getenv("FREE_IP_DAILY_LIMIT", "25")),
            supporter_daily_limit=int(os.getenv("SUPPORTER_DAILY_LIMIT", "20")),
            supporter_code_days=int(os.getenv("SUPPORTER_CODE_DAYS", "30")),
            admin_key=admin_key,
            code_secret=code_secret,
            revoked_codes=frozenset(
                re.sub(r"[^0-9A-Z]", "", c.upper())
                for c in os.getenv("REVOKED_CODES", "").split(",") if c.strip()
            ),
            redis_url=os.getenv("REDIS_URL", "").strip(),
            timezone=os.getenv("TIMEZONE", "Europe/Warsaw"),
            support_url=os.getenv("SUPPORT_URL", "https://buycoffee.to/menel-records"),
        )


def get_settings() -> Settings:
    return Settings.from_env()
