# Layanan Integrasi DonorKita (Tugas 3)

Layanan baru yang menggabungkan tiga microservice klaster K02 menjadi informasi perjalanan untuk pendonor:

| Upstream | Kelompok | Yang dipakai | Diterjemahkan menjadi |
|---|---|---|---|
| DonorKita | donorkita (Health, layanan kami) | `GET /donation-events`, `GET /donation-events/{id}`, `GET /invitations/{id}`, `GET /auth/me` | kegiatan donor, undangan, identitas pengguna |
| KotaSiaga | Smart City | `GET /status`, `POST /routes/safe` | KondisiArea (risiko + cuaca), RencanaRute (rute aman) |
| JelajahLokal | chitato mi goreng (Tourism) | `GET /feed/destinations` | DestinasiSekitar (destinasi terbit ≤ 3 km dari lokasi donor) |

Dari ketiganya layanan ini menghitung **SaranPerjalanan**: `go` (aman berangkat), `caution` (hati-hati),
`avoid` (sebaiknya tunda), atau `unknown` (data kota belum tersedia).

Layanan berjalan **di luar STB** (Vercel, sebagai satu Vercel Function), sesuai aturan klaster bahwa lapisan
integrasi tidak boleh di STB. URL: `https://donor-kita.vercel.app` .

## Arsitektur

```
Aplikasi mobile DonorKita ──Bearer JWT DonorKita──►  Layanan Integrasi (Vercel, FastAPI)
Kelompok lain / uji      ──X-API-Key──────────────►  │
                                                     ├─ Adaptor DonorKita ──► donorkita.stei.site/api   (STB K02)
                                                     ├─ Adaptor KotaSiaga ──► 2bintang1hati.stei.site/api
                                                     └─ Adaptor JelajahLokal ─► chitatomigoreng.stei.site/api
```

- **Anti-corruption layer.** Tiap kelompok punya adaptor sendiri (`app/adapters/`). Hanya field kontrak yang
  diteruskan; field lain dibuang dan data yang tidak sesuai kontrak diabaikan.
- **API key kelompok lain hanya di server ini**, tidak di APK. Aplikasi cukup memakai token login DonorKita.
- **Ketahanan (AGENTS.md bagian 6).** Timeout 5 detik, satu kali ulang dengan jitter untuk timeout/gangguan
  jaringan/5xx, tanpa ulang untuk 4xx. Respons terakhir disimpan (TTL: kegiatan 15 detik, risiko 60 detik,
  rute 2 menit, destinasi 5 menit). Bila upstream mati, cache dipakai dengan `meta.stale: true`; bila tidak ada
  cache, bagian itu bernilai `null` dan respons tetap 200. Hanya bila DonorKita mati tanpa cache jawabannya `503`.
- **Log panggilan lintas kelompok**, satu baris per panggilan:
  `outbound: service="kotasiaga" method="POST" path="/routes/safe" status=200 ms=412 attempt=1 mode="live"`.

## Autentikasi

| Pemanggil | Header | Keterangan |
|---|---|---|
| Pengguna aplikasi DonorKita | `Authorization: Bearer <access_token DonorKita>` | Diverifikasi ke `GET /auth/me` DonorKita (cache 60 detik) lalu diteruskan ke DonorKita |
| Kelompok lain / uji coba | `X-API-Key: <key>` | Key dari `INTEGRATION_API_KEYS`; ke DonorKita memakai `DONORKITA_API_KEY` milik layanan ini |

`GET /invitations/{id}/trip` hanya untuk pendonor (JWT), karena undangan adalah data pribadi.

## Endpoint

| Metode dan path | Isi |
|---|---|
| `GET /health` | `{"status":"ok"}` |
| `GET /integration/status` | Mode (`live`/`mock`), URL, dan kesegaran cache tiap upstream; tanpa rahasia |
| `GET /donation-events/nearby?lat&lon&radius_m&limit` | Kegiatan donor terdekat + `area` (risiko & cuaca KotaSiaga) + `advice` + `nearest_destination` (destinasi JelajahLokal terdekat ≤ 25 km) per kegiatan |
| `GET /destinations/nearby?lat&lon&radius_m&limit` | Destinasi wisata JelajahLokal terurut jarak, untuk lapisan peta aplikasi |
| `GET /donation-events/{id}/trip?from_lat&from_lon&dest_radius_m` | Kegiatan + `area` + `route` (rute aman dari titik asal) + `nearby_destinations` (radius bertingkat 3 → 10 → 25 km, lihat `destinations_radius_m`) + `advice` |
| `GET /invitations/{id}/trip?from_lat&from_lon&dest_radius_m` | Sama, untuk undangan donor (JWT pendonor) |
| `POST /_mock/scenario` | `{"name":"upstream_down","upstream":"kotasiaga"}` atau `{"name":"recover"}`, header `X-API-Key: MOCK_ADMIN_API_KEY` |

