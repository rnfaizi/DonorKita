"""Ekspor kontrak OpenAPI dari kode.

Pakai (dari root repo):
    python tools/export_openapi.py core > docs/openapi-core.yaml
    python tools/export_openapi.py auth > docs/openapi-auth.yaml
    python tools/export_openapi.py integration > docs/openapi-integration.yaml
"""
import os
import sys
import tempfile

import yaml

which = sys.argv[1] if len(sys.argv) > 1 else "core"
root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(root, f"{which}-service"))
os.environ.setdefault("CORE_DB_PATH", os.path.join(tempfile.mkdtemp(), "export.db"))
os.environ.setdefault("AUTH_DB_PATH", os.path.join(tempfile.mkdtemp(), "export-auth.db"))

from app.main import app  # noqa: E402

BASE = "https://donorkita.stei.site"
spec = app.openapi()
if which == "integration":
    # Layanan integrasi berjalan di Render (luar STB); ganti URL ini bila nama service di Render berbeda.
    spec["servers"] = [{"url": os.getenv("INTEGRATION_PUBLIC_URL", "https://donorkita-integration.onrender.com")}]
else:
    spec["servers"] = [{"url": BASE + ("/api" if which == "core" else "/api/auth")}]
schemes = {"BearerJWT": {"type": "http", "scheme": "bearer", "bearerFormat": "JWT"}}
if which in ("core", "integration"):
    schemes["ApiKey"] = {"type": "apiKey", "in": "header", "name": "X-API-Key"}
spec.setdefault("components", {}).setdefault("securitySchemes", {}).update(schemes)
yaml.safe_dump(spec, sys.stdout, allow_unicode=True, sort_keys=False)
