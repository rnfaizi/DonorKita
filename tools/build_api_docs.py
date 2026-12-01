"""Bangun dokumentasi API publik DonorKita: gateway/docs/openapi.yaml (gabungan core + auth).

Halaman Swagger UI di gateway/docs/index.html membaca file ini dan disajikan gateway di
https://donorkita.stei.site/api/docs/ (kontrak mentah: /api/openapi.yaml).

Pakai (dari root repo), setiap kali endpoint berubah:
    python tools/export_openapi.py core > docs/openapi-core.yaml
    python tools/export_openapi.py auth > docs/openapi-auth.yaml
    python tools/build_api_docs.py
"""
import copy
import os
import sys

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASE = "https://donorkita.stei.site/api"
AUTH_HEADERS = {"authorization", "x-api-key"}

DESCRIPTION = f"""\
Layanan inti **DonorKita** (Health & Wellbeing, K02): mempertemukan permintaan darah dari rumah sakit
dengan pendonor sukarela terdekat yang memenuhi syarat, serta kegiatan donor, stok darah, dan
notifikasi. Microservice berjalan di STB kelompok dan diakses lewat Cloudflare Tunnel.

**Kontrak.** Mengikuti AGENTS.md klaster (Smart City × Tourism × Health). Setelah terdaftar di API
Registry hanya ada perubahan aditif; perubahan yang merusak kontrak diberitahukan dulu ke KotaSiaga dan
JelajahLokal.

**Autentikasi** (klik **Authorize**)
- Kelompok lain (server ke server): header `X-API-Key` berisi key kelompok masing-masing (minta ke tim
  DonorKita; dapat dicabut). Endpoint baca publik (`/donation-events`, `/blood-stock`, `/requests/summary`,
  `/facilities`, `/changes`) menerima `X-API-Key` atau JWT.
- Pengguna aplikasi: `POST /auth/login`, lalu `Authorization: Bearer <access_token>`.
  Peran: `donor`, `requester`, `staff`, `admin`. Access token 12 jam; perbarui lewat `POST /auth/refresh`.
- Akun uji (data uji): `pendonor@demo.test`, `pemohon@demo.test`, `petugas@demo.test`.

**Format respons**
- Sukses: `{{"data": ..., "meta": {{"seq", "updated_at", "source", "stale"}}}}`. `meta.seq` naik setiap
  data berubah; pakai `GET /changes?since=<seq>` untuk pembaruan live (polling 5–10 detik).
- Error: `{{"error": {{"code", "message", "request_id"}}}}` dengan kode `invalid_api_key`, `invalid_token`,
  `invalid_credentials`, `forbidden`, `not_found`, `conflict`, `validation_error`, `rate_limited`,
  `upstream_unavailable`, `internal_error`.

**Konvensi.** JSON, kunci `snake_case`, enum huruf kecil, waktu ISO 8601 UTC (`Z`), jarak meter,
koordinat `lat`/`lon` WGS84, `bbox` = `min_lon,min_lat,max_lon,max_lat`, daftar memakai `limit`
(maks 200) dan `offset` dengan `meta.total`.

**Batas pemanggilan.** Gateway membatasi 10 permintaan/detik per IP (login 10/menit);
lewat batas: `429 rate_limited` dengan `Retry-After`.

**Mock mode.** Saat `meta.source = "mock"`, data uji bergerak sendiri untuk demo (input diacak, aturan
domain tetap berjalan).

**Layanan Integrasi (Tugas 3).** Aplikasi mobile mengambil data KotaSiaga dan JelajahLokal lewat
`https://donor-kita.vercel.app` (dokumentasi: `/docs`), bukan langsung dari API ini.

Repo: https://github.com/rnfaizi/DonorKita · Base URL: `{BASE}`
"""

TAGS = [
    ("umum", "Cek layanan hidup."),
    ("auth", "Identitas & Akses: daftar, login (JWT), refresh token, akun saat ini."),
    ("kegiatan-donor", "Kegiatan donor terjadwal, slot per jam, dan reservasi. Endpoint baca terbuka untuk kelompok lain."),
    ("stok-darah", "Stok darah per fasilitas (cukup / menipis / kritis). Terbuka untuk kelompok lain."),
    ("lokasi", "Fasilitas kesehatan: UDD, rumah sakit, BDRS. Terbuka untuk kelompok lain."),
    ("permintaan-darah", "Permintaan darah dari RS: pengajuan, verifikasi petugas, ringkasan per wilayah."),
    ("pencocokan", "Undangan untuk pendonor yang cocok, kode kedatangan, dan progres pencarian."),
    ("pendonor", "Profil pendonor, pra-skrining, kelayakan, dan riwayat donor."),
    ("notifikasi", "Notifikasi dalam aplikasi."),
    ("perubahan", "Umpan perubahan untuk pembaruan live (`since=<meta.seq>`)."),
    ("admin", "Khusus admin: akun petugas dan API key kelompok lain."),
    ("mock", "Hanya saat MOCK_MODE=true; memerlukan API key admin mock."),
]


