"""Adaptor DonorKita (layanan inti kami). Meneruskan JWT pengguna, atau memakai API key layanan integrasi."""
import hashlib
from typing import Optional

from ..upstream import Result, Upstream

EVENT_FIELDS = ("id", "name", "organizer", "address", "lat", "lon", "opens_at", "closes_at", "slots_total",
                "slots_free", "needed_blood_types", "status", "distance_m")
INVITATION_FIELDS = ("id", "request_id", "status", "facility_id", "facility_name", "lat", "lon", "blood_type",
                     "rhesus", "component", "urgency", "needed_by", "expires_at", "code")


def _pick(item: dict, fields) -> dict:
    return {k: item[k] for k in fields if k in item}


def _scope(token: Optional[str]) -> str:
    return hashlib.sha256(token.encode()).hexdigest() if token else ""


class DonorKita:
    def __init__(self, upstream: Upstream):
        self.up = upstream

    @staticmethod
    def _auth(token: Optional[str]) -> dict:
        return {"Authorization": f"Bearer {token}"} if token else {}

    async def me(self, token: str) -> Result:
        return await self.up.get("/auth/me", headers=self._auth(token), ttl=60, cache_scope=_scope(token))

    async def events_near(self, lat: float, lon: float, radius_m: int, limit: int, token: Optional[str]):
        r = await self.up.get("/donation-events", {"lat": lat, "lon": lon, "radius_m": radius_m, "limit": limit},
                              headers=self._auth(token), ttl=15)
        return [_pick(e, EVENT_FIELDS) for e in (r.data or [])], r

    async def event(self, event_id: str, token: Optional[str]):
        r = await self.up.get(f"/donation-events/{event_id}", headers=self._auth(token), ttl=15)
        return _pick(r.data, EVENT_FIELDS), r

    async def invitation(self, invitation_id: str, token: str):
        r = await self.up.get(f"/invitations/{invitation_id}", headers=self._auth(token), ttl=10,
                              cache_scope=_scope(token))
        return _pick(r.data, INVITATION_FIELDS), r
