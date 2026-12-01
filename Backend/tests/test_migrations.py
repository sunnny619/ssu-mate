"""Alembic 마이그레이션 테스트.

개발 DB를 건드리지 않도록 같은 서버에 임시 DB(ssumate_test_xxxx)를 만들어 쓰고 끝나면 지운다.
(downgrade base 는 public 의 테이블을 모두 지우므로 개발 DB에서 돌리면 안 된다)
DB에 접속할 수 없으면 실패한다 (SSU_MATE_SKIP_DB_TESTS=1 일 때만 건너뜀). docker compose up -d 후 실행.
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

from conftest import db_unavailable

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
        db_unavailable("DATABASE_URL 이 없음")
    base = make_url(_psycopg_url(raw))
    name = f"ssumate_test_{uuid.uuid4().hex[:8]}"
    admin = create_engine(base.set(database="postgres"), isolation_level="AUTOCOMMIT",
                          connect_args={"connect_timeout": 5})   # DB가 내려가 있으면 무한히 기다리지 않게
    try:
        with admin.connect() as c:
            c.execute(text(f'CREATE DATABASE "{name}"'))
    except Exception as e:  # DB 서버가 떠 있지 않음
        admin.dispose()
        db_unavailable(f"DB 접속 불가: {e.__class__.__name__}")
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


def test_head_roundtrip(alembic_cfg, engine):
    command.upgrade(alembic_cfg, "head")
    assert _counts(engine) == (21, 3, 1)       # + survey_responses, participant_stats, llm_runs, club_summaries (0003, 0008, 0009 는 칸만)

    web = "SELECT description FROM topics WHERE code = 'web_app'"
    assert _scalar(engine, web).startswith("웹\u00b7앱 개발을 배우거나")          # 0005
    assert "창업 경진대회\u00b7창업 해커톤" in _scalar(engine, "SELECT description FROM topics WHERE code = 'startup'")
    command.downgrade(alembic_cfg, "0004")     # 0005 만 되돌리기: 원래 문구로
    assert _scalar(engine, web).startswith("웹사이트, 모바일 앱")
    assert "창업 경진대회\u00b7해커톤" in _scalar(engine, "SELECT description FROM topics WHERE code = 'startup'")

    command.downgrade(alembic_cfg, "0003")     # 0004 만 되돌리기
    assert _counts(engine) == (19, 3, 1)
    assert _scalar(engine, "SELECT count(*) FROM information_schema.columns "
                           "WHERE table_name = 'staff_notes' AND column_name = 'pii_masked'") == 0

    command.downgrade(alembic_cfg, "0002")     # 0003 만 되돌리기
    assert _scalar(engine, "SELECT count(*) FROM information_schema.columns "
                           "WHERE table_name = 'survey_responses' AND column_name = 'extra'") == 0

    command.downgrade(alembic_cfg, "0001")     # 0002 되돌리기
    assert _counts(engine) == (17, 3, 1)
    assert _scalar(engine, "SELECT count(*) FROM information_schema.columns "
                           "WHERE table_name = 'programs' AND column_name = 'spent_krw'") == 0

    command.downgrade(alembic_cfg, "base")
    assert _counts(engine) == (0, 0, 0)

    command.upgrade(alembic_cfg, "head")
    assert _counts(engine) == (21, 3, 1)


# ---------------------------------------------------------------------
# 0002 제약 조건: 잘못된 값은 막히고, 정상 값은 들어간다
# ---------------------------------------------------------------------
SETUP = """
INSERT INTO documents (id, source, doc_type, title, content_hash)
VALUES (1, 'startup_center', 'result_report', '가상 결과보고서', 'hash-1');
INSERT INTO programs (id, name, program_year, budget_krw) VALUES (1, '가상 사업', 2026, 1000000);
"""


def _run_in_rollback(engine, sql):
    """SETUP 후 sql 을 실행하고 항상 되돌린다. 제약 위반이면 IntegrityError."""
    with engine.connect() as c:
        tx = c.begin()
        try:
            for stmt in (SETUP + sql).split(";"):
                if stmt.strip():
                    c.execute(text(stmt))
        finally:
            tx.rollback()


@pytest.fixture
def at_head(alembic_cfg):
    command.upgrade(alembic_cfg, "head")


@pytest.mark.parametrize("sql, constraint", [
    ("UPDATE programs SET spent_krw = 1000001 WHERE id = 1", "programs_spent_within_budget"),
    ("UPDATE programs SET spent_krw = -1 WHERE id = 1", "programs_spent_nonneg"),
    ("UPDATE programs SET team_count = -1 WHERE id = 1", "programs_team_count_nonneg"),
    ("INSERT INTO participant_stats VALUES (1, 1, 'grade', '1학년', -1)", "participant_stats_count_check"),
    ("INSERT INTO participant_stats VALUES (1, 1, 'major', '경영학과', 3)", "participant_stats_dimension_check"),
    ("INSERT INTO survey_responses (document_id, row_no) VALUES (1, 2);"
     "INSERT INTO survey_responses (document_id, row_no) VALUES (1, 2)", "survey_responses_document_row_unique"),
    ("INSERT INTO survey_responses (document_id, row_no, scores) VALUES (1, 2, '[1, 2]')",
     "survey_responses_scores_check"),
    ("INSERT INTO survey_responses (document_id, row_no, extra) VALUES (1, 2, '\"x\"')",
     "survey_responses_extra_object"),
])
def test_bad_values_rejected(at_head, engine, sql, constraint):
    with pytest.raises(IntegrityError) as e:
        _run_in_rollback(engine, sql)
    assert constraint in str(e.value)


def test_good_values_accepted(at_head, engine):
    _run_in_rollback(engine, """
        UPDATE programs SET spent_krw = 1000000, team_count = 12, cohort_label = '2기',
                            satisfaction_respondents = 40 WHERE id = 1;
        UPDATE programs SET budget_krw = NULL, spent_krw = 5 WHERE id = 1;
        INSERT INTO participant_stats VALUES (1, 1, 'grade', '1학년', 0);
        INSERT INTO participant_stats VALUES (1, 1, 'college', 'IT대학', 7);
        INSERT INTO survey_responses (id, document_id, program_id, row_no, response_id, scores, free_texts)
        VALUES (1, 1, 1, 2, 'R001', '{"전반적 만족도": 4.5}', '{"개선점": "멘토링 시간이 짧음"}');
        INSERT INTO pain_points (document_id, survey_response_id, program_id, category,
                                 mentioned_month, quote, extraction_model, prompt_version)
        VALUES (1, 1, 1, 'mentoring', DATE '2026-11-01', '멘토링 시간이 짧음', 'test', 'v0');
    """)


def test_survey_cascade(at_head, engine):
    """문서를 지우면 응답과 그 응답에서 나온 애로사항이 함께 지워진다."""
    with engine.connect() as c:
        tx = c.begin()
        try:
            for stmt in SETUP.split(";"):
                if stmt.strip():
                    c.execute(text(stmt))
            c.execute(text("INSERT INTO survey_responses (id, document_id, row_no) VALUES (1, 1, 2)"))
            c.execute(text("INSERT INTO pain_points (document_id, survey_response_id, category, mentioned_month,"
                           " quote, extraction_model, prompt_version)"
                           " VALUES (1, 1, 'space', DATE '2026-11-01', 'q', 'test', 'v0')"))
            c.execute(text("DELETE FROM documents WHERE id = 1"))
            assert c.execute(text("SELECT count(*) FROM survey_responses")).scalar() == 0
            assert c.execute(text("SELECT count(*) FROM pain_points")).scalar() == 0
        finally:
            tx.rollback()
