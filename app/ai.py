"""Silnik AI: jedno wywołanie modelu wizyjnego zwraca identyfikację przedmiotu,
gotowy tekst ogłoszenia oraz zapasowy szacunek cen (używany, gdy brak danych z sieci).

Obsługiwani dostawcy: Gemini (REST), OpenAI (REST) oraz tryb demo (bez kluczy).
"""
from __future__ import annotations

import base64
import json
import re
from dataclasses import dataclass
from typing import Any, Protocol

import httpx

from .config import Settings
from .models import (
    CONDITION_LABELS,
    MARKETS,
    PLATFORM_STYLE,
    Identification,
    ListingCopy,
)


@dataclass
class ImageInput:
    data: bytes
    mime: str


@dataclass
class AIResult:
    identification: Identification
    listing: ListingCopy
    estimate: dict[str, Any]  # {"new": {...}, "used": {...}, "note": str}


class AIError(RuntimeError):
    pass


# Modele zapasowe, gdy skonfigurowany model zostanie wycofany przez Google (HTTP 404).
GEMINI_FALLBACK_MODELS = ["gemini-3.5-flash-lite"]


def _api_error(service: str, resp: httpx.Response) -> AIError:
    """Krótki, czytelny komunikat zamiast surowej odpowiedzi JSON."""
    message = ""
    try:
        err = resp.json().get("error")
        message = err.get("message", "") if isinstance(err, dict) else str(err or "")
    except ValueError:
        message = resp.text
    message = " ".join(message.split())
    if len(message) > 160:
        message = message[:157] + "…"
    hints = {401: "nieprawidłowy klucz API", 403: "brak dostępu – sprawdź klucz API",
             429: "przekroczony limit zapytań, spróbuj za chwilę"}
    hint = hints.get(resp.status_code)
    return AIError(f"{service} ({resp.status_code}): {hint or message or 'błąd usługi'}")


JSON_SHAPE = """{
  "identification": {
    "name": "pełna, dokładna nazwa produktu (marka + linia + model + wariant)",
    "brand": "marka lub null",
    "model": "model/numer katalogowy lub null",
    "category": "kategoria jak na portalu ogłoszeniowym, np. 'Odzież damska > Kurtki'",
    "attributes": {"kolor": "...", "rozmiar": "...", "materiał": "..."},
    "visible_condition": "krótka ocena stanu widocznego na zdjęciu lub null",
    "confidence": 0.0,
    "search_query": "zwięzła fraza do wyszukiwarki cen, bez słów typu 'używany'"
  },
  "listing": {
    "title": "tytuł ogłoszenia",
    "description": "opis ogłoszenia (może zawierać nowe linie)",
    "tags": ["tag1", "tag2", "tag3", "tag4", "tag5"]
  },
  "price_estimate": {
    "new": {"low": 0, "median": 0, "high": 0},
    "used": {"low": 0, "median": 0, "high": 0},
    "note": "1 zdanie uzasadnienia"
  }
}"""


def build_prompt(platform: str, market: str, condition: str, notes: str) -> str:
    m = MARKETS[market]
    return f"""Jesteś ekspertem od sprzedaży rzeczy używanych i resellingu.
Na zdjęciach (1 lub więcej ujęć TEGO SAMEGO przedmiotu) rozpoznaj przedmiot jak najdokładniej:
marka, linia, model, wariant, kolor, rozmiar/wymiary, materiał – odczytaj metki, logo, napisy, numery.
Nie zmyślaj: jeśli czegoś nie widać, pomiń to lub użyj ogólniejszej nazwy i obniż "confidence".

Następnie przygotuj ogłoszenie sprzedażowe.
- Platforma: {platform}. Wskazówki: {PLATFORM_STYLE[platform]}
- Język ogłoszenia (tytuł, opis, tagi): {m['language']}.
- Stan podany przez sprzedającego: {CONDITION_LABELS[condition]}. Opisz stan uczciwie, uwzględnij wady widoczne na zdjęciu.
- Uwagi sprzedającego (mają pierwszeństwo przed zdjęciem): {notes.strip() or 'brak'}
- Opis: krótki, konkretny, atrakcyjny, bez emoji-spamu, bez wymyślonych faktów, bez ceny w opisie.
- Tagi: 5–6 trafnych fraz, którymi kupujący szukają takiego przedmiotu, małymi literami, bez znaku #.

Na koniec oszacuj ceny rynkowe w walucie {m['currency']} na rynku {market}:
"new" = typowa cena nowego w sklepach, "used" = typowe ceny w ogłoszeniach rzeczy używanych.
Jeśli nie wiesz, podaj null.

Zwróć WYŁĄCZNIE poprawny JSON o strukturze:
{JSON_SHAPE}"""


