"""Adaptor JelajahLokal (Tourism). Membaca umpan destinasi terbit lalu memilih yang dekat dengan lokasi donor."""
from ..geo import distance_m
from ..upstream import Upstream

CATEGORY_LABEL = {"nature": "Alam", "culture_history": "Budaya & sejarah", "local_culinary": "Kuliner lokal",
                  "tourism_village": "Desa wisata", "craft": "Kerajinan"}


class JelajahLokal:
    def __init__(self, upstream: Upstream):
        self.up = upstream

    async def feed(self):
        """Semua destinasi terbit. limit maks 200, halaman diambil sampai meta.total (paling banyak 5 halaman)."""
        items, last = [], None
        for page in range(5):
            r = await self.up.get("/feed/destinations", {"limit": 200, "offset": page * 200}, ttl=300)
            last = r
            items.extend(r.data or [])
            if len(items) >= int(r.meta.get("total", len(items))) or not r.data:
                break
        return items, last

    async def near(self, lat: float, lon: float, radius_m: int, limit: int = 5):
        items, r = await self.feed()
        out = []
        for d in items:
            try:
                dist = distance_m(lat, lon, float(d["lat"]), float(d["lon"]))
            except (KeyError, TypeError, ValueError):
                continue  # data upstream tidak sesuai kontrak: abaikan
            if dist <= radius_m:
                out.append({"id": str(d["id"]), "name": str(d.get("name", ""))[:120],
                            "category": d.get("category"), "category_label": CATEGORY_LABEL.get(d.get("category"), "Lainnya"),
                            "lat": d["lat"], "lon": d["lon"], "distance_m": round(dist)})
        out.sort(key=lambda x: x["distance_m"])
        return out[:limit], r
