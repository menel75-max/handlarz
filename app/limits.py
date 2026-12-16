"""Dzienne limity ogłoszeń, kody wsparcia i tryb twórcy.

Plany:
- free      – bez kodu: FREE_DAILY_LIMIT ogłoszeń dziennie na urządzenie (dodatkowo luźny limit na IP).
- supporter – kod wsparcia (np. po postawieniu kawy): SUPPORTER_DAILY_LIMIT dziennie, kod ważny N dni.
- creator   – hasło administratora (ADMIN_KEY) wpisane jako kod: bez limitu.

Kody wsparcia są bezstanowe: zawierają datę ważności i są podpisane HMAC-iem (CODE_SECRET),
więc nie wymagają bazy danych. Unieważnienie pojedynczego kodu: dopisz go do REVOKED_CODES.

Liczniki trzymane są w Redisie (REDIS_URL, np. Render Key Value) lub – bez niego – w pamięci procesu
(zerują się przy restarcie / uśpieniu darmowej instancji).
"""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Literal, Protocol
from zoneinfo import ZoneInfo

from fastapi import Request
from pydantic import BaseModel

from .config import Settings

PlanKind = Literal["free", "supporter", "creator"]

# Crockford Base32 – bez liter łatwych do pomylenia (I, L, O, U)
_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_DECODE = {c: i for i, c in enumerate(_ALPHABET)}
_DECODE.update({"O": 0, "I": 1, "L": 1})
_EPOCH = date(2026, 1, 1)
_TIER_SUPPORTER = 1
_DEVICE_RE = re.compile(r"^[A-Za-z0-9-]{8,64}$")
MAX_FAILED_ATTEMPTS_PER_HOUR = 10


class Quota(BaseModel):
    plan: PlanKind
    limit: int | None  # None = bez limitu
    used: int
    remaining: int | None
    expires: str | None = None  # data ważności kodu (ISO)
    resets_at: str  # najbliższa północ (ISO, czas lokalny)


class LimitError(Exception):
    """Błąd zwracany klientowi jako JSON (code + message)."""

    def __init__(self, status: int, code: str, message: str, quota: Quota | None = None):
        super().__init__(message)
        self.status, self.code, self.message, self.quota = status, code, message, quota

    def as_detail(self) -> dict:
        d = {"code": self.code, "message": self.message}
        if self.quota:
            d["quota"] = self.quota.model_dump()
        return d


# ---------------------------------------------------------------- kody wsparcia
def _b32encode(data: bytes) -> str:
    n, bits, out = int.from_bytes(data, "big"), len(data) * 8, []
    for shift in range(bits - 5, -1, -5):
        out.append(_ALPHABET[(n >> shift) & 31])
    return "".join(out)


def _b32decode(text: str, nbytes: int) -> bytes:
    n = 0
    for ch in text:
        n = (n << 5) | _DECODE[ch]
    return n.to_bytes(nbytes, "big")


def normalize_code(code: str) -> str:
    return re.sub(r"[^0-9A-Z]", "", code.upper())


def format_code(raw: str) -> str:
    return "-".join(raw[i : i + 4] for i in range(0, len(raw), 4))


def _sign(secret: str, payload: bytes) -> bytes:
    return hmac.new(secret.encode(), b"handlarz-code:" + payload, hashlib.sha256).digest()[:5]


def generate_code(secret: str, expires: date) -> str:
    """Kod: 1 B typ + 2 B dzień ważności + 2 B losowe + 5 B podpisu = 16 znaków."""
    days = (expires - _EPOCH).days
    if not 0 <= days < 65536:
        raise ValueError("Nieprawidłowa data ważności")
    payload = bytes([_TIER_SUPPORTER]) + days.to_bytes(2, "big") + secrets.token_bytes(2)
    return format_code(_b32encode(payload + _sign(secret, payload)))


@dataclass
class DecodedCode:
    key: str  # stały identyfikator kodu (do liczników)
    expires: date


