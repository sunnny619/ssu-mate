"""structuring 테스트 (네트워크 없이, 가짜 LLM 클라이언트).

임시 DB(ssumate_test_struct)에 alembic upgrade head 후, 테스트마다 필요한 행만 SQL 로 넣는다.
실제 API 를 부르는 테스트는 @pytest.mark.llm 이고 RUN_LLM_TESTS=1 일 때만 돈다.
"""
import json
import os
import re
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import psycopg
import pytest
from alembic import command
from alembic.config import Config

from conftest import db_unavailable
from ingest import config
from structuring import PROMPT_VERSION
from structuring import llm as llm_mod
from structuring import prompts, safety, vocab
from structuring.llm import LLMCallError, LLMResult, RateLimiter, call_with_retry
from structuring.runner import Runner

BACKEND = Path(__file__).resolve().parents[1]
FAKE = BACKEND.parent / "data" / "fake"
TEST_DB = "ssumate_test_struct"

BODY1 = "교내 중고 교재 거래 웹 서비스 1차 개발 회의 진행함.\n학과 게시판에 공개해 첫 주 가입자 40명 확보함."
BODY2 = "5월 정기회의. 축제 부스 운영 인원 배정함."
SECTIONS = {"보고안건": "시제품을 외부 매장 한 곳에 시범 납품함.",
            "논의안건": "작업실이 좁아 장비를 둘 곳이 없음.\n다음 회의는 셋째 주 목요일로 결정."}


# ── DB ──
@pytest.fixture(scope="module")
def db_url():
    if not os.environ.get("DATABASE_URL"):
        config.load_env()
    if not os.environ.get("DATABASE_URL"):
        db_unavailable("DATABASE_URL 이 없음")
    base = urlsplit(config.database_url())
    admin = urlunsplit(base._replace(path="/postgres"))
    try:
        with psycopg.connect(admin, autocommit=True, connect_timeout=5) as c:
            c.execute(f'DROP DATABASE IF EXISTS "{TEST_DB}" WITH (FORCE)')
            c.execute(f'CREATE DATABASE "{TEST_DB}"')
    except psycopg.OperationalError as e:
        db_unavailable(f"DB 접속 불가: {e.__class__.__name__}")
    url = urlunsplit(base._replace(path="/" + TEST_DB))
    old = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = url
    command.upgrade(Config(str(BACKEND / "alembic.ini")), "head")
    yield url
    os.environ["DATABASE_URL"] = old
    with psycopg.connect(admin, autocommit=True, connect_timeout=5) as c:
        c.execute(f'DROP DATABASE IF EXISTS "{TEST_DB}" WITH (FORCE)')


@pytest.fixture
def conn(db_url):
    with psycopg.connect(db_url, autocommit=True) as c:
        c.execute("TRUNCATE organizations, documents, programs, staff_notes, llm_runs RESTART IDENTITY CASCADE")
        seed(c)
        yield c


def seed(c):
    c.execute("INSERT INTO organizations (id, name, org_type) VALUES (1, '시험동아리', 'club')")
    c.execute("""INSERT INTO documents (id, source, org_id, org_resolved_by, doc_type, title, report_month, file_path,
                                        content_hash, pii_masked) VALUES
        (1, 'club_union', 1, 'upload_context', 'activity_report', 'a.pdf', '2030-05-01', 'club_union/a.pdf', 'h1', true),
        (2, 'club_union', 1, 'upload_context', 'meeting_minutes', 'm.pdf', '2030-05-01', 'club_union/m.pdf', 'h2', true),
        (3, 'startup_center', NULL, NULL, 'survey_result', 's.csv', NULL, 'startup_center/s.csv', 'h3', true)""")
    c.execute("""INSERT INTO activities (id, document_id, org_id, activity_month, activity_date, location, body,
                                         source_page, item_index) VALUES
        (1, 1, 1, '2030-05-01', '2030-05-02', '기획 인문관 101호 / 개발 공학관 202호', %s, 1, 0),
        (2, 1, 1, '2030-05-01', '2030-05-09', '학생회관', %s, 2, 1)""", (BODY1, BODY2))
    c.execute("""INSERT INTO meetings (id, document_id, org_id, meeting_date, attendee_count, agenda_report,
                                       agenda_discussion) VALUES (1, 2, 1, '2030-05-14', 8, %s, %s)""",
              (SECTIONS["보고안건"], SECTIONS["논의안건"]))
    c.execute("""INSERT INTO programs (id, name, program_year, ended_on) VALUES (1, '시험 사업', 2030, '2030-11-20')""")
    c.execute("""INSERT INTO survey_responses (id, document_id, program_id, row_no, response_id, free_texts) VALUES
        (1, 3, 1, 2, 'R1', '{"의견": "멘토 상담 시간이 너무 짧았어요."}'),
        (2, 3, NULL, 3, 'R2', '{"의견": "발표 장소가 좁아 불편했습니다."}'),
        (3, 3, 1, 4, 'R3', '{"의견": "아주 만족합니다."}')""")
    c.execute("""INSERT INTO staff_notes (id, noted_on, source_type, content, pii_masked) VALUES
        (1, '2030-06-03', '학생 상담', '팀들이 시제품 제작비를 구하지 못해 일정을 미루고 있다고 함.', true)""")


