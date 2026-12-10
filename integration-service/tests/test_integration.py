import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app import domain
from app.config import Settings
from app.main import build_app

KEY = {"X-API-Key": "test-key"}


def make_client(monkeypatch, transport=None, **env):
    base = {"INTEGRATION_API_KEYS": "test-key", "MOCK_ADMIN_API_KEY": "admin", "MOCK_MODE": "false",
            "DONORKITA_API_KEY": "", "KOTASIAGA_API_KEY": "", "JELAJAHLOKAL_API_KEY": "",
            "MOCK_UPSTREAM_DONORKITA": "", "MOCK_UPSTREAM_KOTASIAGA": "", "MOCK_UPSTREAM_JELAJAHLOKAL": ""}
    base.update(env)
    for k, v in base.items():
        monkeypatch.setenv(k, v)
    return TestClient(build_app(Settings(), transport=transport))


# ---------------- mode tiruan penuh ----------------

def test_auth_required(monkeypatch):
    with make_client(monkeypatch) as c:
        r = c.get("/donation-events/nearby?lat=-6.9&lon=107.61")
        assert r.status_code == 401
        assert r.json()["error"]["code"] == "invalid_token"
        r = c.get("/donation-events/nearby?lat=-6.9&lon=107.61", headers={"X-API-Key": "salah"})
        assert r.json()["error"]["code"] == "invalid_api_key"


def test_nearby_mock(monkeypatch):
    with make_client(monkeypatch) as c:
        r = c.get("/donation-events/nearby?lat=-6.9&lon=107.61&radius_m=10000", headers=KEY)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["meta"]["source"] == "mock" and body["meta"]["stale"] is False
        assert body["data"], "harus ada kegiatan"
        e = body["data"][0]
        assert e["area"]["risk_level"] in ("safe", "caution", "danger")
        assert e["advice"]["level"] in ("go", "caution", "avoid")
        assert set(body["meta"]["upstreams"]) == {"donorkita", "kotasiaga", "jelajahlokal"}


def test_event_trip_mock(monkeypatch):
    with make_client(monkeypatch) as c:
        r = c.get("/donation-events/evt_1/trip?from_lat=-6.93&from_lon=107.60", headers=KEY)
        assert r.status_code == 200, r.text
        d = r.json()["data"]
        assert d["event"]["id"] == "evt_1"
        assert d["route"]["distance_m"] > 0 and d["route"]["max_risk_level"] in ("safe", "caution", "danger")
        assert all(x["distance_m"] <= 3000 for x in d["nearby_destinations"])
        assert d["nearby_destinations"], "Kampus Ganesha dekat Kuliner Dago dan Taman Lansia"


def test_trip_without_origin_has_no_route(monkeypatch):
    with make_client(monkeypatch) as c:
        d = c.get("/donation-events/evt_2/trip", headers=KEY).json()["data"]
        assert d["route"] is None and d["area"] is not None
        r = c.get("/donation-events/evt_2/trip?from_lat=-6.9", headers=KEY)
        assert r.status_code == 422 and r.json()["error"]["code"] == "validation_error"


def test_invitation_trip_requires_user(monkeypatch):
    with make_client(monkeypatch) as c:
        r = c.get("/invitations/inv_1/trip", headers=KEY)
        assert r.status_code == 403
        r = c.get("/invitations/inv_1/trip?from_lat=-6.9&from_lon=107.6", headers={"Authorization": "Bearer abc"})
        assert r.status_code == 200, r.text
        assert r.json()["data"]["invitation"]["facility_name"] == "RS Uji Dago"


def test_not_found_propagates(monkeypatch):
    with make_client(monkeypatch) as c:
        r = c.get("/donation-events/evt_999/trip", headers=KEY)
        assert r.status_code == 404 and r.json()["error"]["code"] == "not_found"


def test_scenario_upstream_down_serves_stale(monkeypatch):
    with make_client(monkeypatch) as c:
        c.get("/donation-events/evt_1/trip?from_lat=-6.93&from_lon=107.60", headers=KEY)  # isi cache
        assert c.post("/_mock/scenario", json={"name": "upstream_down", "upstream": "kotasiaga"},
                      headers={"X-API-Key": "admin"}).status_code == 200
        body = c.get("/donation-events/evt_1/trip?from_lat=-6.93&from_lon=107.60", headers=KEY).json()
        assert body["meta"]["stale"] is True
        assert body["meta"]["upstreams"]["kotasiaga"]["stale"] is True
        assert body["data"]["area"] is not None  # dari cache
        c.post("/_mock/scenario", json={"name": "recover"}, headers={"X-API-Key": "admin"})


