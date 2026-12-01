"""ingest 통합 테스트: 테스트 DB(ssumate_test)에 alembic upgrade head 후 data/fake 를 넣는다.

- DB에 접속할 수 없으면 실패한다 (SSU_MATE_SKIP_DB_TESTS=1 일 때만 건너뜀). docker compose up -d 후 실행.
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
from conftest import db_unavailable  # noqa: E402

BACKEND = Path(__file__).resolve().parents[1]
FAKE = BACKEND.parent / "data" / "fake"
TEST_DB = "ssumate_test"
CONNECT_TIMEOUT = 5      # DB가 내려가 있으면 무한히 기다리지 않고 실패하게 (Docker 포트 프록시가 연결을 받아 둠)
COUNT_TABLES = ["organizations", "organization_aliases", "documents", "activities", "meetings", "programs",
                "program_documents", "participant_stats", "survey_responses", "staff_notes"]


def manifest_path() -> Path:
    return Path(os.environ.get("INGEST_TEST_MANIFEST") or FAKE / "manifest.csv")


# ── DB 준비 ──
@pytest.fixture(scope="module")
def db_url():
    if not os.environ.get("DATABASE_URL"):
        config.load_env()
    if not os.environ.get("DATABASE_URL"):
        db_unavailable("DATABASE_URL 이 없음")
    base = urlsplit(config.database_url())       # postgresql://user:pw@host:port/db (alembic 이 URL 형식만 받음)
    admin = urlunsplit(base._replace(path="/postgres"))
    try:
        with psycopg.connect(admin, autocommit=True, connect_timeout=CONNECT_TIMEOUT) as c:
            c.execute(f'DROP DATABASE IF EXISTS "{TEST_DB}" WITH (FORCE)')
            c.execute(f'CREATE DATABASE "{TEST_DB}"')
    except psycopg.OperationalError as e:
        db_unavailable(f"DB 접속 불가: {e.__class__.__name__}")
    url = urlunsplit(base._replace(path="/" + TEST_DB))
    old = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = url           # alembic env.py, ingest.config 모두 이 값을 먼저 쓴다
    command.upgrade(Config(str(BACKEND / "alembic.ini")), "head")
    yield url
    if old is None:
        os.environ.pop("DATABASE_URL", None)
    else:
        os.environ["DATABASE_URL"] = old
    with psycopg.connect(admin, autocommit=True, connect_timeout=CONNECT_TIMEOUT) as c:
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
    # data/fake 가 있는데 manifest 가 없으면 실패로 둔다: skip 이면 CI 에서 적재 테스트가 조용히 빠져 통과한 것처럼 보인다.
    # data/fake 자체가 없는 환경(가상 데이터를 받지 않은 체크아웃)만 건너뛴다.
    if not FAKE.is_dir():
        pytest.skip(f"가상 데이터 폴더가 없음: {FAKE}")
    if not manifest_path().exists():
        pytest.fail(f"data/fake 는 있는데 manifest 가 없음: {manifest_path()} (업로드 맥락 없이는 기대값을 확인할 수 없음)")
    load_all()
    return counts(conn)


# ── 기대값 (club_union + edge_cases) ──
def test_club_documents(conn, loaded):
    where = "FROM documents WHERE source = 'club_union'"
    assert q(conn, f"SELECT count(*) {where}") == 60                         # 중복 1건 건너뜀
    # 현재 버전 56 = 60 - 수정본에 대체된 1 - 같은 동아리·같은 달의 경계 사례 3 (검수 필요, 현재 버전 아님)
    assert q(conn, f"SELECT count(*) {where} AND is_current") == 56
    assert q(conn, f"SELECT count(*) {where} AND extraction_status = 'failed'") == 2
    assert q(conn, f"SELECT count(*) {where} AND NOT pii_masked") == 0


def test_activities_and_meetings(conn, loaded):
    assert q(conn, "SELECT count(*) FROM activities") == 141
    assert q(conn, "SELECT count(*) FROM meetings") == 16
    assert q(conn, """SELECT count(*) FROM meetings m JOIN documents d ON d.id = m.document_id
                      WHERE d.org_resolved_by = 'upload_context'""") == 5
    # LLM 칸은 비어 있다
    assert q(conn, "SELECT count(*) FROM activities WHERE structured_at IS NOT NULL OR title IS NOT NULL") == 0


def test_same_club_month_not_auto_replaced(conn, loaded):
    """같은 동아리, 같은 보고 월의 활동보고서가 다른 URL 로 들어오면 자동 대체하지 않고 검수 필요로 남긴다."""
    rows = conn.execute("""SELECT file_path, is_current, extraction_status FROM documents
                           WHERE needs_review ORDER BY file_path""").fetchall()
    assert rows == [("edge_cases/growup_2026-09_long_body.pdf", False, "done"),
                    ("edge_cases/lockpick_2026-08_scanned.pdf", False, "failed"),
                    ("edge_cases/pixel_2026-04_blank_fields.pdf", False, "failed")]
    assert q(conn, "SELECT count(*) FROM documents WHERE needs_review AND review_reason LIKE '%%자동 대체하지 않음%%'") == 3
    # 원본은 그대로 현재 버전, 같은 활동이 현재 문서에 두 번 들어가지 않는다
    for f in ("growup_2026-09", "lockpick_2026-08", "pixel_2026-04"):
        assert q(conn, "SELECT is_current FROM documents WHERE file_path = %s",
                 (f"club_union/activity_reports/{f}.pdf",)) is True
    assert q(conn, """SELECT count(*) FROM (SELECT d.org_id, d.report_month FROM documents d
                      WHERE d.doc_type = 'activity_report' AND d.is_current GROUP BY 1, 2 HAVING count(*) > 1) x""") == 0
    # 같은 URL 수정본(v2)은 예전처럼 대체 (검수 필요 아님)
    assert q(conn, "SELECT needs_review FROM documents WHERE file_path = 'edge_cases/codeitda_2026-05_v2.pdf'") is False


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
    assert q(conn, "SELECT count(*) FROM staff_notes WHERE NOT pii_masked") == 0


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


# ── --reprocess 안전장치: 사람 작업이나 LLM 결과가 있으면 거부, --force 때만 진행 ──
def _min_act(conn, doc):
    return q(conn, "SELECT min(id) FROM activities WHERE document_id = %s", (doc,))


def _block_verified(conn, doc):
    conn.execute("UPDATE activities SET review_status = 'verified' WHERE id = %s", (_min_act(conn, doc),))


def _block_structured(conn, doc):
    # LLM 칸을 모두 채운 상태 (04 의 '모두 채우거나 모두 비우거나', 인용은 본문에 있어야 함)
    conn.execute("""UPDATE activities SET activity_type = 'study', title = 't', evidence_quote = left(body, 8),
                           extraction_model = 'test', prompt_version = 'v0', extracted_at = now(), structured_at = now()
                    WHERE id = %s""", (_min_act(conn, doc),))


def _block_signal(conn, doc):
    conn.execute("""INSERT INTO startup_signals (org_id, activity_id, signal_type, signal_month, evidence_quote,
                                                 extraction_model, prompt_version)
                    SELECT org_id, id, 'launch', activity_month, 'q', 'test', 'v0' FROM activities WHERE id = %s""",
                 (_min_act(conn, doc),))


def _block_pain(conn, doc):
    conn.execute("""INSERT INTO pain_points (document_id, category, mentioned_month, quote, extraction_model, prompt_version)
                    VALUES (%s, 'space', DATE '2026-05-01', 'q', 'test', 'v0')""", (doc,))


BLOCKERS = {
    "verified": (_block_verified, "검수된 활동",
                 "SELECT count(*) FROM activities WHERE document_id = %s AND review_status <> 'auto'"),
    "structured": (_block_structured, "LLM 구조화를 마친 활동",
                   "SELECT count(*) FROM activities WHERE document_id = %s AND structured_at IS NOT NULL"),
    "signal": (_block_signal, "창업 신호",
               "SELECT count(*) FROM startup_signals s JOIN activities a ON a.id = s.activity_id WHERE a.document_id = %s"),
    "pain_point": (_block_pain, "애로사항", "SELECT count(*) FROM pain_points WHERE document_id = %s"),
}
BLOCKER_DOCS = {"verified": "neuron_2026-04.pdf", "structured": "neuron_2026-05.pdf",
                "signal": "pixel_2026-05.pdf", "pain_point": "lockpick_2026-05.pdf"}


@pytest.mark.parametrize("kind", list(BLOCKERS))
def test_reprocess_guard(conn, loaded, capsys, kind):
    block, reason, count_sql = BLOCKERS[kind]
    title = BLOCKER_DOCS[kind]
    f = str(FAKE / "club_union" / "activity_reports" / title)
    doc = q(conn, "SELECT id FROM documents WHERE title = %s", (title,))
    n_acts = q(conn, "SELECT count(*) FROM activities WHERE document_id = %s", (doc,))
    attempts = q(conn, "SELECT extraction_attempts FROM documents WHERE id = %s", (doc,))
    block(conn, doc)
    assert q(conn, count_sql, (doc,)) == 1

    # --reprocess 만: 거부, 이유 출력, 아무것도 바뀌지 않음
    capsys.readouterr()
    cli(["files", f, "--manifest", str(manifest_path()), "--reprocess"])
    out = capsys.readouterr().out
    assert "재처리 거부" in out and reason in out and "--force" in out
    assert q(conn, count_sql, (doc,)) == 1
    assert q(conn, "SELECT extraction_attempts FROM documents WHERE id = %s", (doc,)) == attempts

    # --force: 진행, 막던 행이 지워지고 활동은 다시 들어감
    cli(["files", f, "--manifest", str(manifest_path()), "--reprocess", "--force"])
    assert q(conn, count_sql, (doc,)) == 0
    assert q(conn, "SELECT count(*) FROM activities WHERE document_id = %s", (doc,)) == n_acts
    assert q(conn, "SELECT count(*) FROM activities WHERE document_id = %s AND structured_at IS NOT NULL", (doc,)) == 0
    assert q(conn, "SELECT extraction_attempts FROM documents WHERE id = %s", (doc,)) == attempts + 1


def test_reprocess_without_blockers_needs_no_force(conn, loaded):
    title = "growup_2026-04.pdf"
    doc = q(conn, "SELECT id FROM documents WHERE title = %s", (title,))
    attempts = q(conn, "SELECT extraction_attempts FROM documents WHERE id = %s", (doc,))
    cli(["files", str(FAKE / "club_union" / "activity_reports" / title), "--manifest", str(manifest_path()),
         "--reprocess"])
    assert q(conn, "SELECT extraction_attempts FROM documents WHERE id = %s", (doc,)) == attempts + 1


# ── --program, 만족도 사업명·연도 열 보존 ──
SURVEY = FAKE / "startup_center" / "survey_responses.csv"


def _survey_link(conn):
    return conn.execute("""SELECT count(*), count(DISTINCT program_id), min(program_id)
                           FROM survey_responses r JOIN documents d ON d.id = r.document_id
                           WHERE d.doc_type = 'survey_result'""").fetchone()


def test_survey_extra_preserved(conn, loaded):
    rows = conn.execute("""SELECT extra ->> 'program_name', extra ->> 'program_year', extra ->> 'cohort', count(*)
                           FROM survey_responses GROUP BY 1, 2, 3""").fetchall()
    assert sorted(rows) == sorted([("SSU 창업아이디어 경진대회", "2025", "1", 15), ("창업 멘토링 데이", "2026", "1", 15),
                           ("창업동아리 육성 지원사업", "2025", "1", 15)])
    # 사업명은 서술형으로 잡히지 않는다 (애로사항 추출 대상이 아님)
    assert q(conn, "SELECT count(*) FROM survey_responses WHERE free_texts ? 'program_name'") == 0


def test_program_option(conn, loaded, capsys):
    m = str(manifest_path())
    pid = q(conn, "SELECT id FROM programs WHERE name = 'SSU 창업아이디어 경진대회' AND program_year = 2025 AND cohort = 1")
    assert _survey_link(conn) == (45, 0, None)                       # 기본: program_id NULL

    cli(["files", str(SURVEY), "--manifest", m, "--reprocess", "--program", "SSU 창업아이디어 경진대회:2025:1"])
    assert _survey_link(conn) == (45, 1, pid)

    # 없는 사업: 실패, 롤백되어 직전 연결이 그대로 남는다
    capsys.readouterr()
    cli(["files", str(SURVEY), "--manifest", m, "--reprocess", "--program", "없는 사업:2025:1"])
    out = capsys.readouterr().out
    assert "[실패]" in out and "사업이 없음" in out and "실패 1건" in out
    assert _survey_link(conn) == (45, 1, pid)

    # 원래대로 (연결 없이)
    cli(["files", str(SURVEY), "--manifest", m, "--reprocess"])
    assert _survey_link(conn) == (45, 0, None)


def test_link_surveys(conn, loaded, capsys):
    """extra 의 사업명, 연도, 기수로 program_id 채우기: 가상 데이터 45건 모두 3개 사업에 15건씩."""
    from ingest.link_surveys import link_surveys
    assert cli(["link-surveys", "--dry-run"]) == 0
    assert q(conn, "SELECT count(program_id) FROM survey_responses") == 0          # dry-run 은 저장 안 함
    assert cli(["link-surveys"]) == 0
    assert "연결 45건" in capsys.readouterr().out
    rows = conn.execute("""SELECT p.name, p.program_year, count(*) FROM survey_responses r
                           JOIN programs p ON p.id = r.program_id GROUP BY 1, 2""").fetchall()
    assert sorted(rows) == sorted([("SSU 창업아이디어 경진대회", 2025, 15), ("창업동아리 육성 지원사업", 2025, 15),
                                   ("창업 멘토링 데이", 2026, 15)])
    # 응답의 사업 키(group_key)와 연결된 사업이 서로 어긋나지 않는다
    assert q(conn, """SELECT count(DISTINCT (group_key, program_id)) FROM survey_responses""") == 3
    # 다시 실행해도 그대로 (이미 연결된 것은 건드리지 않음)
    assert link_surveys(conn) == {"linked": 0, "already": 45, "unmatched": []}


def test_link_surveys_reports_unmatched(conn, loaded):
    """맞는 사업이 없거나 여럿이면 채우지 않고 목록으로 보고한다."""
    from ingest.link_surveys import link_surveys
    doc = q(conn, "SELECT id FROM documents WHERE doc_type = 'survey_result'")
    try:
        with conn.transaction():
            conn.execute("""INSERT INTO survey_responses (document_id, row_no, response_id, extra) VALUES
                (%s, 900, 'X1', '{"program_name": "없는 사업", "program_year": "2025"}'),
                (%s, 901, 'X2', '{"program_name": "창업 멘토링 데이"}')""", (doc, doc))
            out = link_surveys(conn)
            assert out["linked"] == 0 and len(out["unmatched"]) == 2
            assert "맞는 사업이 없음" in out["unmatched"][0] and "연도가 없음" in out["unmatched"][1]
            assert q(conn, "SELECT count(*) FROM survey_responses WHERE row_no >= 900 AND program_id IS NOT NULL") == 0
            raise psycopg.Rollback()
    finally:
        assert q(conn, "SELECT count(*) FROM survey_responses WHERE row_no >= 900") == 0


# ── 사업 연결 규칙 (가상 레코드, 롤백) ──
def _fields(**kw):
    return {"program_fields": {k: {"value": v} for k, v in kw.items()}}


def _doc(conn, doc_type, n):
    return q(conn, """INSERT INTO documents (source, doc_type, title, content_hash)
                      VALUES ('startup_center', %s, %s, %s) RETURNING id""", (doc_type, f"t{n}", f"rule-test-{n}"))


def _prog(conn):
    return conn.execute("""SELECT budget_krw, planned_participants, actual_participants, spent_krw
                           FROM programs WHERE name = '규칙 테스트 사업'""").fetchone()


@pytest.mark.parametrize("protected", ["verified", "corrected"])
def test_program_merge_rules(conn, db_url, protected):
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
            conn.execute("UPDATE programs SET review_status = %s WHERE name = '규칙 테스트 사업'", (protected,))
            w.clear()
            center.write_internal(conn, _doc(conn, "result_report", 4), "result_report",
                                  {**_fields(**base, budget_krw=130, spent_krw=100, team_count=5),
                                   "participant_stats": {"grade": {"1학년": 3}}}, w)
            assert _prog(conn) == (120, 60, 55, 110)
            assert q(conn, "SELECT team_count FROM programs WHERE name = '규칙 테스트 사업'") is None
            assert any(protected in x for x in w)
            assert q(conn, """SELECT count(*) FROM participant_stats ps JOIN programs p ON p.id = ps.program_id
                              WHERE p.name = '규칙 테스트 사업'""") == 0
            raise psycopg.Rollback()
    finally:
        assert q(conn, "SELECT count(*) FROM programs WHERE name = '규칙 테스트 사업'") == 0


def test_parse_program():
    assert parse_program("SSU 창업아이디어 경진대회:2025:1") == ("SSU 창업아이디어 경진대회", 2025, 1)
    assert parse_program("창업 멘토링 데이:2026") == ("창업 멘토링 데이", 2026, 1)
    assert parse_program("이름에:콜론:2025:2") == ("이름에:콜론", 2025, 2)