# ── 가짜 LLM ──
class FakeClient:
    """응답을 차례로 돌려준다. 각 응답은 dict(→ JSON), str(그대로), 예외, 또는 user 를 받는 함수."""
    model = "fake-model"

    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def generate(self, system, user, schema):
        self.calls.append({"system": system, "user": user, "schema": schema})
        r = self.responses.pop(0) if self.responses else {}
        if callable(r):
            r = r(user)
        if isinstance(r, Exception):
            raise r
        return LLMResult(text=r if isinstance(r, str) else json.dumps(r, ensure_ascii=False),
                         input_tokens=100, output_tokens=20, model="fake-model-001")


def page(no, **kw):
    base = {"page_no": no, "title": "제목", "activity_type": "meeting", "topics": [], "roles": [],
            "evidence_quote": "5월 정기회의.", "startup_signals": []}
    if no == 1:
        base.update(activity_type="project", topics=["web_app"], roles=["기획", "개발"],
                    evidence_quote="교내 중고 교재 거래 웹 서비스 1차 개발 회의 진행함.",
                    startup_signals=[{"type": "launch", "evidence_quote": "학과 게시판에 공개해 첫 주 가입자 40명 확보함."}])
    base.update(kw)
    return base


GOOD_ACT = {"pages": [page(1), page(2)]}


def run(conn, client, targets=("activities",), **kw):
    return Runner(conn, client, **kw).run(list(targets))


def q(conn, sql, params=None):
    return conn.execute(sql, params).fetchone()[0]


# ── 정상 흐름 ──
def test_activity_written_with_model_version(conn):
    c = FakeClient(GOOD_ACT)
    s = run(conn, c)
    assert (s.done, s.invalid, s.calls) == (2, 0, 1)
    row = conn.execute("SELECT activity_type, roles, extraction_model, prompt_version, structured_at IS NOT NULL "
                       "FROM activities WHERE id = 1").fetchone()
    assert row == ("project", ["개발", "기획"], "fake-model-001", PROMPT_VERSION, True)    # 응답의 모델 버전을 저장
    assert q(conn, "SELECT count(*) FROM activity_topics WHERE activity_id = 1") == 1
    assert q(conn, "SELECT signal_month::text FROM startup_signals WHERE activity_id = 1") == "2030-05-01"
    # 묶음 호출: llm_runs 는 대상마다 1행, 토큰은 첫 행에만
    runs = conn.execute("SELECT status, input_tokens FROM llm_runs ORDER BY id").fetchall()
    assert runs == [("ok", 100), ("ok", None)]
    # 입력에 마스킹된 본문과 장소가 들어가고, 시스템 프롬프트에 DB 분류 목록이 렌더링됨
    sent = json.loads(c.calls[0]["user"])
    assert [p["page_no"] for p in sent["pages"]] == [1, 2] and sent["pages"][0]["body"] == BODY1
    assert "- web_app (" in c.calls[0]["system"] and "{{" not in c.calls[0]["system"]