def test_kotasiaga_down_without_cache_degrades(monkeypatch):
    with make_client(monkeypatch) as c:
        c.post("/_mock/scenario", json={"name": "upstream_down", "upstream": "kotasiaga"},
               headers={"X-API-Key": "admin"})
        body = c.get("/donation-events/evt_3/trip?from_lat=-6.93&from_lon=107.60", headers=KEY).json()
        assert body["data"]["area"] is None and body["data"]["route"] is None
        assert body["data"]["advice"]["level"] == "unknown"
        assert "kotasiaga_unavailable" in body["data"]["notes"]
        assert body["meta"]["stale"] is True
        assert body["meta"]["upstreams"]["kotasiaga"]["available"] is False


# ---------------- mode live dengan upstream tiruan HTTP ----------------

class FakeUpstreams:
    def __init__(self):
        self.calls = []
        self.kota_fail = 0      # jumlah 500 sebelum berhasil
        self.donor_down = False
        self.jl_far_only = False   # hanya destinasi jauh (seperti data awal JelajahLokal di Cimahi)
        self.jl_down = False

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        host, path = request.url.host, request.url.path
        if host == "dk.test":
            if self.donor_down:
                raise httpx.ConnectError("down")
            if path == "/api/auth/me":
                if request.headers.get("Authorization") != "Bearer good":
                    return httpx.Response(401, json={"error": {"code": "invalid_token", "message": "x"}})
                return httpx.Response(200, json={"data": {"id": "2", "role": "donor"}, "meta": {}})
            if path == "/api/donation-events":
                return httpx.Response(200, json={"data": [
                    {"id": "evt_1", "name": "Uji", "lat": -6.8915, "lon": 107.6107, "opens_at": "x", "closes_at": "y",
                     "slots_free": 3, "slots_total": 9, "distance_m": 1200, "secret_field": "buang"}],
                    "meta": {"seq": 77, "source": "live", "stale": False}})
            if path == "/api/donation-events/evt_1":
                return httpx.Response(200, json={"data": {"id": "evt_1", "name": "Uji", "lat": -6.8915,
                                                          "lon": 107.6107}, "meta": {"seq": 78}})
        if host == "ks.test":
            if self.kota_fail:
                self.kota_fail -= 1
                return httpx.Response(500, json={"error": {"code": "internal_error", "message": "x"}})
            if path == "/api/status":
                return httpx.Response(200, json={"data": {"cell_id": "c1", "risk_level": "danger", "weather": {
                    "condition": "rain", "temperature_c": 24, "rain_mm_h": 3, "observed_at": "t", "forecast_6h": []},
                    "active_reports": 2, "disaster_signals": 0}, "meta": {"seq": 1, "source": "live", "stale": False}})
            if path == "/api/routes/safe":
                payload = json.loads(request.content)
                assert payload["alternatives"] == 3
                return httpx.Response(200, json={"data": {"recommended_id": "r2", "routes": [
                    {"id": "r1", "distance_m": 9000, "duration_s": 900, "risk_penalty": 0.8, "max_risk_level": "danger",
                     "geometry": {}, "reasons": []},
                    {"id": "r2", "distance_m": 9500, "duration_s": 960, "risk_penalty": 0.1, "max_risk_level": "safe",
                     "geometry": {}, "reasons": ["Menghindari genangan"]}]}, "meta": {}})
        if host == "jl.test" and path == "/api/feed/destinations" and self.jl_down:
            raise httpx.ConnectError("down")
        if host == "jl.test" and path == "/api/feed/destinations" and self.jl_far_only:
            return httpx.Response(200, json={"data": [
                {"id": "1", "name": "Curug Cimahi", "category": "nature", "lat": -6.8110, "lon": 107.5560},
                {"id": "2", "name": "Gua Pawon", "category": "nature", "lat": -6.8333, "lon": 107.4333}],
                "meta": {"total": 2}})
        if host == "jl.test" and path == "/api/feed/destinations":
            return httpx.Response(200, json={"data": [
                {"id": "7", "name": "Dekat", "category": "nature", "lat": -6.892, "lon": 107.611},
                {"id": "8", "name": "Jauh", "category": "craft", "lat": -6.99, "lon": 107.70},
                {"id": "9", "name": "Rusak", "category": "craft"}], "meta": {"total": 3}})
        return httpx.Response(404, json={"error": {"code": "not_found", "message": "x"}})


