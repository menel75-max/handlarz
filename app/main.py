"""Handlarz – API (FastAPI) + serwowanie aplikacji PWA."""
from __future__ import annotations

import io
import time
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from PIL import Image, ImageOps, UnidentifiedImageError

from .ai import AIError, ImageInput, build_prompt, make_provider
from .config import get_settings
from .models import CONDITION_LABELS, MARKETS, AnalyzeResponse, Condition, Market, Platform
from .pricing import analyze_prices

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
MAX_SIDE = 1600


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.http = httpx.AsyncClient()
    yield
    await app.state.http.aclose()


app = FastAPI(title="Handlarz", version="0.1.0", lifespan=lifespan)


def normalize_image(raw: bytes) -> ImageInput:
    """Obraca wg EXIF, zmniejsza do MAX_SIDE i koduje jako JPEG (mniej danych = szybciej)."""
    try:
        img = Image.open(io.BytesIO(raw))
        img = ImageOps.exif_transpose(img)
    except (UnidentifiedImageError, OSError) as exc:
        raise HTTPException(415, "Nieobsługiwany format zdjęcia. Użyj JPEG, PNG lub WebP.") from exc
    if img.mode not in ("RGB", "L"):
        img = img.convert("RGB")
    img.thumbnail((MAX_SIDE, MAX_SIDE))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=85, optimize=True)
    return ImageInput(data=buf.getvalue(), mime="image/jpeg")


@app.get("/healthz", include_in_schema=False)
async def healthz():
    return {"status": "ok"}


@app.get("/api/config")
async def config():
    s = get_settings()
    return {
        "provider": s.ai_provider,
        "web_prices": bool(s.serpapi_key),
        "max_images": s.max_images,
        "markets": {k: v["currency"] for k, v in MARKETS.items()},
        "conditions": CONDITION_LABELS,
    }


@app.post("/api/analyze", response_model=AnalyzeResponse)
async def analyze(
    images: list[UploadFile] = File(..., description="1–N zdjęć tego samego przedmiotu"),
    platform: Platform = Form("vinted"),
    market: Market = Form("PL"),
    condition: Condition = Form("very_good"),
    notes: str = Form("", max_length=500),
):
    settings = get_settings()
    started = time.perf_counter()

    if not images:
        raise HTTPException(400, "Dodaj co najmniej jedno zdjęcie.")
    if len(images) > settings.max_images:
        raise HTTPException(400, f"Maksymalnie {settings.max_images} zdjęcia.")

    prepared: list[ImageInput] = []
    for up in images:
        raw = await up.read()
        if len(raw) > settings.max_image_bytes:
            raise HTTPException(413, "Zdjęcie jest za duże.")
        if raw:
            prepared.append(normalize_image(raw))
    if not prepared:
        raise HTTPException(400, "Przesłane pliki są puste.")

    client: httpx.AsyncClient = app.state.http
    try:
        provider = make_provider(settings, client)
        result = await provider.analyze(prepared, build_prompt(platform, market, condition, notes))
    except AIError as exc:
        raise HTTPException(502, str(exc)) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(504, f"Błąd połączenia z silnikiem AI: {exc}") from exc

    pricing = await analyze_prices(
        client, settings.serpapi_key, result.identification.search_query,
        market, condition, result.estimate,
    )
    return AnalyzeResponse(
        identification=result.identification,
        listing=result.listing,
        pricing=pricing,
        platform=platform,
        market=market,
        condition=condition,
        provider=provider.name,
        elapsed_ms=int((time.perf_counter() - started) * 1000),
    )


# --- PWA: service worker i manifest muszą być w katalogu głównym (zakres "/") ---
@app.get("/sw.js", include_in_schema=False)
async def service_worker():
    return FileResponse(STATIC_DIR / "sw.js", media_type="application/javascript",
                        headers={"Service-Worker-Allowed": "/", "Cache-Control": "no-cache"})


@app.get("/manifest.webmanifest", include_in_schema=False)
async def manifest():
    return FileResponse(STATIC_DIR / "manifest.webmanifest", media_type="application/manifest+json")


app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
