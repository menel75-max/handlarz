"""Analiza cen: wyszukiwanie w sieci (SerpApi) + wyliczenie rekomendowanej ceny.

- Ceny NOWYCH: Google Shopping (engine=google_shopping).
- Ceny UŻYWANYCH: Google Shopping z oznaczeniem second-hand oraz wyniki z portali
  ogłoszeniowych (OLX, Vinted, Kleinanzeigen, eBay…) przez engine=google z filtrem site:.
- Gdy brak klucza SerpApi lub wyników – fallback na szacunek z modelu AI.
"""
from __future__ import annotations

import asyncio
import re
import statistics
import unicodedata
from typing import Any

import httpx

from .models import (
    CONDITION_FACTOR,
    MARKETS,
    USED_SITES,
    PriceAnalysis,
    PriceRange,
    PriceSource,
)

SERPAPI_URL = "https://serpapi.com/search.json"

# Korekta mediany cen używanych w zależności od deklarowanego stanu.
USED_CONDITION_ADJ = {
    "new_with_tags": 1.20,
    "new": 1.10,
    "very_good": 1.00,
    "good": 0.90,
    "fair": 0.75,
}
# Rekomendowana cena ~ lekko poniżej mediany rynku → szybka sprzedaż.
FAST_SALE_DISCOUNT = 0.92

_CURRENCY_PATTERNS = {
    "PLN": r"(?:zł|zl|pln)",
    "EUR": r"(?:€|eur)",
    "GBP": r"(?:£|gbp)",
    "USD": r"(?:\$|usd)",
}
_NUM = r"\d{1,3}(?:[  .,]\d{3})*(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?"
_STOPWORDS = {
    "the", "and", "for", "with", "i", "w", "z", "na", "do", "oraz", "der", "die", "das", "und",
    "mit", "für", "of", "a", "an", "-", "&",
}


def _to_float(num: str) -> float | None:
    s = num.replace(" ", " ").strip()
    # "1 299,00" / "1.299,00" / "1,299.00" / "12,5" / "12.50"
    if re.search(r"[.,]\d{1,2}$", s):
        dec_sep = s[-3] if s[-3] in ".," else s[-2]
        whole, frac = s.rsplit(dec_sep, 1)
        whole = re.sub(r"[ .,]", "", whole)
        s = f"{whole}.{frac}"
    else:
        s = re.sub(r"[ .,]", "", s)
    try:
        return float(s)
    except ValueError:
        return None


def parse_price(text: str, currency: str) -> float | None:
    """Wyciąga pierwszą cenę w danej walucie z tekstu (przed lub po symbolu)."""
    if not text:
        return None
    cur = _CURRENCY_PATTERNS.get(currency, re.escape(currency))
    patterns = [
        rf"({_NUM})\s*{cur}(?![a-z])",
        rf"{cur}\s*({_NUM})",
    ]
    for pat in patterns:
        m = re.search(pat, text, re.I)
        if m:
            value = _to_float(m.group(1))
            if value and value > 0:
                return value
    return None


def _norm(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9 ]+", " ", text.replace("'", ""))


def is_relevant(title: str, query: str, min_ratio: float = 0.5) -> bool:
    """Odrzuca wyniki niepasujące do produktu (np. akcesoria, inne modele)."""
    q_tokens = [t for t in _norm(query).split() if t not in _STOPWORDS and len(t) > 1]
    if not q_tokens:
        return True
    title_n = f" {_norm(title)} "
    title_compact = title_n.replace(" ", "")
    hits = sum(1 for t in q_tokens if f" {t} " in title_n or (len(t) >= 4 and t in title_compact))
    return hits / len(q_tokens) >= min_ratio


def robust_range(prices: list[float]) -> PriceRange:
    """Zakres cen odporny na wartości odstające (akcesoria, zestawy, błędne ceny)."""
    values = sorted(p for p in prices if p and p > 0)
    if not values:
        return PriceRange()
    med = statistics.median(values)
    values = [p for p in values if med / 3 <= p <= med * 3]
    if len(values) == 1:
        v = values[0]
        return PriceRange(low=v, median=v, high=v, samples=1)

    def pct(q: float) -> float:
        k = (len(values) - 1) * q
        f, c = int(k), min(int(k) + 1, len(values) - 1)
        return values[f] + (values[c] - values[f]) * (k - f)

    return PriceRange(
        low=round(pct(0.2), 2),
        median=round(statistics.median(values), 2),
        high=round(pct(0.8), 2),
        samples=len(values),
    )


def nice_price(value: float | None) -> float | None:
    """Zaokrągla do 'ładnej' ceny ogłoszeniowej."""
    if value is None or value <= 0:
        return None
    if value < 20:
        step = 1
    elif value < 200:
        step = 5
    elif value < 1000:
        step = 10
    elif value < 5000:
        step = 50
    else:
        step = 100
    return float(max(step, round(value / step) * step))


async def _serpapi(client: httpx.AsyncClient, params: dict[str, Any]) -> dict[str, Any]:
    resp = await client.get(SERPAPI_URL, params=params, timeout=20)
    resp.raise_for_status()
    return resp.json()