LIVE_ENV = {"DONORKITA_BASE_URL": "http://dk.test/api", "KOTASIAGA_BASE_URL": "http://ks.test/api",
            "JELAJAHLOKAL_BASE_URL": "http://jl.test/api", "DONORKITA_API_KEY": "dk-key",
            "KOTASIAGA_API_KEY": "ks-key", "JELAJAHLOKAL_API_KEY": "jl-key"}


def test_live_trip_calls_partners_with_their_keys(monkeypatch):
    fake = FakeUpstreams()
    with make_client(monkeypatch, httpx.MockTransport(fake.handler), **LIVE_ENV) as c:
        body = c.get("/donation-events/evt_1/trip?from_lat=-6.93&from_lon=107.60", headers=KEY).json()
    d = body["data"]
    assert body["meta"]["source"] == "live" and body["meta"]["seq"] == 78
    assert d["route"]["distance_m"] == 9500 and d["route"]["alternatives"] == 2  # rute yang direkomendasikan
    assert d["area"]["risk_level"] == "danger" and d["advice"]["level"] == "avoid"
    assert [x["name"] for x in d["nearby_destinations"]] == ["Dekat"]  # yang jauh dan rusak dibuang
    sent = {(r.url.host, r.headers.get("X-API-Key")) for r in fake.calls}
    assert ("ks.test", "ks-key") in sent and ("jl.test", "jl-key") in sent and ("dk.test", "dk-key") in sent


def test_live_forwards_user_jwt_and_drops_unknown_fields(monkeypatch):
    fake = FakeUpstreams()
    with make_client(monkeypatch, httpx.MockTransport(fake.handler), **LIVE_ENV) as c:
        r = c.get("/donation-events/nearby?lat=-6.9&lon=107.61", headers={"Authorization": "Bearer good"})
        assert r.status_code == 200, r.text
        assert "secret_field" not in r.json()["data"][0]
        bad = c.get("/donation-events/nearby?lat=-6.9&lon=107.61", headers={"Authorization": "Bearer bad"})
        assert bad.status_code == 401 and bad.json()["error"]["code"] == "invalid_token"
    dk_calls = [x for x in fake.calls if x.url.path == "/api/donation-events"]
    assert dk_calls[0].headers["Authorization"] == "Bearer good" and "X-API-Key" not in dk_calls[0].headers


def test_live_retry_once_on_5xx(monkeypatch):
    fake = FakeUpstreams()
    fake.kota_fail = 1
    with make_client(monkeypatch, httpx.MockTransport(fake.handler), **LIVE_ENV) as c:
        d = c.get("/donation-events/evt_1/trip", headers=KEY).json()["data"]
    assert d["area"]["risk_level"] == "danger"
    assert len([x for x in fake.calls if x.url.path == "/api/status"]) == 2


def test_live_donorkita_down_is_503(monkeypatch):
    fake = FakeUpstreams()
    fake.donor_down = True
    with make_client(monkeypatch, httpx.MockTransport(fake.handler), **LIVE_ENV) as c:
        r = c.get("/donation-events/nearby?lat=-6.9&lon=107.61", headers=KEY)
    assert r.status_code == 503 and r.json()["error"]["code"] == "upstream_unavailable"


# ---------------- aturan domain ----------------

@pytest.mark.parametrize("area,route,level", [
    (None, None, "unknown"),
    ({"risk_level": "safe", "weather": {"condition": "clear"}}, {"max_risk_level": "safe"}, "go"),
    ({"risk_level": "safe", "weather": {"condition": "heavy_rain"}}, None, "caution"),
    ({"risk_level": "caution", "weather": {}}, {"max_risk_level": "safe"}, "caution"),
    ({"risk_level": "safe", "weather": {"condition": "clear"}}, {"max_risk_level": "danger"}, "avoid"),
    ({"risk_level": "safe", "weather": {"condition": "storm"}}, None, "avoid"),
])
def test_travel_advice(area, route, level):
    assert domain.travel_advice(area, route)["level"] == level


