"""Alembic 마이그레이션 테스트.

개발 DB를 건드리지 않도록 같은 서버에 임시 DB(ssumate_test_xxxx)를 만들어 쓰고 끝나면 지운다.
(downgrade base 는 public 의 테이블을 모두 지우므로 개발 DB에서 돌리면 안 된다)
DB에 접속할 수 없으면 건너뛴다: docker compose up -d 후 실행.
"""
import os
import uuid
from pathlib import Path

import pytest

pytest.importorskip("alembic")
pytest.importorskip("psycopg")

from alembic import command
from alembic.config import Config
from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError

BACKEND_DIR = Path(__file__).resolve().parents[1]
for env_file in (BACKEND_DIR / ".env", BACKEND_DIR.parent / ".env"):
    if env_file.exists():
        load_dotenv(env_file, override=False)


def _psycopg_url(url: str) -> str:
    for prefix in ("postgresql://", "postgres://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


@pytest.fixture(scope="module")
def test_db_url():
    raw = os.environ.get("DATABASE_URL")
    if not raw:
        pytest.skip("DATABASE_URL 이 없음")
    base = make_url(_psycopg_url(raw))
    name = f"ssumate_test_{uuid.uuid4().hex[:8]}"
    admin = create_engine(base.set(database="postgres"), isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as c:
            c.execute(text(f'CREATE DATABASE "{name}"'))
    except Exception as e:  # DB 서버가 떠 있지 않음
        admin.dispose()
        pytest.skip(f"DB 접속 불가: {e.__class__.__name__}")
    try:
        yield base.set(database=name).render_as_string(hide_password=False)
    finally:
        with admin.connect() as c:
            c.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()


@pytest.fixture(scope="module")
def alembic_cfg(test_db_url):
    # env.py 는 os.environ 의 DATABASE_URL 을 먼저 쓴다 (load_dotenv override=False)
    old = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = test_db_url
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    yield cfg
    os.environ["DATABASE_URL"] = old


@pytest.fixture(scope="module")
def engine(test_db_url):
    eng = create_engine(test_db_url)
    yield eng
    eng.dispose()


def _scalar(engine, sql):
    with engine.connect() as c:
        return c.execute(text(sql)).scalar()


def _counts(engine):
    tables = _scalar(engine, "SELECT count(*) FROM pg_tables WHERE schemaname = 'public' "
                             "AND tablename <> 'alembic_version'")
    views = _scalar(engine, "SELECT count(*) FROM pg_views WHERE schemaname = 'public'")
    enums = _scalar(engine, "SELECT count(*) FROM pg_type t JOIN pg_namespace n ON n.oid = t.typnamespace "
                            "WHERE n.nspname = 'public' AND t.typtype = 'e'")
    return tables, views, enums


def test_baseline_roundtrip(alembic_cfg, engine):
    command.upgrade(alembic_cfg, "0001")
    assert _counts(engine) == (17, 3, 1)       # db/init 01~04 와 같은 상태
    assert _scalar(engine, "SELECT count(*) FROM topics") == 8
    assert _scalar(engine, "SELECT count(*) FROM activity_types") == 6

    command.downgrade(alembic_cfg, "base")
    assert _counts(engine) == (0, 0, 0)
    assert _scalar(engine, "SELECT count(*) FROM alembic_version") == 0
    # pgvector 확장은 남긴다
    assert _scalar(engine, "SELECT count(*) FROM pg_extension WHERE extname = 'vector'") == 1

    command.upgrade(alembic_cfg, "0001")
    assert _counts(engine) == (17, 3, 1)