def load(name: str) -> dict:
    with open(os.path.join(ROOT, "docs", name), encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def security_for(op: dict) -> list:
    """Ganti parameter header Authorization / X-API-Key dengan skema keamanan OpenAPI (tombol Authorize)."""
    names = {p["name"].lower() for p in op.get("parameters", []) if p.get("in") == "header"}
    op["parameters"] = [p for p in op.get("parameters", [])
                        if not (p.get("in") == "header" and p["name"].lower() in AUTH_HEADERS)]
    if not op["parameters"]:
        del op["parameters"]
    if "x-api-key" in names and "authorization" in names:
        return [{"ApiKey": []}, {"BearerJWT": []}]
    if "authorization" in names:
        return [{"BearerJWT": []}]
    if "x-api-key" in names:
        return [{"ApiKey": []}]
    return []


def main() -> None:
    core, auth = load("openapi-core.yaml"), load("openapi-auth.yaml")
    paths = {}
    for path, ops in core["paths"].items():
        paths[path] = copy.deepcopy(ops)
    for path, ops in auth["paths"].items():
        if path == "/health":
            continue  # cukup satu /health (milik core) di dokumentasi publik
        new_ops = copy.deepcopy(ops)
        for op in new_ops.values():
            op["tags"] = ["admin" if t in ("admin", "api-key") else "auth" for t in op.get("tags", [])] or ["auth"]
        paths["/auth" + ("" if path == "/" else path)] = new_ops
    for path, ops in paths.items():
        for method, op in ops.items():
            if method in ("get", "post", "put", "patch", "delete"):
                op["security"] = security_for(op)
                if path == "/changes":
                    op["tags"] = ["perubahan"]

    schemas = {}
    for spec in (core, auth):
        schemas.update(copy.deepcopy(spec.get("components", {}).get("schemas", {})))

    used = {t for ops in paths.values() for op in ops.values() if isinstance(op, dict) for t in op.get("tags", [])}
    spec = {
        "openapi": core.get("openapi", "3.1.0"),
        "info": {
            "title": "DonorKita API",
            "version": core["info"].get("version", "1.0.0"),
            "description": DESCRIPTION,
            "contact": {"name": "DonorKita (K02, Health) · Reza Nashwan Faizi 18224008",
                        "url": "https://github.com/rnfaizi/DonorKita"},
            "license": {"name": "Untuk tugas besar II3160 × II3140 ITB; data uji saja",
                        "url": f"{BASE}/docs/"},
        },
        "servers": [{"url": BASE, "description": "DonorKita di STB K02 (Cloudflare Tunnel)"}],
        "tags": [{"name": n, "description": d} for n, d in TAGS if n in used],
        "paths": dict(sorted(paths.items(), key=lambda kv: (
            [t for t, _ in TAGS].index((next(iter(kv[1].values())).get("tags") or ["umum"])[0])
            if (next(iter(kv[1].values())).get("tags") or ["umum"])[0] in [t for t, _ in TAGS] else 99, kv[0]))),
        "components": {
            "schemas": schemas,
            "securitySchemes": {
                "ApiKey": {"type": "apiKey", "in": "header", "name": "X-API-Key",
                           "description": "API key kelompok lain (minta ke tim DonorKita)."},
                "BearerJWT": {"type": "http", "scheme": "bearer", "bearerFormat": "JWT",
                              "description": "access_token dari POST /auth/login."},
            },
        },
    }
    out = os.path.join(ROOT, "gateway", "docs", "openapi.yaml")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as fh:
        yaml.safe_dump(spec, fh, allow_unicode=True, sort_keys=False, width=110)
    n = sum(1 for ops in paths.values() for m in ops if m in ("get", "post", "put", "patch", "delete"))
    print(f"{out}: {len(paths)} path, {n} operasi", file=sys.stderr)


if __name__ == "__main__":
    main()