def _extract_json(text: str) -> dict[str, Any]:
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if fence:
        text = fence.group(1)
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end == -1:
        raise AIError("Model nie zwrócił danych w formacie JSON.")
    try:
        return json.loads(text[start : end + 1])
    except json.JSONDecodeError as exc:
        raise AIError(f"Niepoprawny JSON od modelu: {exc}") from exc


def parse_result(payload: dict[str, Any]) -> AIResult:
    ident_raw = dict(payload.get("identification") or {})
    attrs = ident_raw.get("attributes") or {}
    ident_raw["attributes"] = {
        str(k): str(v) for k, v in attrs.items() if v not in (None, "", "null")
    } if isinstance(attrs, dict) else {}
    try:
        conf = float(ident_raw.get("confidence") or 0.5)
    except (TypeError, ValueError):
        conf = 0.5
    ident_raw["confidence"] = min(max(conf, 0.0), 1.0)
    if not ident_raw.get("name"):
        raise AIError("Nie udało się rozpoznać przedmiotu na zdjęciu.")
    ident = Identification.model_validate(ident_raw)
    if not ident.search_query:
        ident.search_query = ident.name

    listing_raw = payload.get("listing") or {}
    tags = [
        re.sub(r"\s+", " ", str(t)).strip().lstrip("#").lower()
        for t in (listing_raw.get("tags") or [])
    ]
    tags = list(dict.fromkeys(t for t in tags if t))[:6]
    listing = ListingCopy(
        title=str(listing_raw.get("title") or ident.name).strip(),
        description=str(listing_raw.get("description") or "").strip(),
        tags=tags,
    )
    return AIResult(ident, listing, payload.get("price_estimate") or {})


class Provider(Protocol):
    name: str

    async def analyze(self, images: list[ImageInput], prompt: str) -> AIResult: ...


class GeminiProvider:
    name = "gemini"

    def __init__(self, api_key: str, model: str, client: httpx.AsyncClient):
        self.api_key, self.model, self.client = api_key, model, client

    async def analyze(self, images: list[ImageInput], prompt: str) -> AIResult:
        parts: list[dict[str, Any]] = [
            {"inline_data": {"mime_type": img.mime, "data": base64.b64encode(img.data).decode()}}
            for img in images
        ]
        parts.append({"text": prompt})
        body = {
            "contents": [{"role": "user", "parts": parts}],
            "generationConfig": {"responseMimeType": "application/json", "temperature": 0.4},
        }
        models = [self.model] + [m for m in GEMINI_FALLBACK_MODELS if m != self.model]
        for i, model in enumerate(models):
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
            resp = await self.client.post(url, headers={"x-goog-api-key": self.api_key}, json=body, timeout=60)
            # 404 = model wycofany/niedostępny → próbujemy następnego
            if resp.status_code == 404 and i < len(models) - 1:
                continue
            break
        if resp.status_code >= 400:
            raise _api_error("Gemini", resp)
        data = resp.json()
        try:
            text = "".join(p.get("text", "") for p in data["candidates"][0]["content"]["parts"])
        except (KeyError, IndexError) as exc:
            raise AIError(f"Pusta odpowiedź Gemini: {str(data)[:300]}") from exc
        return parse_result(_extract_json(text))


