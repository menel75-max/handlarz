import asyncio
import io
import shutil
import socket
import subprocess
import time
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.limits import MemoryStore, RedisStore, decode_code, generate_code, normalize_code

SECRET = "test-secret"
ADMIN = "tajne-haslo-tworcy"


def _jpeg():
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), (10, 20, 30)).save(buf, "JPEG")
    return buf.getvalue()


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "demo")
    monkeypatch.setenv("SERPAPI_KEY", "")
    monkeypatch.setenv("REDIS_URL", "")
    monkeypatch.setenv("ADMIN_KEY", ADMIN)
    monkeypatch.setenv("CODE_SECRET", SECRET)
    monkeypatch.setenv("FREE_DAILY_LIMIT", "5")
    monkeypatch.setenv("SUPPORTER_DAILY_LIMIT", "7")
    from app.main import app
    with TestClient(app) as c:
        yield c


def analyze(client, headers):
    return client.post("/api/analyze", files=[("images", ("a.jpg", _jpeg(), "image/jpeg"))], headers=headers)


DEV = {"X-Device-Id": "device-aaaa-1111"}


# --- kody
def test_code_roundtrip_and_format():
    exp = date(2027, 1, 15)
    code = generate_code(SECRET, exp)
    assert len(code) == 19 and code.count("-") == 3
    d = decode_code(SECRET, code)
    assert d and d.expires == exp
    # wielkość liter, spacje i pomylone litery O/I/L nie przeszkadzają
    assert decode_code(SECRET, code.lower().replace("-", " ")) is not None


def test_code_tampering_and_wrong_secret_rejected():
    code = generate_code(SECRET, date(2027, 1, 15))
    raw = normalize_code(code)
    flipped = raw[:5] + ("A" if raw[5] != "A" else "B") + raw[6:]
    assert decode_code(SECRET, flipped) is None
    assert decode_code("inny-sekret", code) is None
    assert decode_code(SECRET, "ABCD-EFGH") is None
    assert decode_code("", code) is None


def test_codes_are_unique():
    codes = {generate_code(SECRET, date(2027, 1, 1)) for _ in range(200)}
    assert len(codes) > 190


# --- plan darmowy
def test_free_limit_5_then_429_with_support_info(client):
    for i in range(5):
        r = analyze(client, DEV)
        assert r.status_code == 200, r.text
        assert r.json()["quota"]["remaining"] == 4 - i
    r = analyze(client, DEV)
    assert r.status_code == 429
    d = r.json()["detail"]
    assert d["code"] == "daily_limit" and d["quota"]["remaining"] == 0
    # inne urządzenie ma własny limit
    assert analyze(client, {"X-Device-Id": "device-bbbb-2222"}).status_code == 200
    assert client.get("/api/quota", headers=DEV).json()["remaining"] == 0


def test_failed_analysis_does_not_consume_limit(client):
    r = client.post("/api/analyze", files=[("images", ("a.txt", b"x", "text/plain"))], headers=DEV)
    assert r.status_code == 415
    assert client.get("/api/quota", headers=DEV).json()["used"] == 0


def test_ip_cap_blocks_device_id_rotation(client, monkeypatch):
    from app.main import app
    app.state.limits.s = app.state.limits.s.__class__(**{**app.state.limits.s.__dict__, "free_ip_daily_limit": 3})
    for i in range(3):
        assert analyze(client, {"X-Device-Id": f"rotating-device-{i:04d}"}).status_code == 200
    assert analyze(client, {"X-Device-Id": "rotating-device-9999"}).status_code == 429


# --- kod wsparcia
def test_supporter_code_unlocks_higher_limit(client):
    for _ in range(5):
        analyze(client, DEV)
    assert analyze(client, DEV).status_code == 429
    code = client.post("/api/admin/codes", json={"days": 30, "count": 1},
                       headers={"X-Admin-Key": ADMIN}).json()["codes"][0]
    h = {**DEV, "X-Access-Code": code}
    q = client.get("/api/quota", headers=h).json()
    assert q["plan"] == "supporter" and q["limit"] == 7 and q["remaining"] == 7
    for _ in range(7):
        assert analyze(client, h).status_code == 200
    r = analyze(client, h)
    assert r.status_code == 429 and r.json()["detail"]["quota"]["plan"] == "supporter"