# ── 검증: 목록 밖 값, 없는 인용 → 다시 요청 → invalid ──
def test_out_of_list_value_retried_then_fixed(conn):
    bad = {"pages": [page(1, topics=["blockchain"]), page(2)]}
    c = FakeClient(bad, {"pages": [page(1)]})
    s = run(conn, c)
    assert (s.done, s.invalid, s.calls) == (2, 0, 2)
    retry = c.calls[1]["user"]
    assert "blockchain" in retry and "목록에 없음" in retry
    assert [p["page_no"] for p in json.loads(retry.split("\n\n앞선 답")[0])["pages"]] == [1]   # 틀린 페이지만
    assert q(conn, "SELECT attempts FROM llm_runs WHERE target_id = 1") == 2


def test_quote_not_in_body_twice_is_invalid(conn):
    bad = {"pages": [page(1, evidence_quote="본문에 없는 문장을 지어냄."), page(2)]}
    c = FakeClient(bad, {"pages": [page(1, evidence_quote="여전히 없는 문장.")]})
    s = run(conn, c)
    assert (s.done, s.invalid) == (1, 1)
    assert q(conn, "SELECT structured_at FROM activities WHERE id = 1") is None          # 비워 둠
    assert q(conn, "SELECT count(*) FROM activity_topics WHERE activity_id = 1") == 0
    status, err = conn.execute("SELECT status, error FROM llm_runs WHERE target_id = 1").fetchone()
    assert status == "invalid" and "그대로 있는 문장이 아님" in err


def test_signal_quote_must_be_in_body(conn):
    bad = {"pages": [page(1, startup_signals=[{"type": "launch", "evidence_quote": "앱 출시함."}]), page(2)]}
    s = run(conn, FakeClient(bad, bad))
    assert s.invalid == 1 and q(conn, "SELECT count(*) FROM startup_signals") == 0


def test_meeting_quote_from_other_section_rejected(conn):
    wrong = {"pain_points": [{"category": "space", "quote": "작업실이 좁아 장비를 둘 곳이 없음.", "section": "보고안건"}],
             "startup_signals": []}
    c = FakeClient(wrong, wrong)
    s = run(conn, c, targets=("meetings",))
    assert s.invalid == 1 and q(conn, "SELECT count(*) FROM pain_points") == 0
    assert "논의안건 섹션의 문장" in c.calls[1]["user"]                       # 어디에 있는지 알려 주고 다시 요청


def test_meeting_written(conn):
    ok = {"pain_points": [{"category": "space", "quote": "작업실이 좁아 장비를 둘 곳이 없음.", "section": "논의안건"}],
          "startup_signals": [{"type": "launch", "quote": "시제품을 외부 매장 한 곳에 시범 납품함.", "section": "보고안건"}]}
    s = run(conn, FakeClient(ok), targets=("meetings",))
    assert s.done == 1
    assert conn.execute("SELECT document_id, org_id, mentioned_month::text FROM pain_points").fetchone() == (2, 1, "2030-05-01")
    assert q(conn, "SELECT count(*) FROM startup_signals WHERE meeting_id = 1") == 1


def test_retry_answer_not_json_is_invalid_not_crash(conn):
    """다시 요청한 답도 JSON 이 아니면 그 대상만 invalid (예전에는 KeyError 로 실행 전체가 멈춤)."""
    s = run(conn, FakeClient({"pages": [page(1, topics=["blockchain"]), page(2)]}, "JSON 아님"))
    assert (s.done, s.invalid) == (1, 1)
    assert q(conn, "SELECT status FROM llm_runs WHERE target_id = 1") == "invalid"


def test_bad_json_retried(conn):
    s = run(conn, FakeClient("이건 JSON 이 아님", GOOD_ACT))
    assert s.done == 2 and s.calls == 2


# ── 검수 보호 ──
def test_reviewed_activity_is_not_touched(conn):
    conn.execute("""UPDATE activities SET activity_type = 'study', title = '사람이 고침', evidence_quote = '5월 정기회의.',
                    extraction_model = 'human', prompt_version = 'manual', extracted_at = now(), structured_at = now(),
                    review_status = 'corrected' WHERE id = 2""")
    c = FakeClient({"pages": [page(1)]})
    s = run(conn, c)
    assert s.protected == 1 and s.done == 1
    assert [p["page_no"] for p in json.loads(c.calls[0]["user"])["pages"]] == [1]   # 검수된 페이지는 보내지도 않음
    assert conn.execute("SELECT title, review_status FROM activities WHERE id = 2").fetchone() == ("사람이 고침", "corrected")