async def search_shopping(
    client: httpx.AsyncClient, api_key: str, query: str, market: str
) -> list[PriceSource]:
    m = MARKETS[market]
    data = await _serpapi(
        client,
        {"engine": "google_shopping", "q": query, "gl": m["gl"], "hl": m["hl"],
         "google_domain": m["domain"], "api_key": api_key},
    )
    out: list[PriceSource] = []
    for item in data.get("shopping_results", [])[:40]:
        price = item.get("extracted_price")
        if price is None:
            price = parse_price(str(item.get("price", "")), m["currency"])
        title = item.get("title", "")
        if not price or not is_relevant(title, query):
            continue
        used = bool(item.get("second_hand_condition")) or re.search(
            r"\b(used|używan|gebraucht|refurbished|odnowion|pre-owned)", title, re.I
        )
        out.append(
            PriceSource(
                title=title, price=float(price), source=item.get("source", "Google Shopping"),
                link=item.get("product_link") or item.get("link"), kind="used" if used else "new",
            )
        )
    return out


async def search_classifieds(
    client: httpx.AsyncClient, api_key: str, query: str, market: str
) -> list[PriceSource]:
    m = MARKETS[market]
    sites = " OR ".join(f"site:{s}" for s in USED_SITES[market])
    data = await _serpapi(
        client,
        {"engine": "google", "q": f"{query} ({sites})", "gl": m["gl"], "hl": m["hl"],
         "google_domain": m["domain"], "num": 30, "api_key": api_key},
    )
    out: list[PriceSource] = []
    for item in data.get("organic_results", []):
        title = item.get("title", "")
        if not is_relevant(title, query):
            continue
        price = None
        ext = ((item.get("rich_snippet") or {}).get("top") or {}).get("detected_extensions") or {}
        if ext.get("price"):
            price = float(ext["price"])
        if price is None:
            blob = " ".join([title, item.get("snippet", ""),
                             " ".join(((item.get("rich_snippet") or {}).get("top") or {}).get("extensions", []))])
            price = parse_price(blob, m["currency"])
        if not price:
            continue
        out.append(
            PriceSource(
                title=title, price=price, source=item.get("displayed_link") or item.get("source", ""),
                link=item.get("link"), kind="used",
            )
        )
    return out


async def gather_web_prices(
    client: httpx.AsyncClient, api_key: str, query: str, market: str
) -> list[PriceSource]:
    results = await asyncio.gather(
        search_shopping(client, api_key, query, market),
        search_classifieds(client, api_key, query, market),
        return_exceptions=True,
    )
    sources: list[PriceSource] = []
    for r in results:
        if isinstance(r, list):
            sources.extend(r)
    return sources


def _range_from_estimate(est: dict[str, Any] | None) -> PriceRange:
    if not isinstance(est, dict):
        return PriceRange()

    def num(key: str) -> float | None:
        try:
            v = float(est.get(key))  # type: ignore[arg-type]
            return v if v > 0 else None
        except (TypeError, ValueError):
            return None

    rng = PriceRange(low=num("low"), median=num("median"), high=num("high"))
    if rng.median is None and rng.low and rng.high:
        rng.median = round((rng.low + rng.high) / 2, 2)
    return rng


def build_analysis(
    sources: list[PriceSource],
    ai_estimate: dict[str, Any] | None,
    market: str,
    condition: str,
) -> PriceAnalysis:
    currency = MARKETS[market]["currency"]
    ai_estimate = ai_estimate or {}

    new_rng = robust_range([s.price for s in sources if s.kind == "new"])
    used_rng = robust_range([s.price for s in sources if s.kind == "used"])
    web_new, web_used = new_rng.samples >= 2, used_rng.samples >= 3
    if not web_new:
        new_rng = _range_from_estimate(ai_estimate.get("new"))
    if not web_used:
        used_rng = _range_from_estimate(ai_estimate.get("used"))

    if web_new and web_used:
        method = "web"
    elif web_new or web_used:
        method = "mixed"
    elif new_rng.median or used_rng.median:
        method = "ai_estimate"
    else:
        method = "none"

    recommended: float | None = None
    rationale = ""
    if used_rng.median:
        recommended = used_rng.median * USED_CONDITION_ADJ.get(condition, 1.0) * FAST_SALE_DISCOUNT
        src = f"{used_rng.samples} ogłoszeń" if web_used else "szacunku AI"
        rationale = (f"Mediana cen używanych ({src}) skorygowana o stan i obniżona o "
                     f"{round((1 - FAST_SALE_DISCOUNT) * 100)}% dla szybkiej sprzedaży.")
        if new_rng.median:
            cap = new_rng.median * (0.95 if condition in ("new_with_tags", "new") else 0.85)
            if recommended > cap:
                recommended = cap
                rationale += " Ograniczona do poziomu poniżej ceny nowego."
    elif new_rng.median:
        factor = CONDITION_FACTOR.get(condition, 0.5)
        recommended = new_rng.median * factor
        rationale = f"Brak danych o używanych – {round(factor * 100)}% mediany ceny nowego dla deklarowanego stanu."

    recommended = nice_price(recommended)
    quick = nice_price(recommended * 0.85) if recommended else None
    if quick is not None and recommended is not None and quick >= recommended:
        quick = None
    if method in ("ai_estimate", "mixed") and ai_estimate.get("note"):
        rationale += f" Szacunek AI: {ai_estimate['note']}"

    sources_sorted = sorted(sources, key=lambda s: (s.kind, s.price))[:30]
    return PriceAnalysis(
        currency=currency, new=new_rng, used=used_rng, recommended=recommended, quick_sale=quick,
        method=method, rationale=rationale.strip(), sources=sources_sorted,
    )


async def analyze_prices(
    client: httpx.AsyncClient,
    serpapi_key: str,
    query: str,
    market: str,
    condition: str,
    ai_estimate: dict[str, Any] | None,
) -> PriceAnalysis:
    sources: list[PriceSource] = []
    if serpapi_key and query:
        sources = await gather_web_prices(client, serpapi_key, query, market)
    return build_analysis(sources, ai_estimate, market, condition)