def test_works_without_lifespan(monkeypatch):
    """Serverless bisa memanggil app tanpa menjalankan lifespan; klien HTTP harus dibuat saat dibutuhkan."""
    fake = FakeUpstreams()
    for k, v in {**LIVE_ENV, "INTEGRATION_API_KEYS": "test-key", "MOCK_MODE": "false"}.items():
        monkeypatch.setenv(k, v)
    app = build_app(Settings())
    import app.upstream as up
    real = up.httpx.AsyncClient
    monkeypatch.setattr(up.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(fake.handler), **kw))
    c = TestClient(app)  # tanpa "with": lifespan tidak dijalankan
    r = c.get("/donation-events/evt_1/trip", headers=KEY)
    assert r.status_code == 200, r.text
    assert r.json()["data"]["area"]["risk_level"] == "danger"


# ---------------- JelajahLokal: radius bertingkat, destinasi terdekat, lapisan peta ----------------

def test_trip_widens_destination_radius_when_none_within_3km(monkeypatch):
    fake = FakeUpstreams()
    fake.jl_far_only = True
    with make_client(monkeypatch, httpx.MockTransport(fake.handler), **LIVE_ENV) as c:
        d = c.get("/donation-events/evt_1/trip", headers=KEY).json()["data"]
    # Curug Cimahi ~10,8 km dan Gua Pawon ~20,6 km: cincin 3 km dan 10 km kosong, cincin 25 km dipakai.
    assert [x["name"] for x in d["nearby_destinations"]] == ["Curug Cimahi", "Gua Pawon"]
    assert d["destinations_radius_m"] == 25000


def test_trip_keeps_3km_when_close_destination_exists(monkeypatch):
    fake = FakeUpstreams()
    with make_client(monkeypatch, httpx.MockTransport(fake.handler), **LIVE_ENV) as c:
        d = c.get("/donation-events/evt_1/trip", headers=KEY).json()["data"]
    assert d["destinations_radius_m"] == 3000 and [x["name"] for x in d["nearby_destinations"]] == ["Dekat"]


def test_nearby_events_carry_nearest_destination(monkeypatch):
    fake = FakeUpstreams()
    fake.jl_far_only = True
    with make_client(monkeypatch, httpx.MockTransport(fake.handler), **LIVE_ENV) as c:
        body = c.get("/donation-events/nearby?lat=-6.9&lon=107.61", headers=KEY).json()
    e = body["data"][0]
    assert e["nearest_destination"]["name"] == "Curug Cimahi" and e["nearest_destination"]["distance_m"] > 3000
    assert body["meta"]["upstreams"]["jelajahlokal"]["available"] is True
    assert sum(1 for r in fake.calls if r.url.host == "jl.test") == 1  # umpan diambil sekali untuk semua kegiatan


def test_nearby_events_survive_jelajahlokal_down(monkeypatch):
    fake = FakeUpstreams()
    fake.jl_down = True
    with make_client(monkeypatch, httpx.MockTransport(fake.handler), **LIVE_ENV) as c:
        body = c.get("/donation-events/nearby?lat=-6.9&lon=107.61", headers=KEY).json()
    e = body["data"][0]
    assert e["nearest_destination"] is None and "jelajahlokal_unavailable" in e["notes"]
    assert e["area"]["risk_level"] == "danger"          # KotaSiaga tetap dipakai
    assert body["meta"]["stale"] is True


def test_destinations_layer(monkeypatch):
    fake = FakeUpstreams()
    with make_client(monkeypatch, httpx.MockTransport(fake.handler), **LIVE_ENV) as c:
        r = c.get("/destinations/nearby?lat=-6.9&lon=107.61&radius_m=25000", headers=KEY)
        body = r.json()
        assert r.status_code == 200, r.text
        assert [x["name"] for x in body["data"]] == ["Dekat", "Jauh"]       # terurut jarak, item rusak dibuang
        assert body["data"][0]["category_label"] == "Alam"
    fake2 = FakeUpstreams()
    fake2.jl_down = True
    with make_client(monkeypatch, httpx.MockTransport(fake2.handler), **LIVE_ENV) as c:
        r = c.get("/destinations/nearby?lat=-6.9&lon=107.61", headers=KEY)
        assert r.status_code == 503 and r.json()["error"]["code"] == "upstream_unavailable"
