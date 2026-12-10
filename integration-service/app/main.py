"""Layanan Integrasi DonorKita (Tugas 3).

Menggabungkan DonorKita (kegiatan donor, undangan), KotaSiaga (risiko wilayah, cuaca, rute aman), dan
JelajahLokal (destinasi wisata) menjadi informasi perjalanan untuk pendonor. Berjalan di luar STB.
"""
import asyncio
import hashlib
import hmac
import logging
import uuid
from contextlib import asynccontextmanager
from typing import Optional

import httpx
from fastapi import Depends, FastAPI, Header, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import domain
from .adapters import mocks
from .adapters.donorkita import DonorKita
from .adapters.jelajahlokal import JelajahLokal
from .adapters.kotasiaga import KotaSiaga
from .config import Settings, settings as default_settings
from .envelope import ApiError, ok
from .upstream import Upstream, UpstreamDown, UpstreamRejected

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("access")


def build_app(settings: Settings = default_settings, transport: Optional[httpx.AsyncBaseTransport] = None) -> FastAPI:
    client_holder = {}

    def upstream(name, base, key, mock, handler) -> Upstream:
        return Upstream(name, base, key, mock, handler, settings.timeout_s)

    ups = {
        "donorkita": upstream("donorkita", settings.donorkita_base_url, settings.donorkita_api_key,
                              settings.mock_donorkita, mocks.donorkita),
        "kotasiaga": upstream("kotasiaga", settings.kotasiaga_base_url, settings.kotasiaga_api_key,
                              settings.mock_kotasiaga, mocks.kotasiaga),
        "jelajahlokal": upstream("jelajahlokal", settings.jelajahlokal_base_url, settings.jelajahlokal_api_key,
                                 settings.mock_jelajahlokal, mocks.jelajahlokal),
    }
    dk, ks, jl = DonorKita(ups["donorkita"]), KotaSiaga(ups["kotasiaga"]), JelajahLokal(ups["jelajahlokal"])

    @asynccontextmanager
    async def lifespan(_app):
        client = httpx.AsyncClient(transport=transport, follow_redirects=False)
        client_holder["c"] = client
        for u in ups.values():
            u.client = client
        yield
        await client.aclose()

    app = FastAPI(title="DonorKita Integration Service", version="1.0.0", lifespan=lifespan,
                  description="Layanan integrasi DonorKita × KotaSiaga × JelajahLokal (Tugas 3 II3160).")
    app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_methods=["GET", "POST"],
                       allow_headers=["Authorization", "X-API-Key", "Content-Type", "X-Request-ID"])
    app.state.upstreams = ups

    # ---------------- infrastruktur: request id, error envelope ----------------

    @app.middleware("http")
    async def request_id(request: Request, call_next):
        rid = request.headers.get("X-Request-ID") or uuid.uuid4().hex
        request.state.request_id = rid
        response = await call_next(request)
        response.headers["X-Request-ID"] = rid
        return response

    def _err(request: Request, status: int, code: str, message: str, headers=None):
        rid = getattr(request.state, "request_id", uuid.uuid4().hex)
        return JSONResponse({"error": {"code": code, "message": message, "request_id": rid}}, status, headers=headers)

    @app.exception_handler(ApiError)
    async def api_error(request: Request, exc: ApiError):
        return _err(request, exc.status, exc.code, exc.message)

    @app.exception_handler(UpstreamDown)
    async def upstream_down(request: Request, exc: UpstreamDown):
        return _err(request, 503, "upstream_unavailable", f"Layanan {exc.name} sedang tidak dapat dihubungi")

    @app.exception_handler(UpstreamRejected)
    async def upstream_rejected(request: Request, exc: UpstreamRejected):
        status = exc.status if exc.status in (401, 403, 404, 409, 422) else 502
        return _err(request, status, exc.code, exc.message)

    @app.exception_handler(RequestValidationError)
    async def validation(request: Request, exc: RequestValidationError):
        first = exc.errors()[0] if exc.errors() else {}
        where = ".".join(str(x) for x in first.get("loc", [])[1:])
        return _err(request, 422, "validation_error", f"{where}: {first.get('msg', 'input tidak valid')}")

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException):
        code = {404: "not_found", 405: "not_found"}.get(exc.status_code, "error")
        return _err(request, exc.status_code, code, "Endpoint tidak ditemukan" if code == "not_found" else str(exc.detail))

    @app.exception_handler(Exception)
    async def internal(request: Request, exc: Exception):
        logging.getLogger("error").exception("unhandled")
        return _err(request, 500, "internal_error", "Terjadi kesalahan di layanan integrasi")

    # ---------------- autentikasi pemanggil ----------------

    class Caller(BaseModel):
        kind: str  # "user" (JWT DonorKita) atau "key" (X-API-Key)
        token: Optional[str] = None
        user: Optional[dict] = None

    key_hashes = {hashlib.sha256(k.encode()).hexdigest() for k in settings.api_keys}

    async def caller(authorization: Optional[str] = Header(default=None),
                     x_api_key: Optional[str] = Header(default=None)) -> Caller:
        if authorization and authorization.lower().startswith("bearer "):
            token = authorization.split(" ", 1)[1].strip()
            try:
                r = await dk.me(token)
            except UpstreamRejected:
                raise ApiError(401, "invalid_token", "Token DonorKita tidak valid atau kedaluwarsa")
            return Caller(kind="user", token=token, user=r.data)
        if x_api_key:
            h = hashlib.sha256(x_api_key.encode()).hexdigest()
            if any(hmac.compare_digest(h, k) for k in key_hashes):
                return Caller(kind="key")
            raise ApiError(401, "invalid_api_key", "API key tidak valid")
        raise ApiError(401, "invalid_token", "Butuh header Authorization: Bearer <JWT DonorKita> atau X-API-Key")

    # ---------------- pembantu meta ----------------

    def tracker():
        return {name: {"source": "mock" if u.mock else "live", "stale": False, "available": True, "used": False}
                for name, u in ups.items()}

    def mark(t: dict, name: str, result=None, available: bool = True):
        t[name]["used"] = True
        t[name]["available"] = available
        if result is not None:
            t[name]["source"] = result.source
            t[name]["stale"] = t[name]["stale"] or result.stale

    async def area_for(t: dict, lat: float, lon: float, radius_m: int = 1000):
        try:
            area, reason, r = await ks.area(lat, lon, radius_m)
        except UpstreamDown:
            mark(t, "kotasiaga", available=False)
            return None, "kotasiaga_unavailable"
        mark(t, "kotasiaga", r)
        return area, reason

    async def route_for(t: dict, origin: Optional[dict], dest: dict):
        if not origin:
            return None, "origin_missing"
        try:
            plan, reason, r = await ks.safe_route(origin, dest)
        except UpstreamDown:
            mark(t, "kotasiaga", available=False)
            return None, "kotasiaga_unavailable"
        mark(t, "kotasiaga", r)
        return plan, reason

    async def nearby_for(t: dict, lat: float, lon: float, radius_m: int):
        try:
            items, r, used = await jl.near(lat, lon, radius_m)
        except UpstreamDown:
            mark(t, "jelajahlokal", available=False)
            return None, None
        mark(t, "jelajahlokal", r)
        return items, used

    async def feed_for(t: dict):
        """Umpan JelajahLokal (cache 300 detik) atau None bila tidak tersedia."""
        try:
            items, r = await jl.feed()
        except UpstreamDown:
            mark(t, "jelajahlokal", available=False)
            return None
        mark(t, "jelajahlokal", r)
        return items

    def origin_of(from_lat: Optional[float], from_lon: Optional[float]) -> Optional[dict]:
        if from_lat is None and from_lon is None:
            return None
        if from_lat is None or from_lon is None:
            raise ApiError(422, "validation_error", "from_lat dan from_lon harus diisi bersama")
        return {"lat": from_lat, "lon": from_lon}

    async def trip(t: dict, dest_lat: float, dest_lon: float, origin: Optional[dict], dest_radius_m: int) -> dict:
        (area, area_reason), (route, route_reason), (nearby, used_radius) = await asyncio.gather(
            area_for(t, dest_lat, dest_lon), route_for(t, origin, {"lat": dest_lat, "lon": dest_lon}),
            nearby_for(t, dest_lat, dest_lon, dest_radius_m))
        return {"area": area, "route": route, "nearby_destinations": nearby, "destinations_radius_m": used_radius,
                "advice": domain.travel_advice(area, route),
                "notes": [n for n in (area_reason, route_reason) if n and n != "origin_missing"]
                + (["jelajahlokal_unavailable"] if nearby is None else [])}

    # ---------------- endpoint ----------------

    @app.get("/health", summary="Cek layanan hidup")
    async def health():
        return {"status": "ok"}

    @app.get("/integration/status", summary="Mode dan kesegaran tiap upstream (tanpa rahasia)")
    async def integration_status():
        return {"data": {name: u.status() for name, u in ups.items()}}

    @app.get("/donation-events/nearby", summary="Kegiatan donor terdekat beserta risiko wilayah dan cuaca")
    async def events_nearby(lat: float = Query(ge=-90, le=90), lon: float = Query(ge=-180, le=180),
                            radius_m: int = Query(default=10000, ge=500, le=50000),
                            limit: int = Query(default=10, ge=1, le=20), who: Caller = Depends(caller)):
        t = tracker()
        events, r = await dk.events_near(lat, lon, radius_m, limit, who.token)
        mark(t, "donorkita", r)
        events = events[:limit]
        sem = asyncio.Semaphore(4)
        feed = await feed_for(t)  # satu kali per permintaan, dipakai untuk semua kegiatan

        async def enrich(e):
            async with sem:
                area, reason = await area_for(t, e["lat"], e["lon"])
            notes = [reason] if reason else []
            nearest = None
            if feed is None:
                notes.append("jelajahlokal_unavailable")
            else:
                nearest = jl.nearest_from(feed, e["lat"], e["lon"])
            return {**e, "area": area, "advice": domain.travel_advice(area, None),
                    "nearest_destination": nearest, "notes": notes}

        data = await asyncio.gather(*(enrich(e) for e in events))
        return ok(list(data), t, seq=int(r.meta.get("seq", 0)))

    @app.get("/destinations/nearby", summary="Destinasi wisata JelajahLokal di sekitar titik (lapisan peta)")
    async def destinations_nearby(lat: float = Query(ge=-90, le=90), lon: float = Query(ge=-180, le=180),
                                  radius_m: int = Query(default=25000, ge=500, le=50000),
                                  limit: int = Query(default=10, ge=1, le=30), who: Caller = Depends(caller)):
        t = tracker()
        try:
            items, r = await jl.around(lat, lon, radius_m, limit)
        except UpstreamDown:
            raise ApiError(503, "upstream_unavailable", "Layanan JelajahLokal sedang tidak tersedia")
        mark(t, "jelajahlokal", r)
        return ok(items, t)

    @app.get("/donation-events/{event_id}/trip",
             summary="Rencana perjalanan ke kegiatan donor: kondisi lokasi, rute aman, destinasi sekitar")
    async def event_trip(event_id: str, from_lat: Optional[float] = Query(default=None, ge=-90, le=90),
                         from_lon: Optional[float] = Query(default=None, ge=-180, le=180),
                         dest_radius_m: int = Query(default=3000, ge=500, le=10000), who: Caller = Depends(caller)):
        origin = origin_of(from_lat, from_lon)
        t = tracker()
        event, r = await dk.event(event_id, who.token)
        mark(t, "donorkita", r)
        body = await trip(t, event["lat"], event["lon"], origin, dest_radius_m)
        return ok({"event": event, **body}, t, seq=int(r.meta.get("seq", 0)))

    @app.get("/invitations/{invitation_id}/trip",
             summary="Rencana perjalanan untuk undangan donor (khusus pendonor, JWT DonorKita)")
    async def invitation_trip(invitation_id: str, from_lat: Optional[float] = Query(default=None, ge=-90, le=90),
                              from_lon: Optional[float] = Query(default=None, ge=-180, le=180),
                              dest_radius_m: int = Query(default=3000, ge=500, le=10000),
                              who: Caller = Depends(caller)):
        if who.kind != "user":
            raise ApiError(403, "forbidden", "Undangan hanya dapat dibuka oleh pendonor dengan JWT DonorKita")
        origin = origin_of(from_lat, from_lon)
        t = tracker()
        inv, r = await dk.invitation(invitation_id, who.token)
        mark(t, "donorkita", r)
        body = await trip(t, inv["lat"], inv["lon"], origin, dest_radius_m)
        return ok({"invitation": inv, **body}, t, seq=int(r.meta.get("seq", 0)))

    # ---------------- skenario demo ----------------

    class Scenario(BaseModel):
        name: str
        upstream: Optional[str] = None

    @app.post("/_mock/scenario", summary="Matikan satu upstream (demo stale) atau pulihkan")
    async def scenario(body: Scenario, x_api_key: Optional[str] = Header(default=None)):
        if not settings.mock_admin_api_key or not x_api_key or not hmac.compare_digest(
                x_api_key, settings.mock_admin_api_key):
            raise ApiError(401, "invalid_api_key", "API key admin mock tidak valid")
        if body.name == "upstream_down":
            if body.upstream not in ups:
                raise ApiError(422, "validation_error", "upstream harus donorkita, kotasiaga, atau jelajahlokal")
            ups[body.upstream].forced_down = True
        elif body.name == "recover":
            for u in ups.values():
                u.forced_down = False
        else:
            raise ApiError(422, "validation_error", "name harus upstream_down atau recover")
        return {"data": {name: u.forced_down for name, u in ups.items()}}

    return app


app = build_app()