Kontrak lengkap: [`docs/openapi-integration.yaml`](../docs/openapi-integration.yaml); dokumentasi interaktif di `/docs`.

Contoh respons `GET /donation-events/evt_1/trip?from_lat=-6.93&from_lon=107.60` (dipotong):

```json
{
  "data": {
    "event": {"id": "evt_1", "name": "Donor Darah Uji Kampus Ganesha", "lat": -6.8915, "lon": 107.6107, "slots_free": 42},
    "area": {"risk_level": "caution", "weather": {"condition": "cloudy", "temperature_c": 22.0, "rain_mm_h": 0.0},
             "active_reports": 4, "disaster_signals": 0},
    "route": {"distance_m": 6815, "duration_s": 981, "max_risk_level": "safe", "alternatives": 3,
              "reasons": ["Tidak melewati sel berisiko"]},
    "nearby_destinations": [{"id": "12", "name": "Kampung Kuliner Dago", "category": "local_culinary", "distance_m": 786}],
    "advice": {"level": "caution", "message": "Boleh berangkat dengan hati-hati: ada wilayah Waspada di sekitar lokasi atau rute."},
    "notes": []
  },
  "meta": {"seq": 14, "source": "live", "stale": false,
           "upstreams": {"donorkita": {"source": "live", "stale": false, "available": true},
                         "kotasiaga": {"source": "live", "stale": false, "available": true},
                         "jelajahlokal": {"source": "live", "stale": false, "available": true}}}
}
```

## Mode tiruan

Upstream yang API key-nya belum diisi, atau yang `MOCK_UPSTREAM_*=true`, memakai data tiruan dalam format kontrak
kelompok itu (`app/adapters/mocks.py`). Nilainya berubah tiap 5 menit agar demo memperlihatkan data bergerak.
`meta.source` bernilai `mock` bila ada upstream tiruan yang dipakai, dan `meta.upstreams` menunjukkan upstream mana.

## Menjalankan di laptop

```bash
cd integration-service
python -m venv .venv && . .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                               # isi bila ada key; kosong = semua upstream tiruan
uvicorn app.main:app --port 8000 --env-file .env   # buka http://127.0.0.1:8000/docs
pip install pytest && python -m pytest -q          # 18 tes
```

## Deploy ke Vercel

Vercel menjalankan FastAPI sebagai satu Vercel Function. Entrypoint-nya `app.main:app` (`pyproject.toml`,
bagian `[tool.vercel]`), dan dependensinya dibaca dari `pyproject.toml`.

1. Push repo ke GitHub.
2. Di [vercel.com](https://vercel.com), login dengan GitHub, lalu **Add New → Project** → import `rnfaizi/DonorKita`.
3. Pada **Configure Project**:
   - **Project Name**: `donorkita-integration`
   - **Root Directory**: `integration-service`
   - **Framework Preset**: FastAPI (terdeteksi otomatis; bila tidak, pilih *Other*)
   - **Environment Variables**: isi sesuai `.env.example` (lihat tabel di bawah)
4. Klik **Deploy**, lalu cek `https://donor-kita.vercel.app/health` dan `/integration/status`.

| Variabel | Isi |
|---|---|
| `DONORKITA_BASE_URL` | `https://donorkita.stei.site/api` |
| `DONORKITA_API_KEY` | key dari `POST /api/auth/api-keys` DonorKita (akun admin) |
| `KOTASIAGA_BASE_URL` / `KOTASIAGA_API_KEY` | `https://2bintang1hati.stei.site/api` / key dari KotaSiaga (kosong = tiruan) |
| `JELAJAHLOKAL_BASE_URL` / `JELAJAHLOKAL_API_KEY` | `https://chitatomigoreng.stei.site/api` / key dari JelajahLokal (kosong = tiruan) |
| `INTEGRATION_API_KEYS` | key uji coba atau kelompok lain, dipisah koma |
| `MOCK_ADMIN_API_KEY` | key untuk `POST /_mock/scenario` |
| `MOCK_UPSTREAM_DONORKITA` | `true` selama `donorkita.stei.site` belum dapat diakses, lalu `false` |

Setiap perubahan environment baru berlaku setelah **Redeploy** (tab Deployments → titik tiga → Redeploy).
Log panggilan lintas kelompok (`outbound: …`) terlihat di tab **Logs** project Vercel.

Catatan serverless: cache disimpan di memori instance. Vercel memakai ulang instance yang masih hangat, sehingga
cache dan data `stale` bekerja selama instance hidup; setelah lama tidak dipakai, instance baru mulai dengan cache
kosong. Untuk host berbasis Docker tersedia `Dockerfile` (port dari env `PORT`).
