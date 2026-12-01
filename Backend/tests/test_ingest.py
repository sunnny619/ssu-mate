"""ingest 통합 테스트: 테스트 DB(ssumate_test)에 alembic upgrade head 후 data/fake 를 넣는다.

- DB에 접속할 수 없으면 건너뛴다 (docker compose up -d 후 실행).
- manifest: data/fake/manifest.csv (환경변수 INGEST_TEST_MANIFEST 로 바꿀 수 있음). 없으면 적재 테스트는 건너뛴다.
- 사업 연결 규칙 단위 테스트는 manifest 없이 돈다 (트랜잭션 안에서 넣고 롤백).
"""
import logging
import os
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import pytest

pytest.importorskip("psycopg")
import psycopg  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402

from ingest import center, config  # noqa: E402
from ingest.__main__ import main as cli  # noqa: E402
from ingest.context import parse_program  # noqa: E402

BACKEND = Path(__file__).resolve().parents[1]
FAKE = BACKEND.parent / "data" / "fake"
TEST_DB = "ssumate_test"
COUNT_TABLES = ["organizations", "organization_aliases", "documents", "activities", "meetings", "programs",
                "program_documents", "participant_stats", "survey_responses", "staff_notes"]


def manifest_path() -> Path:
    return Path(os.environ.get("INGEST_TEST_MANIFEST") or FAKE / "manifest.csv")


# ── DB 준비 ──
@pytest.fixture(scope="module")
def db_url():
    base = urlsplit(config.database_url())       # postgresql://user:pw@host:port/db (alembic 이 URL 형식만 받음)
    admin = urlunsplit(base._replace(path="/postgres"))
    try:
        with psycopg.connect(admin, autocommit=True) as c:
            c.execute(f'DROP DATABASE IF EXISTS "{TEST_DB}" WITH (FORCE)')
            c.execute(f'CREATE DATABASE "{TEST_DB}"')
    except psycopg.OperationalError as e:
        pytest.skip(f"DB 접속 불가: {e.__class__.__name__}")
    url = urlunsplit(base._replace(path="/" + TEST_DB))
    old = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = url           # alembic env.py, ingest.config 모두 이 값을 먼저 쓴다
    command.upgrade(Config(str(BACKEND / "alembic.ini")), "head")
    yield url
    if old is None:
        os.environ.pop("DATABASE_URL", None)
    else:
        os.environ["DATABASE_URL"] = old
    with psycopg.connect(admin, autocommit=True) as c:
        c.execute(f'DROP DATABASE IF EXISTS "{TEST_DB}" WITH (FORCE)')


@pytest.fixture(scope="module")
def conn(db_url):
    with psycopg.connect(db_url, autocommit=True) as c:
        yield c


def q(conn, sql, params=None):
    return conn.execute(sql, params).fetchone()[0]


def counts(conn) -> dict:
    return {t: q(conn, f"SELECT count(*) FROM {t}") for t in COUNT_TABLES}


def load_all():
    m = str(manifest_path())
    assert cli(["seed-orgs", str(FAKE / "eval" / "labels.json")]) == 0
    for folder in ("club_union", "edge_cases", "startup_center"):
        assert cli(["files", str(FAKE / folder), "--manifest", m]) == 0
    assert cli(["staff-notes", str(FAKE / "startup_center" / "staff_notes.csv")]) == 0


@pytest.fixture(scope="module")
def loaded(conn):
    if not manifest_path().exists():
        pytest.skip(f"manifest 가 없음: {manifest_path()}")
    load_all()
    return counts(conn)


# ── 기대값 (club_union + edge_cases) ──
def test_club_documents(conn, loaded):
    where = "FROM documents WHERE source = 'club_union'"
    assert q(conn, f"SELECT count(*) {where}") == 60                         # 중복 1건 건너뜀
    assert q(conn, f"SELECT count(*) {where} AND is_current") == 59          # 수정본이 이전 버전을 내림
    assert q(conn, f"SELECT count(*) {where} AND extraction_status = 'failed'") == 2
    assert q(conn, f"SELECT count(*) {where} AND NOT pii_masked") == 0


