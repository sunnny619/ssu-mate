"""Alembic 실행 환경.

접속 정보는 .env 의 DATABASE_URL 에서 읽는다 (psycopg 3 드라이버).
.env 는 저장소 루트(docker-compose.yml 옆)에 있고, Backend/.env 가 있으면 그것을 먼저 쓴다.
alembic.ini 는 영문(ASCII)만 쓴다. Windows 에서 Alembic 이 cp949 로 읽어 한글이 있으면 깨진다.
"""
from logging.config import fileConfig
from pathlib import Path
import os

from alembic import context
from dotenv import load_dotenv
from sqlalchemy import create_engine, pool

BACKEND_DIR = Path(__file__).resolve().parents[1]
for env_file in (BACKEND_DIR / ".env", BACKEND_DIR.parent / ".env"):
    if env_file.exists():
        load_dotenv(env_file, override=False)

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# ORM 모델이 없으므로 autogenerate 는 쓰지 않는다. 변경은 손으로 쓴 마이그레이션으로만.
target_metadata = None


def database_url() -> str:
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL 이 없습니다. .env 에 postgresql+psycopg://... 형식으로 넣어 주세요.")
    # psycopg 3 드라이버를 쓰도록 맞춘다 (postgresql:// 는 SQLAlchemy 기본이 psycopg2)
    for prefix in ("postgresql://", "postgres://"):
        if url.startswith(prefix):
            url = "postgresql+psycopg://" + url[len(prefix):]
    return url


def run_migrations_offline() -> None:
    context.configure(url=database_url(), target_metadata=target_metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_engine(database_url(), poolclass=pool.NullPool)
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata,
                          transaction_per_migration=True)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