def test_invalid_and_expired_codes(client):
    r = client.get("/api/quota", headers={**DEV, "X-Access-Code": "AAAA-BBBB-CCCC-DDDD"})
    assert r.status_code == 400 and r.json()["detail"]["code"] == "invalid_code"
    old = generate_code(SECRET, date.today() - timedelta(days=2))
    r = client.get("/api/quota", headers={**DEV, "X-Access-Code": old})
    assert r.status_code == 400 and r.json()["detail"]["code"] == "expired_code"


def test_revoked_code(client, monkeypatch):
    code = generate_code(SECRET, date.today() + timedelta(days=5))
    from app.main import app
    app.state.limits.s = app.state.limits.s.__class__(
        **{**app.state.limits.s.__dict__, "revoked_codes": frozenset({normalize_code(code)})})
    assert client.get("/api/quota", headers={"X-Access-Code": code}).status_code == 400


def test_bruteforce_lockout(client):
    for _ in range(10):
        client.get("/api/quota", headers={"X-Access-Code": "ZZZZ-ZZZZ-ZZZZ-ZZZZ"})
    r = client.get("/api/quota", headers={"X-Access-Code": ADMIN})
    assert r.status_code == 429 and r.json()["detail"]["code"] == "too_many_attempts"


# --- twórca
def test_creator_unlimited(client):
    h = {**DEV, "X-Access-Code": ADMIN}
    for _ in range(12):
        assert analyze(client, h).status_code == 200
    q = client.get("/api/quota", headers=h).json()
    assert q["plan"] == "creator" and q["limit"] is None and q["remaining"] is None


def test_admin_endpoints_require_key(client):
    assert client.get("/api/admin/stats").status_code == 401
    assert client.get("/api/admin/stats", headers={"X-Admin-Key": "zle"}).status_code == 401
    analyze(client, DEV)
    s = client.get("/api/admin/stats", headers={"X-Admin-Key": ADMIN}).json()
    assert s["days"][0]["free"] == 1 and s["storage"] == "memory"
    assert client.post("/api/admin/codes", json={"days": 999}, headers={"X-Admin-Key": ADMIN}).status_code == 422
    assert client.get("/admin").status_code == 200


def test_admin_disabled_without_key(monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "demo")
    monkeypatch.setenv("ADMIN_KEY", "")
    monkeypatch.setenv("CODE_SECRET", "")
    from app.main import app
    with TestClient(app) as c:
        assert c.get("/api/admin/stats", headers={"X-Admin-Key": ""}).status_code == 503
        assert c.get("/api/config").json()["codes_enabled"] is False
        # bez ADMIN_KEY nikt nie wejdzie w tryb twórcy pustym kodem
        assert c.get("/api/quota", headers={"X-Access-Code": " "}).json()["plan"] == "free"


# --- magazyny liczników
async def _exercise(store):
    assert await store.incr("k", 60) == 1
    assert await store.incr("k", 60) == 2
    await store.decr("k")
    assert await store.get("k") == 1
    assert await store.get("brak") == 0
    await store.close()


def test_memory_store():
    asyncio.run(_exercise(MemoryStore()))


def test_redis_store():
    if not shutil.which("redis-server"):
        pytest.skip("brak redis-server")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    proc = subprocess.Popen(["redis-server", "--port", str(port), "--save", "", "--appendonly", "no"],
                            stdout=subprocess.DEVNULL)
    try:
        for _ in range(50):
            try:
                socket.create_connection(("127.0.0.1", port), 0.1).close()
                break
            except OSError:
                time.sleep(0.1)
        asyncio.run(_exercise(RedisStore(f"redis://127.0.0.1:{port}/0")))
    finally:
        proc.terminate()
        proc.wait()
