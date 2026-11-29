"""Konfigurasi Layanan Integrasi DonorKita. Semua nilai dari environment; tidak ada rahasia di kode."""
import os


def _bool(name: str, default: str = "false") -> bool:
    return os.getenv(name, default).strip().lower() == "true"


def _list(name: str) -> list:
    return [x.strip() for x in os.getenv(name, "").split(",") if x.strip()]


class Settings:
    def __init__(self) -> None:
        self.donorkita_base_url = os.getenv("DONORKITA_BASE_URL", "https://donorkita.stei.site/api").rstrip("/")
        self.donorkita_api_key = os.getenv("DONORKITA_API_KEY", "").strip()
        self.kotasiaga_base_url = os.getenv("KOTASIAGA_BASE_URL", "https://2bintang1hati.stei.site/api").rstrip("/")
        self.kotasiaga_api_key = os.getenv("KOTASIAGA_API_KEY", "").strip()
        self.jelajahlokal_base_url = os.getenv("JELAJAHLOKAL_BASE_URL",
                                               "https://chitatomigoreng.stei.site/api").rstrip("/")
        self.jelajahlokal_api_key = os.getenv("JELAJAHLOKAL_API_KEY", "").strip()

        # Mode tiruan per upstream (AGENTS.md bagian 7). Kosong = ikut MOCK_MODE. Upstream tanpa API key
        # selalu tiruan, karena endpoint mereka mewajibkan X-API-Key.
        self.mock_mode = _bool("MOCK_MODE")
        self.mock_donorkita = self._mock_flag("MOCK_UPSTREAM_DONORKITA", self.donorkita_api_key)
        self.mock_kotasiaga = self._mock_flag("MOCK_UPSTREAM_KOTASIAGA", self.kotasiaga_api_key)
        self.mock_jelajahlokal = self._mock_flag("MOCK_UPSTREAM_JELAJAHLOKAL", self.jelajahlokal_api_key)
        self.mock_admin_api_key = os.getenv("MOCK_ADMIN_API_KEY", "").strip()

        # API key untuk pemanggil non-pengguna (kelompok lain, uji coba). Pengguna aplikasi memakai JWT DonorKita.
        self.api_keys = set(_list("INTEGRATION_API_KEYS"))

        self.timeout_s = float(os.getenv("UPSTREAM_TIMEOUT_S", "5"))
        self.cors_origins = _list("CORS_ORIGINS") or ["*"]

    def _mock_flag(self, name: str, api_key: str) -> bool:
        raw = os.getenv(name, "").strip().lower()
        if raw in ("true", "false"):
            wanted = raw == "true"
        else:
            wanted = self.mock_mode
        return wanted or not api_key


settings = Settings()