def decode_code(secret: str, code: str) -> DecodedCode | None:
    raw = normalize_code(code)
    if len(raw) != 16 or any(c not in _DECODE for c in raw):
        return None
    data = _b32decode(raw, 10)
    payload, sig = data[:5], data[5:]
    if not secret or not hmac.compare_digest(sig, _sign(secret, payload)) or payload[0] != _TIER_SUPPORTER:
        return None
    expires = _EPOCH + timedelta(days=int.from_bytes(payload[1:3], "big"))
    return DecodedCode(key=raw, expires=expires)


# ---------------------------------------------------------------- liczniki
class CounterStore(Protocol):
    async def incr(self, key: str, ttl: int) -> int: ...
    async def decr(self, key: str) -> None: ...
    async def get(self, key: str) -> int: ...
    async def close(self) -> None: ...


class MemoryStore:
    def __init__(self) -> None:
        self._data: dict[str, tuple[int, float]] = {}

    def _purge(self) -> None:
        now = time.time()
        if len(self._data) > 5000:
            self._data = {k: v for k, v in self._data.items() if v[1] > now}

    async def incr(self, key: str, ttl: int) -> int:
        self._purge()
        value, exp = self._data.get(key, (0, 0))
        if exp <= time.time():
            value, exp = 0, time.time() + ttl
        value += 1
        self._data[key] = (value, exp)
        return value

    async def decr(self, key: str) -> None:
        if key in self._data:
            value, exp = self._data[key]
            self._data[key] = (max(0, value - 1), exp)

    async def get(self, key: str) -> int:
        value, exp = self._data.get(key, (0, 0))
        return value if exp > time.time() else 0

    async def close(self) -> None:
        pass


class RedisStore:
    def __init__(self, url: str) -> None:
        import redis.asyncio as redis  # import tylko, gdy Redis jest używany

        self._r = redis.from_url(url, decode_responses=True, socket_timeout=3)

    async def incr(self, key: str, ttl: int) -> int:
        async with self._r.pipeline(transaction=True) as p:
            p.incr(key)
            p.expire(key, ttl, nx=True)
            value, _ = await p.execute()
        return int(value)

    async def decr(self, key: str) -> None:
        await self._r.decr(key)

    async def get(self, key: str) -> int:
        return int(await self._r.get(key) or 0)

    async def close(self) -> None:
        await self._r.aclose()


def make_store(settings: Settings) -> CounterStore:
    return RedisStore(settings.redis_url) if settings.redis_url else MemoryStore()


# ---------------------------------------------------------------- logika limitów
@dataclass
class Plan:
    kind: PlanKind
    limit: int | None
    counter_key: str
    ip_key: str | None = None
    ip_limit: int | None = None
    expires: date | None = None


