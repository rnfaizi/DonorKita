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
Layanan inti DonorKita (Health & Wellbeing, K02): mempertemukan permintaan darah dari rumah sakit dengan
pendonor sukarela terdekat, serta kegiatan donor, stok darah, dan notifikasi.

## Autentikasi

| Pemanggil | Header | Keterangan |
|---|---|---|
| Kelompok lain | `X-API-Key` | Key per kelompok, dapat dicabut. Minta ke tim DonorKita. |
| Pengguna aplikasi | `Authorization: Bearer <jwt>` | Dari `POST /auth/login`; berlaku 12 jam, perbarui lewat `POST /auth/refresh`. |

## Format respons

Sukses `{{"data", "meta": {{"seq", "updated_at", "source", "stale"}}}}`; error `{{"error": {{"code", "message", "request_id"}}}}`.
Pembaruan live: `GET /changes?since=<meta.seq>` setiap 5-10 detik.

Repo: https://github.com/rnfaizi/DonorKita
"""

TAGS = [
    ("umum", "Umum", "Cek layanan hidup."),
    ("auth", "Autentikasi", "Daftar akun, login (JWT), refresh token, akun saat ini."),
    ("kegiatan-donor", "Kegiatan donor", "Kegiatan donor terjadwal, slot per jam, dan reservasi. Endpoint baca terbuka untuk kelompok lain."),
    ("stok-darah", "Stok darah", "Stok darah per fasilitas (cukup / menipis / kritis). Terbuka untuk kelompok lain."),
    ("lokasi", "Fasilitas", "Fasilitas kesehatan: UDD, rumah sakit, BDRS. Terbuka untuk kelompok lain."),
    ("permintaan-darah", "Permintaan darah", "Pengajuan permintaan darah, verifikasi petugas, ringkasan per wilayah."),
    ("pencocokan", "Pencocokan & undangan", "Undangan untuk pendonor yang cocok, kode kedatangan, dan progres pencarian."),
    ("pendonor", "Pendonor", "Profil pendonor, pra-skrining, kelayakan, dan riwayat donor."),
    ("notifikasi", "Notifikasi", "Notifikasi dalam aplikasi."),
    ("perubahan", "Umpan perubahan", "Pembaruan live: poll `GET /changes?since=<meta.seq>` setiap 5 sampai 10 detik."),
    ("admin", "Admin", "Khusus admin: akun petugas dan API key kelompok lain."),
    ("mock", "Mock (demo)", "Hanya saat MOCK_MODE=true; memerlukan API key admin mock."),
]
LABEL = {slug: label for slug, label, _ in TAGS}
ORDER = [slug for slug, _, _ in TAGS]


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

    def _order(ops: dict) -> int:
        tag = (next(iter(ops.values())).get("tags") or ["umum"])[0]
        return ORDER.index(tag) if tag in ORDER else 99

    used = {t for ops in paths.values() for op in ops.values() if isinstance(op, dict) for t in op.get("tags", [])}
    spec = {
        "openapi": core.get("openapi", "3.1.0"),
        "info": {
            "title": "DonorKita API",
            "version": "1.0.0",
            "description": DESCRIPTION,
            "contact": {"name": "DonorKita (K02, Health) · Reza Nashwan Faizi 18224008",
                        "url": "https://github.com/rnfaizi/DonorKita"},
            "license": {"name": "Untuk tugas besar II3160 × II3140 ITB; data uji saja",
                        "url": f"{BASE}/docs/"},
        },
        "servers": [{"url": BASE, "description": "DonorKita di STB K02 (Cloudflare Tunnel)"}],
        "tags": [{"name": label, "description": d} for slug, label, d in TAGS if slug in used],
        "paths": dict(sorted(paths.items(), key=lambda kv: (_order(kv[1]), kv[0]))),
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
    for ops in spec["paths"].values():
        for op in ops.values():
            if isinstance(op, dict) and "tags" in op:
                op["tags"] = [LABEL.get(t, t) for t in op["tags"]]
    out = os.path.join(ROOT, "gateway", "docs", "openapi.yaml")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as fh:
        yaml.safe_dump(spec, fh, allow_unicode=True, sort_keys=False, width=110)
    n = sum(1 for ops in paths.values() for m in ops if m in ("get", "post", "put", "patch", "delete"))
    print(f"{out}: {len(paths)} path, {n} operasi", file=sys.stderr)


if __name__ == "__main__":
    main()
