"""Handlarz – API (FastAPI) + serwowanie aplikacji PWA."""
from __future__ import annotations

import io
import time
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from datetime import timedelta

from fastapi import FastAPI, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field
from fastapi.staticfiles import StaticFiles
from PIL import Image, ImageOps, UnidentifiedImageError

from .ai import AIError, ImageInput, build_prompt, make_provider
from .config import get_settings
from .limits import LimitError, Limits, generate_code, make_store
from .models import CONDITION_LABELS, MARKETS, AnalyzeResponse, Condition, Market, Platform
from .pricing import analyze_prices

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
MAX_SIDE = 1600


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    app.state.http = httpx.AsyncClient()
    app.state.limits = Limits(settings, make_store(settings))
    yield
    await app.state.limits.store.close()
    await app.state.http.aclose()


app = FastAPI(title="Handlarz", version="0.2.0", lifespan=lifespan)


@app.exception_handler(LimitError)
async def limit_error_handler(request: Request, exc: LimitError):
    return JSONResponse(status_code=exc.status, content={"detail": exc.as_detail()})


def limits() -> Limits:
    return app.state.limits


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
        "support_url": s.support_url,
        "free_daily_limit": s.free_daily_limit,
        "supporter_daily_limit": s.supporter_daily_limit,
        "supporter_code_days": s.supporter_code_days,
        "codes_enabled": bool(s.code_secret),
    }


@app.get("/api/quota")
async def quota(request: Request):
    """Stan dziennego limitu dla urządzenia / kodu (nagłówki X-Device-Id, X-Access-Code)."""
    plan = await limits().resolve(request)
    return (await limits().quota(plan)).model_dump()


@app.post("/api/analyze", response_model=AnalyzeResponse)
async def analyze(
    request: Request,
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

    plan = await limits().resolve(request)
    quota_state = await limits().reserve(plan)  # 429, gdy limit wyczerpany

    client: httpx.AsyncClient = app.state.http
    try:
        provider = make_provider(settings, client)
        result = await provider.analyze(prepared, build_prompt(platform, market, condition, notes))
        pricing = await analyze_prices(
            client, settings.serpapi_key, result.identification.search_query,
            market, condition, result.estimate,
        )
    except AIError as exc:
        await limits().release(plan)  # nieudana analiza nie zużywa limitu
        raise HTTPException(502, str(exc)) from exc
    except httpx.HTTPError as exc:
        await limits().release(plan)
        raise HTTPException(504, f"Błąd połączenia z silnikiem AI: {exc}") from exc
    except Exception:
        await limits().release(plan)
        raise
    return AnalyzeResponse(
        identification=result.identification,
        listing=result.listing,
        pricing=pricing,
        platform=platform,
        market=market,
        condition=condition,
        provider=provider.name,
        elapsed_ms=int((time.perf_counter() - started) * 1000),
        quota=quota_state.model_dump(),
    )


# --- panel twórcy ---
class CodeRequest(BaseModel):
    days: int = Field(30, ge=1, le=366)
    count: int = Field(1, ge=1, le=20)


async def require_admin(request: Request, x_admin_key: str | None) -> None:
    lim = limits()
    ip = lim.client_ip(request)
    await lim._check_failures(ip)
    if not lim.s.admin_key:
        raise HTTPException(503, "Panel wyłączony: ustaw zmienną ADMIN_KEY na serwerze.")
    if not lim.is_admin(x_admin_key):
        await lim.register_failure(ip)
        raise HTTPException(401, "Nieprawidłowe hasło administratora.")


@app.get("/api/admin/stats")
async def admin_stats(request: Request, x_admin_key: str | None = Header(None)):
    await require_admin(request, x_admin_key)
    s = limits().s
    return {
        "days": await limits().stats(),
        "storage": "redis" if s.redis_url else "memory",
        "limits": {"free": s.free_daily_limit, "supporter": s.supporter_daily_limit,
                   "supporter_code_days": s.supporter_code_days},
    }


@app.post("/api/admin/codes")
async def admin_codes(body: CodeRequest, request: Request, x_admin_key: str | None = Header(None)):
    await require_admin(request, x_admin_key)
    lim = limits()
    expires = lim._now().date() + timedelta(days=body.days)
    return {
        "expires": expires.isoformat(),
        "daily_limit": lim.s.supporter_daily_limit,
        "codes": [generate_code(lim.s.code_secret, expires) for _ in range(body.count)],
    }


# --- PWA: service worker i manifest muszą być w katalogu głównym (zakres "/") ---
@app.get("/sw.js", include_in_schema=False)
async def service_worker():
    return FileResponse(STATIC_DIR / "sw.js", media_type="application/javascript",
                        headers={"Service-Worker-Allowed": "/", "Cache-Control": "no-cache"})


@app.get("/admin", include_in_schema=False)
async def admin_page():
    return FileResponse(STATIC_DIR / "admin.html", headers={"Cache-Control": "no-store"})


@app.get("/manifest.webmanifest", include_in_schema=False)
async def manifest():
    return FileResponse(STATIC_DIR / "manifest.webmanifest", media_type="application/manifest+json")


app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
