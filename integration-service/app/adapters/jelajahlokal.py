"""Adaptor JelajahLokal (Tourism). Membaca umpan destinasi terbit lalu memilih yang dekat dengan lokasi donor."""
from ..geo import distance_m
from ..upstream import Upstream

# Radius bertingkat (meter). Data JelajahLokal tersebar di Bandung Raya, sehingga 3 km saja sering kosong.
RINGS_M = (3000, 10000, 25000)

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

    @staticmethod
    def _rank(items, lat: float, lon: float):
        """Ubah umpan menjadi DestinasiSekitar terurut jarak. Item yang tidak sesuai kontrak diabaikan."""
        out = []
        for d in items:
            try:
                dist = distance_m(lat, lon, float(d["lat"]), float(d["lon"]))
            except (KeyError, TypeError, ValueError):
                continue
            out.append({"id": str(d["id"]), "name": str(d.get("name", ""))[:120],
                        "category": d.get("category"), "category_label": CATEGORY_LABEL.get(d.get("category"), "Lainnya"),
                        "lat": d["lat"], "lon": d["lon"], "distance_m": round(dist)})
        out.sort(key=lambda x: x["distance_m"])
        return out

    async def near(self, lat: float, lon: float, radius_m: int, limit: int = 5):
        """Destinasi di sekitar titik dengan radius bertingkat: radius awal, lalu 10 km, lalu 25 km.
        Mengembalikan (daftar, respons upstream, radius yang akhirnya dipakai)."""
        items, r = await self.feed()
        ranked = self._rank(items, lat, lon)
        rings = [radius_m] + [x for x in RINGS_M if x > radius_m]
        for ring in rings:
            hit = [x for x in ranked if x["distance_m"] <= ring]
            if hit:
                return hit[:limit], r, ring
        return [], r, rings[-1]

    async def around(self, lat: float, lon: float, radius_m: int, limit: int = 10):
        """Destinasi dalam radius tetap (untuk lapisan peta)."""
        items, r = await self.feed()
        return [x for x in self._rank(items, lat, lon) if x["distance_m"] <= radius_m][:limit], r

    @classmethod
    def nearest_from(cls, items, lat: float, lon: float, max_m: int = RINGS_M[-1]):
        ranked = [x for x in cls._rank(items, lat, lon) if x["distance_m"] <= max_m]
        return ranked[0] if ranked else None
