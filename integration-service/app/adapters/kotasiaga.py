"""Adaptor KotaSiaga (Smart City). Menerjemahkan /status dan /routes/safe menjadi KondisiArea dan RencanaRute."""
from typing import Optional

from ..upstream import Upstream, UpstreamRejected


def _round(x: float) -> float:
    return round(x, 3)  # sekitar 100 m, cukup untuk berbagi cache antar-kegiatan yang berdekatan


class KotaSiaga:
    def __init__(self, upstream: Upstream):
        self.up = upstream

    async def area(self, lat: float, lon: float, radius_m: int = 1000):
        """KondisiArea di sekitar titik, atau (None, alasan) bila titik di luar wilayah layanan."""
        try:
            r = await self.up.get("/status", {"lat": _round(lat), "lon": _round(lon), "radius_m": radius_m}, ttl=60)
        except UpstreamRejected as exc:
            if exc.status == 422:
                return None, "outside_service_area", None
            raise
        d = r.data or {}
        w = d.get("weather") or {}
        area = {"risk_level": d.get("risk_level"), "cell_id": d.get("cell_id"),
                "active_reports": d.get("active_reports", 0), "disaster_signals": d.get("disaster_signals", 0),
                "weather": {"condition": w.get("condition"), "temperature_c": w.get("temperature_c"),
                            "rain_mm_h": w.get("rain_mm_h"), "observed_at": w.get("observed_at")}}
        return area, None, r

    async def safe_route(self, origin: dict, destination: dict) -> tuple:
        try:
            r = await self.up.post("/routes/safe", {"origin": origin, "destination": destination, "alternatives": 3},
                                   ttl=120)
        except UpstreamRejected as exc:
            if exc.status == 422:
                return None, "outside_service_area", None
            raise
        d = r.data or {}
        routes = d.get("routes") or []
        best: Optional[dict] = next((x for x in routes if x.get("id") == d.get("recommended_id")), None)
        if not best:
            return None, "no_route", r
        plan = {"distance_m": best.get("distance_m"), "duration_s": best.get("duration_s"),
                "max_risk_level": best.get("max_risk_level"), "risk_penalty": best.get("risk_penalty"),
                "reasons": best.get("reasons", []), "geometry": best.get("geometry"),
                "alternatives": len(routes)}
        return plan, None, r
