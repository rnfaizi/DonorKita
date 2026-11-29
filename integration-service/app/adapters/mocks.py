"""Data tiruan dalam format kontrak masing-masing upstream (AGENTS.md bagian 5 dan 7).

Dipakai saat upstream belum memberi API key, tunnel mereka mati, atau MOCK_UPSTREAM_* = true. Nilai berubah per
jendela waktu 5 menit agar demo memperlihatkan data yang bergerak, tetapi tetap deterministik dalam satu jendela.
"""
import math
import random
import time
from datetime import datetime, timedelta, timezone

from ..geo import distance_m
from ..upstream import UpstreamRejected

BANDUNG = {"lat_min": -7.10, "lat_max": -6.75, "lon_min": 107.45, "lon_max": 107.80}


def _iso(dt: datetime) -> str:
    return dt.replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _bucket(minutes: int = 5) -> int:
    return int(time.time() // (minutes * 60))


def _meta(total=None) -> dict:
    meta = {"seq": _bucket(), "updated_at": _iso(_now()), "source": "mock", "stale": False}
    if total is not None:
        meta["total"] = total
    return meta


# ---------------- KotaSiaga (Smart City, openapi v1.1.0) ----------------

def _in_bandung(lat: float, lon: float) -> bool:
    return BANDUNG["lat_min"] <= lat <= BANDUNG["lat_max"] and BANDUNG["lon_min"] <= lon <= BANDUNG["lon_max"]


def _cell(lat: float, lon: float) -> str:
    return f"c_{int((lat + 90) * 222)}_{int((lon + 180) * 222)}"  # sel sekitar 500 m


def _weather(rng: random.Random) -> dict:
    condition = rng.choices(["clear", "cloudy", "rain", "heavy_rain", "storm"], [30, 35, 20, 11, 4])[0]
    rain = {"clear": 0.0, "cloudy": 0.0, "rain": rng.uniform(1, 8), "heavy_rain": rng.uniform(10, 30),
            "storm": rng.uniform(30, 60)}[condition]
    temp = rng.uniform(21, 30)
    now = _now()
    return {"observed_at": _iso(now), "temperature_c": round(temp, 1), "rain_mm_h": round(rain, 1),
            "condition": condition,
            "forecast_6h": [{"at": _iso(now + timedelta(hours=h)), "rain_mm_h": round(max(0, rain + rng.uniform(-3, 3)), 1),
                             "temperature_c": round(temp - h * 0.3, 1)} for h in range(1, 7)]}


def _risk_for(lat: float, lon: float, rng: random.Random, weather: dict) -> str:
    level = rng.choices(["safe", "caution", "danger"], [62, 28, 10])[0]
    if weather["condition"] in ("heavy_rain", "storm") and level == "safe":
        level = "caution"
    return level


def kotasiaga(method: str, path: str, params: dict, body, headers: dict) -> dict:
    if method == "GET" and path == "/status":
        lat, lon = float(params["lat"]), float(params["lon"])
        if not _in_bandung(lat, lon):
            raise UpstreamRejected("kotasiaga", 422, "validation_error", "Titik di luar wilayah layanan Bandung Raya")
        cell = _cell(lat, lon)
        rng = random.Random(f"{cell}:{_bucket()}")
        weather = _weather(random.Random(f"wx:{_bucket()}"))
        return {"data": {"cell_id": cell, "risk_level": _risk_for(lat, lon, rng, weather), "weather": weather,
                         "active_reports": rng.randint(0, 4), "disaster_signals": rng.choices([0, 1], [9, 1])[0]},
                "meta": _meta()}
    if method == "POST" and path == "/routes/safe":
        o, d = body["origin"], body["destination"]
        for p in (o, d):
            if not _in_bandung(p["lat"], p["lon"]):
                raise UpstreamRejected("kotasiaga", 422, "validation_error",
                                       "Titik di luar wilayah layanan Bandung Raya")
        straight = distance_m(o["lat"], o["lon"], d["lat"], d["lon"])
        rng = random.Random(f"route:{round(o['lat'], 3)}:{round(o['lon'], 3)}:{round(d['lat'], 3)}:{_bucket()}")
        routes = []
        for i in range(min(int(body.get("alternatives", 3)), 3)):
            factor = 1.25 + 0.12 * i + rng.uniform(0, 0.08)
            dist = straight * factor
            bend = (0.004 + 0.003 * i) * (1 if i % 2 == 0 else -1)
            mid = [(o["lon"] + d["lon"]) / 2 + bend, (o["lat"] + d["lat"]) / 2 + bend / 2]
            level = rng.choices(["safe", "caution", "danger"], [60, 30, 10])[0]
            reasons = {"safe": ["Tidak melewati sel berisiko"],
                       "caution": ["Melewati genangan ringan di sekitar Jl. Pasteur"],
                       "danger": ["Melewati sel Bahaya (banjir terverifikasi)"]}[level]
            routes.append({"id": f"r{i + 1}", "distance_m": round(dist), "duration_s": round(dist / 25000 * 3600),
                           "risk_penalty": round({"safe": 0.1, "caution": 0.45, "danger": 0.8}[level]
                                                 + rng.uniform(0, 0.1), 2),
                           "max_risk_level": level,
                           "geometry": {"type": "LineString",
                                        "coordinates": [[o["lon"], o["lat"]], mid, [d["lon"], d["lat"]]]},
                           "reasons": reasons})
        best = min(routes, key=lambda r: (r["risk_penalty"], r["duration_s"]))
        return {"data": {"recommended_id": best["id"], "routes": routes}, "meta": _meta()}
    raise UpstreamRejected("kotasiaga", 404, "not_found", "Endpoint tiruan tidak tersedia")


# ---------------- JelajahLokal (Tourism) ----------------

DESTINATIONS = [
    ("1", "Taman Hutan Raya Ir. H. Djuanda", "nature", -6.8566, 107.6326),
    ("2", "Gedung Sate", "culture_history", -6.9025, 107.6188),
    ("3", "Museum Konferensi Asia Afrika", "culture_history", -6.9213, 107.6094),
    ("4", "Saung Angklung Udjo", "craft", -6.8976, 107.6550),
    ("5", "Jalan Braga", "culture_history", -6.9175, 107.6092),
    ("6", "Kampung Adat Cireundeu", "tourism_village", -6.9497, 107.5375),
    ("7", "Curug Cimahi", "nature", -6.8110, 107.5560),
    ("8", "Tebing Keraton", "nature", -6.8337, 107.6636),
    ("9", "Kuliner Kosambi", "local_culinary", -6.9205, 107.6224),
    ("10", "Taman Lansia", "nature", -6.9034, 107.6224),
    ("11", "Sentra Rajut Binong Jati", "craft", -6.9284, 107.6375),
    ("12", "Kampung Kuliner Dago", "local_culinary", -6.8850, 107.6135),
]


def jelajahlokal(method: str, path: str, params: dict, body, headers: dict) -> dict:
    if method == "GET" and path == "/feed/destinations":
        hidden = _bucket(1) % len(DESTINATIONS)  # satu destinasi berganti status tiap menit
        items = [{"id": i, "name": n, "category": c, "lat": la, "lon": lo, "updated_at": _iso(_now())}
                 for idx, (i, n, c, la, lo) in enumerate(DESTINATIONS) if idx != hidden]
        offset, limit = int(params.get("offset", 0)), int(params.get("limit", 50))
        return {"data": items[offset:offset + limit], "meta": _meta(total=len(items))}
    raise UpstreamRejected("jelajahlokal", 404, "not_found", "Endpoint tiruan tidak tersedia")


# ---------------- DonorKita (Health, layanan kami sendiri) ----------------

def _events() -> list:
    base = _now().replace(hour=1, minute=0, second=0, microsecond=0) + timedelta(days=1)
    spots = [("evt_1", "Donor Darah Kampus Ganesha", "Unit Donor Kampus", "Jl. Ganesha 10, Bandung", -6.8915, 107.6107),
             ("evt_2", "Mobil Unit Alun-Alun", "UDD Kota Bandung", "Alun-Alun Bandung", -6.9218, 107.6071),
             ("evt_3", "Donor Darah Gedung Sate", "UDD Kota Bandung", "Gedung Sate, Bandung", -6.9020, 107.6190)]
    out = []
    for i, (eid, name, org, addr, lat, lon) in enumerate(spots):
        rng = random.Random(f"{eid}:{_bucket()}")
        opens = base + timedelta(days=i)
        total = 40
        out.append({"id": eid, "name": name, "organizer": org, "facility_id": "fac_1", "address": addr,
                    "lat": lat, "lon": lon, "opens_at": _iso(opens), "closes_at": _iso(opens + timedelta(hours=5)),
                    "slots_total": total, "slots_free": rng.randint(5, total), "capacity_per_hour": 8,
                    "status": "scheduled", "needed_blood_types": rng.sample(["o_positive", "a_negative", "b_positive"], 1),
                    "updated_at": _iso(_now())})
    return out


def donorkita(method: str, path: str, params: dict, body, headers: dict) -> dict:
    if method == "GET" and path == "/auth/me":
        if not headers.get("Authorization", "").startswith("Bearer "):
            raise UpstreamRejected("donorkita", 401, "invalid_token", "Token tidak valid")
        return {"data": {"id": "2", "email": "pendonor@demo.test", "name": "Pendonor Uji", "role": "donor"},
                "meta": _meta()}
    if method == "GET" and path == "/donation-events":
        items = _events()
        if params.get("lat") is not None:
            lat, lon = float(params["lat"]), float(params["lon"])
            radius = float(params.get("radius_m") or math.inf)
            for e in items:
                e["distance_m"] = round(distance_m(lat, lon, e["lat"], e["lon"]))
            items = sorted([e for e in items if e["distance_m"] <= radius], key=lambda e: e["distance_m"])
        return {"data": items, "meta": _meta(total=len(items))}
    if method == "GET" and path.startswith("/donation-events/"):
        eid = path.rsplit("/", 1)[1]
        for e in _events():
            if e["id"] == eid:
                return {"data": e, "meta": _meta()}
        raise UpstreamRejected("donorkita", 404, "not_found", "Kegiatan donor tidak ditemukan")
    if method == "GET" and path.startswith("/invitations/"):
        iid = path.rsplit("/", 1)[1]
        return {"data": {"id": iid, "request_id": "req_1", "status": "invited", "facility_id": "fac_3",
                         "facility_name": "RS Uji Dago", "lat": -6.885, "lon": 107.6135, "blood_type": "o",
                         "rhesus": "positive", "component": "prc", "urgency": "urgent",
                         "needed_by": _iso(_now() + timedelta(hours=20)), "distance_m": 970,
                         "invited_at": _iso(_now()), "expires_at": _iso(_now() + timedelta(hours=1)),
                         "responded_at": None},
                "meta": _meta()}
    raise UpstreamRejected("donorkita", 404, "not_found", "Endpoint tiruan tidak tersedia")
