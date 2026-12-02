"""API 설정: .env 에서 읽는다 (키 값은 로그, 응답에 넣지 않는다)."""
import os
from dataclasses import dataclass, field

from ingest import config

DEFAULT_ORIGINS = ("http://localhost:3000", "https://ssu-mate.vercel.app")
TOKEN_HEADER = "X-SSU-MATE-TOKEN"


def _env(name: str) -> str:
    return os.environ.get(name, "").split("#")[0].strip()


@dataclass
class Settings:
    allowed_origins: list = field(default_factory=lambda: list(DEFAULT_ORIGINS))
    api_token: str | None = None
    pool_max: int | None = None          # None 이면 api/db.py 가 정한다 (로컬 4, Supabase 2)

    @classmethod
    def from_env(cls) -> "Settings":
        config.load_env()
        origins = [o.strip() for o in _env("ALLOWED_ORIGINS").split(",") if o.strip()] or list(DEFAULT_ORIGINS)
        return cls(origins, _env("API_TOKEN") or None, int(_env("API_POOL_MAX")) if _env("API_POOL_MAX").isdigit() and int(_env("API_POOL_MAX")) > 0 else None)
