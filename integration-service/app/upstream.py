"""Klien upstream bersama untuk semua adaptor (AGENTS.md bagian 6).

- Timeout per panggilan, satu kali ulang dengan jitter bila timeout, gangguan jaringan, atau 5xx. 4xx tidak diulang.
- Respons terakhir yang berhasil disimpan per kunci. Dalam TTL dipakai langsung; setelah TTL dipakai hanya bila
  upstream gagal, dengan tanda stale.
- Mode tiruan (mock) menghasilkan data dalam format kontrak upstream itu sendiri.
- Setiap panggilan lintas kelompok dicatat satu baris: waktu, layanan, metode, path, status, ms, percobaan, mode.
"""
import asyncio
import hashlib
import logging
import random
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Optional

import httpx

log = logging.getLogger("outbound")


@dataclass
class Result:
    body: dict
    source: str = "live"
    stale: bool = False

    @property
    def data(self) -> Any:
        return self.body.get("data")

    @property
    def meta(self) -> dict:
        return self.body.get("meta") or {}


class UpstreamDown(Exception):
    def __init__(self, name: str):
        super().__init__(f"{name} tidak dapat dihubungi")
        self.name = name


class UpstreamRejected(Exception):
    """Upstream menjawab 4xx: kesalahan permintaan, bukan gangguan. Tidak diulang dan tidak memakai cache."""

    def __init__(self, name: str, status: int, code: str, message: str):
        super().__init__(message)
        self.name, self.status, self.code, self.message = name, status, code, message


@dataclass
class _Entry:
    at: float
    body: dict


@dataclass
class Upstream:
    name: str
    base_url: str
    api_key: str
    mock: bool
    mock_handler: Optional[Callable[[str, str, dict, Optional[dict], dict], dict]] = None
    timeout_s: float = 5.0
    client: Optional[httpx.AsyncClient] = None
    forced_down: bool = False
    cache: Dict[str, _Entry] = field(default_factory=dict)
    last_ok_at: Optional[float] = None
    last_error_at: Optional[float] = None
    max_cache: int = 500

    def status(self) -> dict:
        return {
            "mode": "mock" if self.mock else "live",
            "base_url": self.base_url,
            "api_key_set": bool(self.api_key),
            "forced_down": self.forced_down,
            "last_ok_at": self.last_ok_at,
            "last_error_at": self.last_error_at,
            "cached_entries": len(self.cache),
        }

    async def get(self, path: str, params: Optional[dict] = None, headers: Optional[dict] = None,
                  ttl: float = 60, cache_scope: str = "") -> Result:
        return await self.request("GET", path, params=params, headers=headers, ttl=ttl, cache_scope=cache_scope)

    async def post(self, path: str, body: dict, headers: Optional[dict] = None, ttl: float = 60,
                   cache_scope: str = "") -> Result:
        return await self.request("POST", path, json=body, headers=headers, ttl=ttl, cache_scope=cache_scope)

    def _key(self, method: str, path: str, params: Optional[dict], json: Optional[dict], scope: str) -> str:
        raw = f"{method} {path} {sorted((params or {}).items())} {sorted((json or {}).items(), key=str)} {scope}"
        return hashlib.sha256(raw.encode()).hexdigest()

    def _store(self, key: str, body: dict) -> None:
        if len(self.cache) >= self.max_cache:
            oldest = min(self.cache, key=lambda k: self.cache[k].at)
            del self.cache[oldest]
        self.cache[key] = _Entry(time.monotonic(), body)

    async def request(self, method: str, path: str, params: Optional[dict] = None, json: Optional[dict] = None,
                      headers: Optional[dict] = None, ttl: float = 60, cache_scope: str = "") -> Result:
        params = {k: v for k, v in (params or {}).items() if v is not None}
        key = self._key(method, path, params, json, cache_scope)
        cached = self.cache.get(key)
        if cached and time.monotonic() - cached.at < ttl and not self.forced_down:
            return Result(cached.body, "mock" if self.mock else "live", False)

        try:
            body = await (self._call_mock(method, path, params, json, headers) if self.mock
                          else self._call_live(method, path, params, json, headers))
        except UpstreamDown:
            self.last_error_at = time.time()
            if cached:
                return Result(cached.body, "mock" if self.mock else "live", True)
            raise
        self.last_ok_at = time.time()
        self._store(key, body)
        return Result(body, "mock" if self.mock else "live", False)

    async def _call_mock(self, method, path, params, json, headers) -> dict:
        start = time.monotonic()
        if self.forced_down:
            self._log(method, path, 503, start, 1, "mock")
            raise UpstreamDown(self.name)
        try:
            body = self.mock_handler(method, path, params, json, headers or {})
        except UpstreamRejected as exc:
            self._log(method, path, exc.status, start, 1, "mock")
            raise
        self._log(method, path, 200, start, 1, "mock")
        return body

    async def _call_live(self, method, path, params, json, headers) -> dict:
        hdrs = {"Accept": "application/json"}
        if self.api_key and not (headers and "Authorization" in headers):
            hdrs["X-API-Key"] = self.api_key
        hdrs.update(headers or {})
        url = f"{self.base_url}{path}"
        if self.client is None:  # serverless (Vercel) bisa memanggil tanpa lifespan; buat klien saat dibutuhkan
            self.client = httpx.AsyncClient(follow_redirects=False)
        for attempt in (1, 2):
            start = time.monotonic()
            if self.forced_down:
                self._log(method, path, 503, start, attempt, "live")
                raise UpstreamDown(self.name)
            try:
                resp = await self.client.request(method, url, params=params, json=json, headers=hdrs,
                                                 timeout=self.timeout_s)
            except httpx.HTTPError:
                self._log(method, path, 0, start, attempt, "live")
                if attempt == 1:
                    await asyncio.sleep(0.2 + random.random() * 0.3)
                    continue
                raise UpstreamDown(self.name)
            self._log(method, path, resp.status_code, start, attempt, "live")
            if resp.status_code >= 500:
                if attempt == 1:
                    await asyncio.sleep(0.2 + random.random() * 0.3)
                    continue
                raise UpstreamDown(self.name)
            try:
                body = resp.json()
            except ValueError:
                raise UpstreamDown(self.name)
            if resp.status_code >= 400:
                err = body.get("error", {}) if isinstance(body, dict) else {}
                raise UpstreamRejected(self.name, resp.status_code, err.get("code", "upstream_error"),
                                       err.get("message", f"{self.name} menolak permintaan"))
            if not isinstance(body, dict) or "data" not in body:
                raise UpstreamDown(self.name)
            return body
        raise UpstreamDown(self.name)

    def _log(self, method: str, path: str, status: int, start: float, attempt: int, mode: str) -> None:
        ms = int((time.monotonic() - start) * 1000)
        log.info('service="%s" method="%s" path="%s" status=%s ms=%s attempt=%s mode="%s"',
                 self.name, method, path, status, ms, attempt, mode)