class OpenAIProvider:
    name = "openai"

    def __init__(self, api_key: str, model: str, client: httpx.AsyncClient):
        self.api_key, self.model, self.client = api_key, model, client

    async def analyze(self, images: list[ImageInput], prompt: str) -> AIResult:
        content: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
        for img in images:
            b64 = base64.b64encode(img.data).decode()
            content.append(
                {"type": "image_url", "image_url": {"url": f"data:{img.mime};base64,{b64}", "detail": "high"}}
            )
        resp = await self.client.post(
            "https://api.openai.com/v1/chat/completions",
            headers={"Authorization": f"Bearer {self.api_key}"},
            json={
                "model": self.model,
                "messages": [{"role": "user", "content": content}],
                "response_format": {"type": "json_object"},
                "temperature": 0.4,
            },
            timeout=60,
        )
        if resp.status_code >= 400:
            raise _api_error("OpenAI", resp)
        text = resp.json()["choices"][0]["message"]["content"]
        return parse_result(_extract_json(text))


class DemoProvider:
    """Zwraca przykładowe dane – pozwala przetestować cały przepływ bez kluczy API."""

    name = "demo"

    async def analyze(self, images: list[ImageInput], prompt: str) -> AIResult:
        english = "Język ogłoszenia (tytuł, opis, tagi): angielski" in prompt
        if english:
            listing = {
                "title": "Levi's 501 Original Jeans W32 L32 Medium Blue",
                "description": (
                    "Classic Levi's 501 Original Fit jeans in medium stonewash blue.\n"
                    "Size W32 L32, 100% cotton, button fly.\n"
                    "Very good condition – no holes or stains, light natural fading.\n"
                    "Smoke-free home. Ships within 24h."
                ),
                "tags": ["levis 501", "straight jeans", "vintage denim", "mens jeans", "w32 l32", "button fly"],
            }
        else:
            listing = {
                "title": "Jeansy Levi's 501 Original W32 L32 niebieskie",
                "description": (
                    "Klasyczne jeansy Levi's 501 Original Fit w kolorze średni niebieski (stonewash).\n"
                    "Rozmiar W32 L32, 100% bawełna, zapięcie na guziki.\n"
                    "Stan bardzo dobry – bez dziur i plam, delikatne naturalne przetarcia.\n"
                    "Z domu bez zwierząt i dymu. Wysyłka w 24h."
                ),
                "tags": ["levis 501", "jeansy proste", "denim vintage", "spodnie męskie", "w32 l32", "levis"],
            }
        return parse_result(
            {
                "identification": {
                    "name": "Levi's 501 Original Fit Jeans",
                    "brand": "Levi's",
                    "model": "501 Original",
                    "category": "Odzież męska > Jeansy",
                    "attributes": {"kolor": "średni niebieski", "rozmiar": "W32 L32", "materiał": "100% bawełna"},
                    "visible_condition": "Bardzo dobry, lekkie przetarcia",
                    "confidence": 0.86,
                    "search_query": "Levi's 501 Original jeans",
                },
                "listing": listing,
                "price_estimate": {
                    "new": {"low": 329, "median": 449, "high": 499},
                    "used": {"low": 60, "median": 110, "high": 180},
                    "note": "Tryb demo – przykładowe wartości.",
                },
            }
        )


def make_provider(settings: Settings, client: httpx.AsyncClient) -> Provider:
    if settings.ai_provider == "gemini":
        if not settings.gemini_api_key:
            raise AIError("Brak GEMINI_API_KEY w konfiguracji.")
        return GeminiProvider(settings.gemini_api_key, settings.gemini_model, client)
    if settings.ai_provider == "openai":
        if not settings.openai_api_key:
            raise AIError("Brak OPENAI_API_KEY w konfiguracji.")
        return OpenAIProvider(settings.openai_api_key, settings.openai_model, client)
    if settings.ai_provider == "demo":
        return DemoProvider()
    raise AIError(f"Nieznany AI_PROVIDER: {settings.ai_provider}")