def test_reviewed_signal_protects_activity(conn):
    run(conn, FakeClient(GOOD_ACT))
    conn.execute("UPDATE startup_signals SET review_status = 'verified' WHERE activity_id = 1")
    s = run(conn, FakeClient({"pages": [page(2)]}), redo=True)
    assert s.protected == 1
    assert q(conn, "SELECT count(*) FROM startup_signals WHERE activity_id = 1 AND review_status = 'verified'") == 1


# ── 건너뛰기, --redo, 프롬프트 버전 ──
def test_same_input_skipped_and_redo(conn):
    run(conn, FakeClient(GOOD_ACT))
    c = FakeClient()
    s = run(conn, c)
    assert (s.skipped, s.calls) == (2, 0)
    s = run(conn, FakeClient(GOOD_ACT), redo=True)
    assert (s.done, s.calls) == (2, 1)
    assert q(conn, "SELECT count(*) FROM startup_signals WHERE activity_id = 1") == 1   # 지우고 다시 넣음 (중복 없음)


def test_model_change_reprocesses(conn):
    """건너뛰기 기준에 모델 ID 가 들어간다: 같은 입력이라도 모델을 바꾸면 다시 처리."""
    run(conn, FakeClient(GOOD_ACT))
    same = FakeClient()
    assert run(conn, same).skipped == 2 and same.calls == []
    other = FakeClient(GOOD_ACT)
    other.model = "other-model"
    s = run(conn, other)
    assert (s.done, s.skipped, s.calls) == (2, 0, 1)
    assert q(conn, "SELECT count(DISTINCT input_hash) FROM llm_runs WHERE target_id = 1") == 2


def test_switch_back_to_first_model_reprocesses(conn):
    """A 로 처리 → B 로 덮어씀 → 다시 A: 예전 A 기록이 ok 라도 지금 결과는 B 것이므로 다시 처리한다."""
    run(conn, FakeClient(GOOD_ACT))
    other = FakeClient(GOOD_ACT)
    other.model = "other-model"
    run(conn, other)
    back = FakeClient(GOOD_ACT)
    s = run(conn, back)
    assert (s.done, s.skipped) == (2, 0)
    assert run(conn, FakeClient()).skipped == 2                        # 이제 마지막 기록이 A 라서 건너뜀


def test_consecutive_api_errors_stop_run(conn):
    from structuring.runner import StopRun
    err = LLMCallError("API 오류 429: quota")
    r = Runner(conn, FakeClient(err, err, err, err), max_errors=2)
    with pytest.raises(StopRun, match="2번 연속"):
        r.run(["meetings", "notes"])
    assert r.stats.error == 2 and len(r.client.calls) == 2              # 2번째 오류에서 멈춤, 메모는 부르지 않음


def test_new_prompt_version_replaces_only_auto(conn, monkeypatch):
    real_render = prompts.render
    monkeypatch.setattr(prompts, "render", lambda v, n, t: real_render("v1", n, t) + f"\n({v})")
    run(conn, FakeClient(GOOD_ACT), version="v-first")
    conn.execute("UPDATE activities SET review_status = 'verified' WHERE id = 2")
    v2 = {"pages": [page(1, topics=["ai", "web_app"], startup_signals=[])]}
    s = run(conn, FakeClient(v2), version="v-next")
    assert s.done == 1 and s.protected == 1
    assert q(conn, "SELECT prompt_version FROM activities WHERE id = 1") == "v-next"
    assert q(conn, "SELECT count(*) FROM activity_topics WHERE activity_id = 1") == 2
    assert q(conn, "SELECT count(*) FROM startup_signals WHERE activity_id = 1") == 0      # v1 auto 결과는 교체됨
    assert q(conn, "SELECT prompt_version FROM activities WHERE id = 2") == "v-first"     # 검수된 행은 그대로


