"""Modele danych (Pydantic) i słowniki platform / rynków."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

Platform = Literal["vinted", "olx", "ebay", "etsy"]
Market = Literal["PL", "DE", "UK", "US"]
Condition = Literal["new_with_tags", "new", "very_good", "good", "fair"]

MARKETS: dict[str, dict[str, str]] = {
    "PL": {"currency": "PLN", "gl": "pl", "hl": "pl", "language": "polski", "domain": "google.pl"},
    "DE": {"currency": "EUR", "gl": "de", "hl": "de", "language": "niemiecki", "domain": "google.de"},
    "UK": {"currency": "GBP", "gl": "uk", "hl": "en", "language": "angielski", "domain": "google.co.uk"},
    "US": {"currency": "USD", "gl": "us", "hl": "en", "language": "angielski", "domain": "google.com"},
}

# Strony z ogłoszeniami rzeczy używanych w danym kraju – źródło cen "używany".
USED_SITES: dict[str, list[str]] = {
    "PL": ["olx.pl", "vinted.pl", "allegrolokalnie.pl"],
    "DE": ["kleinanzeigen.de", "vinted.de", "ebay.de"],
    "UK": ["ebay.co.uk", "vinted.co.uk"],
    "US": ["ebay.com", "poshmark.com", "mercari.com"],
}

CONDITION_LABELS: dict[str, str] = {
    "new_with_tags": "Nowy z metką",
    "new": "Nowy bez metki",
    "very_good": "Bardzo dobry",
    "good": "Dobry",
    "fair": "Zadowalający",
}

# Mnożnik względem ceny nowego, gdy brak danych o cenach używanych.
CONDITION_FACTOR: dict[str, float] = {
    "new_with_tags": 0.80,
    "new": 0.70,
    "very_good": 0.55,
    "good": 0.45,
    "fair": 0.30,
}

PLATFORM_STYLE: dict[str, str] = {
    "vinted": (
        "Vinted: tytuł max ~60 znaków (marka + typ + model + rozmiar/kolor). "
        "Opis krótki, swobodny, przyjazny, 3–6 zdań, konkret: stan, rozmiar, wymiary, "
        "materiał, ewentualne wady. Hashtagi są popularne."
    ),
    "olx": (
        "OLX: tytuł max 70 znaków, rzeczowy, z kluczowymi słowami wyszukiwania. "
        "Opis rzeczowy: co to jest, stan, co w zestawie, parametry, powód sprzedaży opcjonalnie."
    ),
    "ebay": (
        "eBay: tytuł max 80 znaków, nasycony słowami kluczowymi (brand, model, numer części, rozmiar). "
        "Opis uporządkowany, punktowany: Condition, Features, Included, Notes."
    ),
    "etsy": (
        "Etsy: tytuł max 140 znaków, opisowy, z frazami, których szukają kupujący (vintage, handmade, styl). "
        "Opis klimatyczny, ale konkretny: historia/styl, wymiary, materiał, stan."
    ),
}


class Identification(BaseModel):
    """Wynik rozpoznania przedmiotu przez model wizyjny."""

    name: str = Field(description="Pełna nazwa produktu, np. 'Nike Air Max 90 Essential'")
    brand: str | None = None
    model: str | None = None
    category: str = ""
    attributes: dict[str, str] = Field(default_factory=dict)
    visible_condition: str | None = None
    confidence: float = Field(0.5, ge=0, le=1)
    search_query: str = ""


class ListingCopy(BaseModel):
    title: str
    description: str
    tags: list[str] = Field(default_factory=list)


class PriceRange(BaseModel):
    low: float | None = None
    median: float | None = None
    high: float | None = None
    samples: int = 0


class PriceSource(BaseModel):
    title: str
    price: float
    source: str
    link: str | None = None
    kind: Literal["new", "used"]


class PriceAnalysis(BaseModel):
    currency: str
    new: PriceRange
    used: PriceRange
    recommended: float | None
    quick_sale: float | None = None
    method: Literal["web", "ai_estimate", "mixed", "none"]
    rationale: str = ""
    sources: list[PriceSource] = Field(default_factory=list)


class AnalyzeResponse(BaseModel):
    identification: Identification
    listing: ListingCopy
    pricing: PriceAnalysis
    platform: Platform
    market: Market
    condition: Condition
    provider: str
    elapsed_ms: int
    quota: dict | None = None