def test_activities_and_meetings(conn, loaded):
    assert q(conn, "SELECT count(*) FROM activities") == 141
    assert q(conn, "SELECT count(*) FROM meetings") == 16
    assert q(conn, """SELECT count(*) FROM meetings m JOIN documents d ON d.id = m.document_id
                      WHERE d.org_resolved_by = 'upload_context'""") == 5
    # LLM 칸은 비어 있다
    assert q(conn, "SELECT count(*) FROM activities WHERE structured_at IS NOT NULL OR title IS NOT NULL") == 0


def test_version_chain(conn, loaded):
    rows = conn.execute("""SELECT d.title, d.is_current, s.title FROM documents d
                           LEFT JOIN documents s ON s.id = d.superseded_by
                           WHERE d.original_url = (SELECT original_url FROM documents
                                                   WHERE title = 'codeitda_2026-05_v2.pdf')
                           ORDER BY d.id""").fetchall()
    assert rows == [("codeitda_2026-05.pdf", False, "codeitda_2026-05_v2.pdf"),
                    ("codeitda_2026-05_v2.pdf", True, None)]


def test_startup_center(conn, loaded):
    rows = dict(conn.execute("""SELECT doc_type, count(*) FROM documents
                                WHERE source = 'startup_center' AND extraction_status = 'done' GROUP BY 1""").fetchall())
    assert rows == {"result_report": 3, "operation_plan": 1, "survey_result": 1}
    assert q(conn, "SELECT count(*) FROM survey_responses") == 45
    assert q(conn, "SELECT count(*) FROM survey_responses WHERE program_id IS NULL") == 45   # --program 없이 넣음
    assert q(conn, "SELECT count(*) FROM survey_responses WHERE extra ? 'program_name'") == 45
    assert q(conn, "SELECT count(*) FROM programs") == 3
    assert q(conn, "SELECT count(*) FROM staff_notes") == 9


def test_club2025_plan_then_result(conn, loaded):
    """실제 문서: 운영계획서(예산만) → 결과보고서 순서. 계획서에 참여 인원이 없어 planned 는 NULL."""
    row = conn.execute("""SELECT budget_krw, planned_participants, actual_participants, spent_krw,
                                 (SELECT count(*) FROM program_documents pd WHERE pd.program_id = p.id)
                          FROM programs p WHERE name = '창업동아리 육성 지원사업' AND program_year = 2025""").fetchone()
    assert row == (24000000, None, 52, 23150000, 2)


def test_no_attendee_names_after_masking(conn, loaded):
    from parsers import parse
    logging.getLogger("pdfminer").setLevel(logging.ERROR)
    names = set()
    for p in sorted((FAKE / "club_union" / "meeting_minutes").glob("*.pdf")):
        for r in parse(str(p), doc_type="meeting_minutes")["records"]:
            names |= set(r["_pii"]["names"])
    assert len(names) > 50
    texts = [t for row in conn.execute(
        """SELECT concat_ws(' ', agenda_report, agenda_unit, agenda_discussion, agenda_other, schedule_body, location)
           FROM meetings
           UNION ALL SELECT concat_ws(' ', body, location) FROM activities
           UNION ALL SELECT coalesce(raw_text, '') FROM documents""") for t in row]
    hits = [n for n in names if any(n in t for t in texts)]
    assert hits == []


def test_idempotent(conn, loaded):
    load_all()
    assert counts(conn) == loaded