# ── 안전 ──
def test_unmasked_document_refused(conn):
    conn.execute("UPDATE documents SET pii_masked = false WHERE id = 1")
    c = FakeClient()
    s = run(conn, c)
    assert (s.refused, s.calls) == (2, 0)
    conn.execute("UPDATE staff_notes SET pii_masked = false")
    s = run(conn, c, targets=("notes",))
    assert (s.refused, s.calls) == (1, 0)


def test_document_outside_data_dir_refused(conn, monkeypatch):
    monkeypatch.delenv("LLM_ALLOW_REAL_DATA", raising=False)
    monkeypatch.setattr(safety, "allow_real_data", lambda: False)
    conn.execute("UPDATE documents SET file_path = 'C:/real/2026_report.pdf' WHERE id = 1")
    s = run(conn, FakeClient())
    assert s.refused == 2 and s.calls == 0


def test_real_data_dir_blocked(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "data_dir", lambda: tmp_path)
    monkeypatch.setattr(safety, "allow_real_data", lambda: False)
    with pytest.raises(safety.RealDataBlocked):
        safety.check_data_dir()
    monkeypatch.setattr(safety, "allow_real_data", lambda: True)
    assert safety.check_data_dir()                                    # 허용하면 경고만
    monkeypatch.setattr(config, "data_dir", lambda: safety.FAKE_DIR)
    monkeypatch.setattr(safety, "allow_real_data", lambda: False)
    assert safety.check_data_dir() == []


# ── API 오류, 재시도, 속도 제한 ──
def test_api_error_recorded_and_existing_kept(conn):
    run(conn, FakeClient(GOOD_ACT))
    s = run(conn, FakeClient(LLMCallError("API 오류 503: unavailable")), redo=True)
    assert s.error == 2
    assert q(conn, "SELECT count(*) FROM llm_runs WHERE status = 'error'") == 2
    assert q(conn, "SELECT structured_at IS NOT NULL FROM activities WHERE id = 1")        # 기존 결과 유지


def test_call_with_retry_backoff():
    from google.genai import errors
    sleeps, n = [], {"i": 0}

    def flaky():
        n["i"] += 1
        if n["i"] < 3:
            raise errors.APIError(429, {"error": {"message": "quota", "status": "RESOURCE_EXHAUSTED"}})
        return "ok"
    assert call_with_retry(flaky, RateLimiter(0), sleep=sleeps.append) == "ok"
    assert len(sleeps) == 2 and 2 <= sleeps[0] < 3 and 4 <= sleeps[1] < 5          # 2초, 4초 (+지터)

    def bad_request():
        raise errors.APIError(400, {"error": {"message": "bad", "status": "INVALID_ARGUMENT"}})
    with pytest.raises(LLMCallError, match="400"):
        call_with_retry(bad_request, RateLimiter(0), sleep=sleeps.append)


def test_sdk_retry_is_off():
    """SDK 자체 재시도는 꺼져 있고(attempts=1) 재시도는 call_with_retry 한 곳에서만 한다.
    (SDK 내부 속성을 본다: 문서는 기본 재시도가 있다고 하고 3.6.1 코드는 없어서, 버전이 바뀌어도 겹치지 않게 고정)"""
    c = llm_mod.GeminiClient(model="gemini-test", rpm=0, api_key="dummy-key-no-network")
    api = c.client._api_client
    assert api._http_options.retry_options.attempts == 1
    assert api._retry.stop.max_attempt_number == 1
    assert api._http_options.timeout == llm_mod.DEFAULT_TIMEOUT_S * 1000 or api._http_options.timeout > 0


def test_timeout_is_retried():
    class ReadTimeout(Exception):
        pass
    sleeps, n = [], {"i": 0}

    def slow():
        n["i"] += 1
        if n["i"] == 1:
            raise ReadTimeout("timed out")
        return "ok"
    assert call_with_retry(slow, RateLimiter(0), sleep=sleeps.append) == "ok" and len(sleeps) == 1

    def boom():
        raise KeyError("버그는 다시 시도하지 않는다")
    with pytest.raises(KeyError):
        call_with_retry(boom, RateLimiter(0), sleep=sleeps.append)


