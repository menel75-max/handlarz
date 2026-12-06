import io

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.ai import AIError, _extract_json, parse_result


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "demo")
    monkeypatch.setenv("SERPAPI_KEY", "")
    from app.main import app
    with TestClient(app) as c:
        yield c


def _jpeg(w=800, h=600):
    buf = io.BytesIO()
    Image.new("RGB", (w, h), (40, 80, 160)).save(buf, "JPEG")
    return buf.getvalue()


def test_config(client):
    r = client.get("/api/config")
    assert r.status_code == 200
    assert r.json()["provider"] == "demo"


def test_index_and_pwa_files(client):
    assert "Handlarz" in client.get("/").text
    assert client.get("/sw.js").status_code == 200
    assert client.get("/manifest.webmanifest").json()["short_name"] == "Handlarz"


def test_analyze_demo_flow(client):
    files = [("images", ("a.jpg", _jpeg(), "image/jpeg")), ("images", ("b.jpg", _jpeg(3000, 2000), "image/jpeg"))]
    r = client.post("/api/analyze", files=files, data={"platform": "vinted", "market": "PL", "condition": "very_good"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["identification"]["brand"] == "Levi's"
    assert 1 <= len(body["listing"]["tags"]) <= 6
    assert body["pricing"]["currency"] == "PLN"
    assert body["pricing"]["method"] == "ai_estimate"
    assert body["pricing"]["recommended"] > 0


def test_analyze_english_for_us_market(client):
    r = client.post("/api/analyze", files=[("images", ("a.jpg", _jpeg(), "image/jpeg"))],
                    data={"platform": "ebay", "market": "US", "condition": "good"})
    assert r.status_code == 200
    assert r.json()["pricing"]["currency"] == "USD"
    assert "jeans" in r.json()["listing"]["title"].lower()


def test_rejects_non_image(client):
    r = client.post("/api/analyze", files=[("images", ("a.txt", b"hello", "text/plain"))])
    assert r.status_code == 415


def test_rejects_too_many_images(client):
    files = [("images", (f"{i}.jpg", _jpeg(10, 10), "image/jpeg")) for i in range(5)]
    assert client.post("/api/analyze", files=files).status_code == 400


def test_rejects_bad_platform(client):
    r = client.post("/api/analyze", files=[("images", ("a.jpg", _jpeg(), "image/jpeg"))], data={"platform": "allegro"})
    assert r.status_code == 422


def test_extract_json_from_fenced_text():
    assert _extract_json('Oto wynik:\n```json\n{"a": 1}\n```') == {"a": 1}


def test_parse_result_normalizes_tags_and_requires_name():
    res = parse_result({
        "identification": {"name": "X", "confidence": "1.7", "attributes": {"kolor": "czarny", "rozmiar": None}},
        "listing": {"title": "T", "description": "D", "tags": ["#Buty", "buty", " Nike  Air ", "a", "b", "c", "d"]},
    })
    assert res.identification.confidence == 1.0
    assert res.identification.attributes == {"kolor": "czarny"}
    assert res.identification.search_query == "X"
    assert res.listing.tags == ["buty", "nike air", "a", "b", "c", "d"]
    with pytest.raises(AIError):
        parse_result({"identification": {}})


def test_healthz(client):
    assert client.get("/healthz").json() == {"status": "ok"}


def test_gemini_falls_back_when_model_retired():
    import asyncio
    import httpx
    from app.ai import GeminiProvider, ImageInput

    calls = []

    def handler(request):
        calls.append(request.url.path)
        if "gemini-old" in request.url.path:
            return httpx.Response(404, json={"error": {"code": 404, "message": "This model is no longer available"}})
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text":
            '{"identification": {"name": "Funko Pop Judy Jetson"}, "listing": {"title": "T", "description": "D", "tags": ["funko"]}}'}]}}]})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            return await GeminiProvider("k", "gemini-old", c).analyze([ImageInput(b"x", "image/jpeg")], "p")

    res = asyncio.run(run())
    assert res.identification.name == "Funko Pop Judy Jetson"
    assert len(calls) == 2 and "gemini-3.5-flash-lite" in calls[1]


def test_gemini_error_message_is_short():
    import asyncio
    import httpx
    import pytest
    from app.ai import AIError, GeminiProvider, ImageInput

    def handler(request):
        return httpx.Response(400, json={"error": {"code": 400, "message": "x" * 500}})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            await GeminiProvider("k", "m", c).analyze([ImageInput(b"x", "image/jpeg")], "p")

    with pytest.raises(AIError) as e:
        asyncio.run(run())
    assert len(str(e.value)) < 200
