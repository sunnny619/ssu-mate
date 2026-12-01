"""접속 정보, 경로는 코드에 박지 않고 .env 에서 읽는다 (DATABASE_URL, DATA_DIR)."""
import os
from pathlib import Path

from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_DIR = BACKEND_DIR.parent


def load_env() -> None:
    # Backend/.env 가 있으면 먼저, 없으면 저장소 루트 .env (docker-compose.yml 옆)
    for env_file in (BACKEND_DIR / ".env", REPO_DIR / ".env"):
        if env_file.exists():
            load_dotenv(env_file, override=False)


def database_url() -> str:
    """psycopg.connect 에 넘길 접속 문자열 (SQLAlchemy 형식 'postgresql+psycopg://' 도 받는다)."""
    load_env()
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise SystemExit("DATABASE_URL 이 없습니다. .env 에 넣어 주세요.")
    return url.replace("postgresql+psycopg://", "postgresql://", 1)


def data_dir() -> Path | None:
    """DATA_DIR: 문서 파일의 기준 폴더. 상대경로면 저장소 루트 기준.
    documents.file_path 는 이 폴더 기준 상대경로로 저장한다 (PC 마다 다른 절대경로가 DB에 남지 않게)."""
    load_env()
    raw = os.environ.get("DATA_DIR")
    if not raw:
        return None
    p = Path(raw)
    return (p if p.is_absolute() else REPO_DIR / p).resolve()