class Limits:
    def __init__(self, settings: Settings, store: CounterStore):
        self.s, self.store = settings, store
        self.tz = ZoneInfo(settings.timezone)

    # --- czas
    def _now(self) -> datetime:
        return datetime.now(self.tz)

    def _day(self) -> str:
        return self._now().date().isoformat()

    def _midnight(self) -> datetime:
        return datetime.combine(self._now().date() + timedelta(days=1), datetime.min.time(), self.tz)

    def _ttl(self) -> int:
        return int((self._midnight() - self._now()).total_seconds()) + 3600

    # --- identyfikacja
    @staticmethod
    def client_ip(request: Request) -> str:
        return request.client.host if request.client else "unknown"

    def is_admin(self, value: str | None) -> bool:
        return bool(self.s.admin_key and value and hmac.compare_digest(value.strip(), self.s.admin_key))

    async def _check_failures(self, ip: str) -> None:
        hour = self._now().strftime("%Y%m%d%H")
        if await self.store.get(f"fail:{hour}:{ip}") >= MAX_FAILED_ATTEMPTS_PER_HOUR:
            raise LimitError(429, "too_many_attempts", "Zbyt wiele błędnych prób. Spróbuj ponownie za godzinę.")

    async def register_failure(self, ip: str) -> None:
        hour = self._now().strftime("%Y%m%d%H")
        await self.store.incr(f"fail:{hour}:{ip}", 3700)

    async def resolve(self, request: Request) -> Plan:
        code = (request.headers.get("x-access-code") or "").strip()
        device = (request.headers.get("x-device-id") or "").strip()
        ip = self.client_ip(request)
        day = self._day()

        if code:
            await self._check_failures(ip)
            if self.is_admin(code):
                return Plan("creator", None, f"use:{day}:creator")
            decoded = decode_code(self.s.code_secret, code)
            if decoded is None or decoded.key in self.s.revoked_codes:
                await self.register_failure(ip)
                raise LimitError(400, "invalid_code", "Nieprawidłowy kod. Sprawdź, czy został poprawnie przepisany.")
            if decoded.expires < self._now().date():
                raise LimitError(400, "expired_code",
                                 f"Kod wygasł {decoded.expires.strftime('%d.%m.%Y')}. Postaw kawę, aby otrzymać nowy.")
            return Plan("supporter", self.s.supporter_daily_limit, f"use:{day}:code:{decoded.key}",
                        expires=decoded.expires)

        who = f"dev:{device}" if _DEVICE_RE.match(device) else f"ip:{ip}"
        return Plan("free", self.s.free_daily_limit, f"use:{day}:{who}",
                    ip_key=f"use:{day}:ipfree:{ip}", ip_limit=self.s.free_ip_daily_limit)

    # --- limity
    async def quota(self, plan: Plan, used: int | None = None) -> Quota:
        if used is None:
            used = await self.store.get(plan.counter_key)
        remaining = None if plan.limit is None else max(0, plan.limit - used)
        if plan.ip_key and plan.ip_limit is not None and remaining:
            ip_left = max(0, plan.ip_limit - await self.store.get(plan.ip_key))
            remaining = min(remaining, ip_left)
        return Quota(plan=plan.kind, limit=plan.limit, used=used, remaining=remaining,
                     expires=plan.expires.isoformat() if plan.expires else None,
                     resets_at=self._midnight().isoformat())

    async def reserve(self, plan: Plan) -> Quota:
        """Zajmuje jedno ogłoszenie z limitu (przed wywołaniem AI). Rzuca LimitError po przekroczeniu."""
        ttl = self._ttl()
        used = await self.store.incr(plan.counter_key, ttl)
        if plan.limit is not None and used > plan.limit:
            await self.store.decr(plan.counter_key)
            q = await self.quota(plan, used - 1)
            raise LimitError(429, "daily_limit", self._limit_message(plan), q)
        if plan.ip_key and plan.ip_limit is not None:
            ip_used = await self.store.incr(plan.ip_key, ttl)
            if ip_used > plan.ip_limit:
                await self.store.decr(plan.ip_key)
                await self.store.decr(plan.counter_key)
                q = await self.quota(plan, used - 1)
                q.remaining = 0
                raise LimitError(429, "daily_limit", self._limit_message(plan), q)
        await self.store.incr(f"stats:{self._day()}:{plan.kind}", ttl + 86400 * 30)
        return await self.quota(plan, used)

    async def release(self, plan: Plan) -> None:
        """Oddaje ogłoszenie do limitu, gdy analiza się nie udała."""
        await self.store.decr(plan.counter_key)
        if plan.ip_key:
            await self.store.decr(plan.ip_key)
        await self.store.decr(f"stats:{self._day()}:{plan.kind}")

    def _limit_message(self, plan: Plan) -> str:
        if plan.kind == "supporter":
            return f"Wykorzystano dzisiejsze {plan.limit} ogłoszeń z kodem wsparcia. Limit odnowi się o północy."
        return f"Wykorzystano dzisiejsze {plan.limit} darmowe ogłoszenia. Limit odnowi się o północy."

    async def stats(self, days: int = 7) -> list[dict]:
        out = []
        today = self._now().date()
        for i in range(days):
            d = (today - timedelta(days=i)).isoformat()
            row = {"day": d}
            for kind in ("free", "supporter", "creator"):
                row[kind] = await self.store.get(f"stats:{d}:{kind}")
            out.append(row)
        return out
