"""baseline: Alembic 이전 db/init 01~04 스키마

Revision ID: 0001
Revises:
Create Date: 2026-12-01

db/init/01~04 SQL을 순서대로 실행한다. 원본은 db/init 에 기록으로 남아 있고,
여기서 쓰는 사본(migrations/sql)은 04 의 BEGIN;/COMMIT; 두 줄만 뺐다
(Alembic 이 마이그레이션마다 트랜잭션을 연다).
"""
from pathlib import Path

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

SQL_DIR = Path(__file__).resolve().parents[1] / "sql"
BASELINE_FILES = [
    "01_schema.sql",
    "02_projects_and_seed.sql",
    "03_hardening.sql",
    "04_align_real_docs.sql",
]


def run_sql(sql: str) -> None:
    """SQL 문자열을 psycopg 연결에서 그대로 실행한다.

    op.execute 는 SQLAlchemy text() 를 거치며 ':이름' 을 바인드 변수로 읽고,
    psycopg 는 매개변수가 있으면 '%' 를 자리표시로 읽는다 (03 의 format('%I', '%L')).
    매개변수 없이 드라이버에 넘기면 둘 다 일어나지 않는다. 트랜잭션은 Alembic 것을 그대로 쓴다.
    """
    op.get_bind().connection.driver_connection.execute(sql)


def upgrade() -> None:
    for name in BASELINE_FILES:
        run_sql((SQL_DIR / name).read_text(encoding="utf-8"))


# public 스키마의 뷰·테이블·enum 을 모두 지운다.
#   - alembic_version 은 남긴다 (지우면 Alembic 이 버전 기록을 못 한다)
#   - 확장(pgvector)이 가진 객체는 건드리지 않는다 (확장 자체도 남긴다)
DROP_ALL = r"""
DO $$
DECLARE
    r record;
BEGIN
    FOR r IN
        SELECT c.relname FROM pg_class c
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'public' AND c.relkind IN ('v', 'm')
          AND NOT EXISTS (SELECT 1 FROM pg_depend d
                          WHERE d.classid = 'pg_class'::regclass AND d.objid = c.oid AND d.deptype = 'e')
    LOOP
        EXECUTE format('DROP VIEW IF EXISTS public.%I CASCADE', r.relname);
    END LOOP;

    FOR r IN
        SELECT c.relname FROM pg_class c
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p')
          AND c.relname <> 'alembic_version'
          AND NOT EXISTS (SELECT 1 FROM pg_depend d
                          WHERE d.classid = 'pg_class'::regclass AND d.objid = c.oid AND d.deptype = 'e')
    LOOP
        EXECUTE format('DROP TABLE IF EXISTS public.%I CASCADE', r.relname);
    END LOOP;

    FOR r IN
        SELECT t.typname FROM pg_type t
        JOIN pg_namespace n ON n.oid = t.typnamespace
        WHERE n.nspname = 'public' AND t.typtype = 'e'
          AND NOT EXISTS (SELECT 1 FROM pg_depend d
                          WHERE d.classid = 'pg_type'::regclass AND d.objid = t.oid AND d.deptype = 'e')
    LOOP
        EXECUTE format('DROP TYPE IF EXISTS public.%I CASCADE', r.typname);
    END LOOP;

    -- 03 [T12] 에서 바꾼 DB 기본 시간대를 되돌린다
    EXECUTE format('ALTER DATABASE %I RESET timezone', current_database());
END $$;
"""


def downgrade() -> None:
    run_sql(DROP_ALL)