def test_rate_limiter_spacing():
    t, slept = [0.0], []
    lim = RateLimiter(10, clock=lambda: t[0], sleep=lambda d: (slept.append(d), t.__setitem__(0, t[0] + d)))
    lim.wait()
    lim.wait()
    assert slept == [6.0]                                              # 분당 10회 = 6초 간격


# ── 만족도, 메모 ──
def test_survey_month_rule_and_batch(conn):
    ok = {"pain_points": [{"response_id": "R1", "category": "mentoring", "quote": "멘토 상담 시간이 너무 짧았어요."}]}
    ok2 = {"pain_points": [{"response_id": "R2", "category": "space", "quote": "발표 장소가 좁아 불편했습니다."}]}
    c = FakeClient(ok, ok2)
    s = run(conn, c, targets=("surveys",))
    assert s.done == 3 and s.calls == 2                                # 사업별로 묶음 (연결됨 / 안 됨)
    rows = dict(conn.execute("SELECT source_ref, mentioned_month::text FROM pain_points").fetchall())
    assert rows["R1"] == "2030-11-01"                                  # 연결된 사업의 종료 월
    assert rows["R2"] == q(conn, "SELECT date_trunc('month', collected_at)::date::text FROM documents WHERE id = 3")
    assert json.loads(c.calls[0]["user"])["program"] == "시험 사업"


def test_survey_unknown_response_id_rejected(conn):
    bad = {"pain_points": [{"response_id": "R9", "category": "other", "quote": "아주 만족합니다."}]}
    s = run(conn, FakeClient(bad, bad, {"pain_points": []}), targets=("surveys",))
    assert s.invalid == 2                                              # 묶음 전체가 다시 요청 후에도 틀림


def test_note_written(conn):
    ok = {"pain_points": [{"category": "funding", "quote": "팀들이 시제품 제작비를 구하지 못해 일정을 미루고 있다고 함."}]}
    s = run(conn, FakeClient(ok), targets=("notes",))
    assert s.done == 1
    assert conn.execute("SELECT staff_note_id, mentioned_month::text FROM pain_points").fetchone() == (1, "2030-06-01")


# ── 프롬프트, 분류 목록 ──
def test_vocab_matches_db_checks(conn):
    def check_values(table, name_like):
        d = q(conn, """SELECT pg_get_constraintdef(c.oid) FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid
                       WHERE t.relname = %s AND pg_get_constraintdef(c.oid) LIKE %s""", (table, name_like))
        return re.findall(r"'([^']+)'", d)
    assert set(check_values("startup_signals", "%signal_type%")) == set(vocab.SIGNALS)
    assert set(check_values("pain_points", "%category%")) == set(vocab.PAIN_CATEGORIES)
    assert set(check_values("activities", "%roles%")) == set(vocab.ROLES)


def test_all_prompts_render(conn):
    from structuring.vocab import load_taxonomy
    tax = load_taxonomy(conn)
    versions = sorted(d.name for d in prompts.DIR.iterdir() if d.is_dir() and d.name.startswith("v"))
    assert "v1" in versions and "v2" in versions
    for v in versions:
        for name in prompts.NAMES:
            text = prompts.render(v, name, tax)
            assert "{{" not in text and "목록에 없는 값은 쓰지 않는다" in text, (v, name)


def test_fewshot_examples_not_from_fake_data():
    """예시 문장이 평가 데이터(data/fake)에서 온 것이 아닌지: 공백을 뺀 12자 조각이 하나도 겹치지 않아야 한다."""
    L = json.loads((FAKE / "eval" / "labels.json").read_text(encoding="utf-8"))
    corpus = [a["body"] for a in L["activities"]] + [a.get("location") or "" for a in L["activities"]]
    corpus += [t for m in L["meetings"] for t in list(m["sections"].values()) + [m["schedule"] or ""]]
    corpus += [p["quote"] for s in L["survey_responses"] for p in s["pain_points"]]
    corpus += [n["content"] for n in L["staff_notes"]]
    import csv
    with open(FAKE / "startup_center" / "survey_responses.csv", encoding="utf-8-sig") as f:
        corpus += [r["free_text"] for r in csv.DictReader(f)]
    big = "\n".join(re.sub(r"\s+", "", t or "") for t in corpus)
    for f in sorted(prompts.DIR.glob("v*/*.md")):
        name = f"{f.parent.name}/{f.name}"
        text = f.read_text(encoding="utf-8")
        example = text.split("## 예시", 1)[1]
        for s in re.findall(r'"([^"{}]{12,})"', example):
            sq = re.sub(r"\s+", "", s)
            overlap = [sq[i:i + 12] for i in range(len(sq) - 11) if sq[i:i + 12] in big]
            assert not overlap, f"{name}.md 예시가 data/fake 와 겹침: {overlap[:3]}"


