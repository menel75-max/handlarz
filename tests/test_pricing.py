import asyncio

import httpx
import pytest

from app.models import PriceSource
from app.pricing import (
    build_analysis, gather_web_prices, is_relevant, nice_price, parse_price, robust_range,
)


@pytest.mark.parametrize("text,cur,expected", [
    ("Cena: 1 299,00 zł do negocjacji", "PLN", 1299.0),
    ("120 zł", "PLN", 120.0),
    ("49,99zł", "PLN", 49.99),
    ("PLN 350", "PLN", 350.0),
    ("Preis 12,50 €", "EUR", 12.5),
    ("€1.250,00", "EUR", 1250.0),
    ("$1,299.99 free shipping", "USD", 1299.99),
    ("£15", "GBP", 15.0),
    ("Brak ceny", "PLN", None),
    ("model 501 rozmiar 32", "PLN", None),
])
def test_parse_price(text, cur, expected):
    assert parse_price(text, cur) == expected


def test_is_relevant_filters_other_products():
    q = "Levi's 501 Original jeans"
    assert is_relevant("Jeansy Levis 501 Original W32 L32", q)
    assert not is_relevant("Pasek skórzany Wrangler", q)


def test_robust_range_drops_outliers():
    rng = robust_range([100, 110, 95, 120, 105, 5, 2000])
    assert rng.samples == 5
    assert 95 <= rng.low <= rng.median <= rng.high <= 120


def test_nice_price():
    assert nice_price(13.4) == 13
    assert nice_price(117) == 115
    assert nice_price(463) == 460
    assert nice_price(1287) == 1300
    assert nice_price(None) is None


def _src(price, kind):
    return PriceSource(title="x", price=price, source="s", kind=kind)


def test_analysis_web_data_recommends_below_used_median():
    sources = [_src(p, "used") for p in (100, 110, 120, 130, 90)] + [_src(p, "new") for p in (400, 450, 420)]
    a = build_analysis(sources, None, "PL", "very_good")
    assert a.method == "web"
    assert a.currency == "PLN"
    assert a.recommended is not None and a.recommended < a.used.median
    assert a.quick_sale < a.recommended


def test_analysis_falls_back_to_ai_estimate():
    est = {"new": {"low": 300, "median": 400, "high": 500}, "used": {"low": 80, "median": 120, "high": 160}, "note": "n"}
    a = build_analysis([], est, "PL", "good")
    assert a.method == "ai_estimate"
    assert a.recommended == nice_price(120 * 0.9 * 0.92)


def test_analysis_only_new_prices_uses_condition_factor():
    sources = [_src(p, "new") for p in (200, 210, 190)]
    a = build_analysis(sources, None, "DE", "fair")
    assert a.method == "mixed"
    assert a.currency == "EUR"
    assert a.recommended == nice_price(200 * 0.30)


def test_used_recommendation_capped_below_new_price():
    sources = [_src(p, "used") for p in (500, 520, 510)] + [_src(p, "new") for p in (400, 410)]
    a = build_analysis(sources, None, "PL", "very_good")
    assert a.recommended <= 405 * 0.85 + 10


def test_gather_web_prices_with_mocked_serpapi():
    def handler(request: httpx.Request) -> httpx.Response:
        engine = request.url.params["engine"]
        if engine == "google_shopping":
            return httpx.Response(200, json={"shopping_results": [
                {"title": "Levi's 501 Original Jeans", "extracted_price": 449.0, "source": "Zalando"},
                {"title": "Levi's 501 Original Fit", "extracted_price": 399.0, "source": "Levi's"},
                {"title": "Levi's 501 Original używane", "extracted_price": 120.0, "source": "x",
                 "second_hand_condition": "used"},
                {"title": "Pasek Wrangler", "extracted_price": 50.0, "source": "x"},
            ]})
        assert "site:olx.pl" in request.url.params["q"]
        return httpx.Response(200, json={"organic_results": [
            {"title": "Jeansy Levi's 501 Original W32 - OLX.pl", "snippet": "Stan dobry. 90 zł", "link": "https://olx.pl/1"},
            {"title": "Levi's 501 Original 32/32 | Vinted", "snippet": "", "link": "https://vinted.pl/2",
             "rich_snippet": {"top": {"detected_extensions": {"price": 110}}}},
            {"title": "Koszula Levi's", "snippet": "40 zł"},
        ]})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await gather_web_prices(client, "key", "Levi's 501 Original jeans", "PL")

    sources = asyncio.run(run())
    kinds = sorted((s.kind, s.price) for s in sources)
    assert kinds == [("new", 399.0), ("new", 449.0), ("used", 90.0), ("used", 110.0), ("used", 120.0)]
