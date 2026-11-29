"""Format respons klaster: {data, meta} dan {error: {code, message, request_id}} (AGENTS.md bagian 3)."""
from datetime import datetime, timezone
from typing import Any, Dict, Optional


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, extra: Optional[dict] = None):
        super().__init__(message)
        self.status, self.code, self.message, self.extra = status, code, message, extra or {}


def ok(data: Any, upstreams: Dict[str, dict], seq: int = 0, **extra_meta) -> dict:
    used = [u for u in upstreams.values() if u.get("used")]
    meta = {
        "seq": seq,
        "updated_at": now_iso(),
        "source": "mock" if any(u["source"] == "mock" for u in used) else "live",
        "stale": any(u["stale"] or not u["available"] for u in used),
        "upstreams": {name: {k: v for k, v in u.items() if k != "used"} for name, u in upstreams.items()},
    }
    meta.update(extra_meta)
    return {"data": data, "meta": meta}