# ── eval 지표 ──
def test_eval_metrics():
    from structuring.evaluate import match_pains, prf, quotes_match
    assert prf(3, 1, 2) == (0.75, 0.6, 2 * 0.75 * 0.6 / 1.35)
    assert prf(0, 0, 0) == (None, None, None)
    assert quotes_match("공간이 부족함", "회의실 공간이 부족함.")             # 포함 관계
    assert quotes_match("멘토 상담 시간이 너무 짧았어요", "멘토 상담 시간이 짧았어요")   # 비슷함
    assert not quotes_match("공간이 부족함", "예산이 모자람")
    gold = [("space", "회의실이 부족함"), ("funding", "재료비가 모자람")]
    pred = [("space", "회의실이 부족함."), ("other", "일정이 겹침")]
    pairs, missed, extra = match_pains(gold, pred)
    assert pairs == [(gold[0], pred[0])] and missed == [gold[1]] and extra == [pred[1]]


def test_eval_report_runs(conn, tmp_path, monkeypatch):
    """작은 정답 파일로 eval 이 끝까지 돌고 리포트가 만들어지는지."""
    from structuring import evaluate
    run(conn, FakeClient(GOOD_ACT))
    labels = {"activities": [{"doc": "club_union/a.pdf", "page_no": 1, "llm": {
        "title_reference": "교재 거래", "activity_type": "project", "topics": ["web_app"], "roles": ["기획", "개발"],
        "startup_signals": [{"type": "launch"}]}}], "meetings": [], "survey_responses": [], "staff_notes": []}
    (tmp_path / "labels.json").write_text(json.dumps(labels, ensure_ascii=False), encoding="utf-8")
    (tmp_path / "expected_stats.json").write_text(json.dumps({"startup_hard_negatives": [
        {"doc": "club_union/a.pdf", "page_no": 1, "title": "t", "why": "시험"}]}), encoding="utf-8")
    monkeypatch.setattr(evaluate, "REPORT_DIR", tmp_path / "reports")
    path, summary = evaluate.write_report(conn, tmp_path / "labels.json", PROMPT_VERSION)
    text = path.read_text(encoding="utf-8")
    assert "| 분야 집합 일치율 | 100.0% |" in text
    assert "| hard negative 오탐 | 1 / 1 |" in text and "hard negative 오탐 (목표 미달)" in text   # 일부러 오탐 1건

    # --tag, 예측 JSON, compare: b 의 분야를 하나 틀리게 바꾸면 'a만 맞힘' 으로 잡힌다
    path, _ = evaluate.write_report(conn, tmp_path / "labels.json", PROMPT_VERSION, tag="a", model="fake")
    assert path.name.startswith(f"{PROMPT_VERSION}_a_") and path.with_suffix(".json").exists()
    a = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
    assert a["models"] == ["fake-model-001"] and a["summary"]["호출 수"] == 1
    b = json.loads(json.dumps(a))
    b["tag"] = "b"
    b["pred"]["activities"]["club_union/a.pdf#1"]["topics"] = ["ai"]
    bp = tmp_path / "b.json"
    bp.write_text(json.dumps(b, ensure_ascii=False), encoding="utf-8")
    from structuring.compare import write_compare
    out, head = write_compare(path.with_suffix(".json"), bp, tmp_path / "labels.json", out=tmp_path / "cmp.md")
    text = out.read_text(encoding="utf-8")
    assert "| 분야 | 1 | 0 |" in text and "**a만 맞힘**" in text and "원문: 교내 중고 교재" in text
    assert "| 분야 집합 일치율 | 100.0% | 100.0% |" in head          # 요약 지표는 각 json 의 summary
    # 다른 모델로 거르면 집계가 비어 있다
    path2, _ = evaluate.write_report(conn, tmp_path / "labels.json", PROMPT_VERSION, tag="none", model="other")
    assert json.loads(path2.with_suffix(".json").read_text(encoding="utf-8"))["summary"]["호출 수"] == 0