def test_reprocess_guard(conn, loaded):
    f = str(FAKE / "club_union" / "activity_reports" / "neuron_2026-04.pdf")
    doc = q(conn, "SELECT id FROM documents WHERE title = 'neuron_2026-04.pdf'")
    n_before = q(conn, "SELECT count(*) FROM activities WHERE document_id = %s", (doc,))
    conn.execute("""UPDATE activities SET review_status = 'verified'
                    WHERE id = (SELECT min(id) FROM activities WHERE document_id = %s)""", (doc,))
    cli(["files", f, "--manifest", str(manifest_path()), "--reprocess"])        # 거부
    assert q(conn, "SELECT count(*) FROM activities WHERE document_id = %s AND review_status = 'verified'", (doc,)) == 1
    cli(["files", f, "--manifest", str(manifest_path()), "--reprocess", "--force"])
    assert q(conn, "SELECT count(*) FROM activities WHERE document_id = %s AND review_status = 'verified'", (doc,)) == 0
    assert q(conn, "SELECT count(*) FROM activities WHERE document_id = %s", (doc,)) == n_before
    assert q(conn, "SELECT extraction_attempts FROM documents WHERE id = %s", (doc,)) == 2


# ── 사업 연결 규칙 (가상 레코드, 롤백) ──
def _fields(**kw):
    return {"program_fields": {k: {"value": v} for k, v in kw.items()}}


def _doc(conn, doc_type, n):
    return q(conn, """INSERT INTO documents (source, doc_type, title, content_hash)
                      VALUES ('startup_center', %s, %s, %s) RETURNING id""", (doc_type, f"t{n}", f"rule-test-{n}"))


def _prog(conn):
    return conn.execute("""SELECT budget_krw, planned_participants, actual_participants, spent_krw
                           FROM programs WHERE name = '규칙 테스트 사업'""").fetchone()


def test_program_merge_rules(conn, db_url):
    base = dict(name="규칙 테스트 사업", program_year=2030)
    try:
        with conn.transaction():
            w = []
            # 1) 계획서의 참여 인원은 planned 로
            center.write_internal(conn, _doc(conn, "operation_plan", 1), "operation_plan",
                                  _fields(**base, budget_krw=100, actual_participants=60), w)
            assert _prog(conn) == (100, 60, None, None)
            # 2) 결과보고서가 계획서 값을 덮어씀, 빈 칸은 채움
            center.write_internal(conn, _doc(conn, "result_report", 2), "result_report",
                                  _fields(**base, budget_krw=120, actual_participants=55, spent_krw=110), w)
            assert _prog(conn) == (120, 60, 55, 110)
            # 3) 나중에 온 계획서(순위 낮음)는 덮어쓰지 못하고 경고
            w.clear()
            center.write_internal(conn, _doc(conn, "operation_plan", 3), "operation_plan",
                                  _fields(**base, budget_krw=90), w)
            assert _prog(conn) == (120, 60, 55, 110) and any("budget_krw" in x for x in w)
            # 4) 검수된 사업은 결과보고서라도 바꾸지 않고 경고만
            conn.execute("UPDATE programs SET review_status = 'verified' WHERE name = '규칙 테스트 사업'")
            w.clear()
            center.write_internal(conn, _doc(conn, "result_report", 4), "result_report",
                                  _fields(**base, budget_krw=130, spent_krw=100, team_count=5), w)
            assert _prog(conn) == (120, 60, 55, 110)
            assert q(conn, "SELECT team_count FROM programs WHERE name = '규칙 테스트 사업'") is None
            assert any("verified" in x for x in w)
            raise psycopg.Rollback()
    finally:
        assert q(conn, "SELECT count(*) FROM programs WHERE name = '규칙 테스트 사업'") == 0


def test_parse_program():
    assert parse_program("SSU 창업아이디어 경진대회:2025:1") == ("SSU 창업아이디어 경진대회", 2025, 1)
    assert parse_program("창업 멘토링 데이:2026") == ("창업 멘토링 데이", 2026, 1)
    assert parse_program("이름에:콜론:2025:2") == ("이름에:콜론", 2025, 2)