# ── 반복 실행 (--repeat) ──
def test_repeat_aggregates_and_unstable_cases(conn, tmp_path, monkeypatch):
    """회차마다 다른 답: run_label 로 구분, 지표 평균·최소·최대, 흔들린 사례, 판단 기준."""
    from structuring import evaluate, repeat
    labels = {"taxonomy": {"topics": ["ai", "web_app"]},
              "activities": [{"doc": "club_union/a.pdf", "page_no": 1, "llm": {
                  "title_reference": "교재 거래", "activity_type": "project", "topics": ["web_app"], "roles": ["기획", "개발"],
                  "startup_signals": [{"type": "launch"}]}}],
              "meetings": [], "survey_responses": [], "staff_notes": []}
    (tmp_path / "labels.json").write_text(json.dumps(labels, ensure_ascii=False), encoding="utf-8")
    (tmp_path / "expected_stats.json").write_text(json.dumps({"startup_hard_negatives": []}), encoding="utf-8")
    monkeypatch.setattr(evaluate, "REPORT_DIR", tmp_path / "reports")
    other = {"pages": [page(1, topics=["ai", "web_app"]), page(2)]}         # 2회차만 분야가 다름
    rest = [{"pain_points": [], "startup_signals": []}, {"pain_points": []}, {"pain_points": []}, {"pain_points": []}]
    client = FakeClient(GOOD_ACT, *rest, other, *rest)
    res = repeat.run_repeat(conn, client, PROMPT_VERSION, 2, [("new", str(tmp_path / "labels.json"))], tag="t",
                            printer=lambda x: None)
    labels_in_db = [r for r, in conn.execute("SELECT DISTINCT run_label FROM llm_runs ORDER BY 1")]
    assert labels_in_db == [r["label"] for r in res["runs"]] and labels_in_db[0].endswith("-r1")
    topic = res["aggregate"]["new"]["분야 집합 일치율"]
    assert topic["values"] == [1.0, 0.0] and topic["mean"] == 0.5 and (topic["min"], topic["max"]) == (0.0, 1.0)
    assert ("활동 club_union/a.pdf#1", "topics", [["web_app"], ["ai", "web_app"]]) in res["unstable"]
    assert repeat.verdict(res["aggregate"]["new"]) == (False, True)      # 평균 50% 미달, hard negative 0건
    path = repeat.write_repeat(res)
    text = path.read_text(encoding="utf-8")
    assert "| 분야 집합 일치율 | 50.0% (0.0%~100.0%) | 100.0% | 0.0% |" in text
    assert "### topics (1건)" in text and path.with_suffix(".json").exists()
    # 비교표
    out, table = repeat.write_table([("A", str(path.with_suffix(".json")), "new")], out=tmp_path / "t.md")
    assert "| 분야 집합 일치율 | 50.0% (0.0%~100.0%) |" in table and "미달 / 달성" in table


def test_seed_is_passed_only_when_set():
    sent = []

    class Models:
        def generate_content(self, model, contents, config):
            sent.append(config.seed)
            raise llm_mod.LLMCallError("stop")
    c = llm_mod.GeminiClient(model="m", rpm=0, api_key="dummy-key-no-network")
    c.client = type("C", (), {"models": Models()})()
    for seed in (None, 42):
        c.seed = seed
        with pytest.raises(llm_mod.LLMCallError):
            c.generate("s", "u", {"type": "object"})
    assert sent == [None, 42]


# ── 실제 API (RUN_LLM_TESTS=1 일 때만) ──
@pytest.mark.llm
def test_real_api_note(conn):
    client = llm_mod.GeminiClient()
    s = run(conn, client, targets=("notes",))
    assert s.done + s.invalid == 1 and s.error == 0
    assert q(conn, "SELECT model FROM llm_runs") != ""
