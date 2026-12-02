"""/api/stats 와 고정 질문 캐시 테스트: 가짜 LLM, 임시 DB (test_tools 의 conn fixture). 실제 LLM 호출 없음."""
import json
import logging

import pytest
from fastapi.testclient import TestClient

from agent.cache import Cache
from api import fixed
from api.cache import SafeCache
from api.main import create_app
from api.settings import Settings
from test_api import FakeLLM, FakePool, answer, make, plan  # noqa: F401
from test_tools import conn, db_url  # noqa: F401  (fixture 재사용)

ORIGIN = "http://localhost:3000"
Q_TREND = "요즘 관심이 늘어난 분야는?"
AI = "AI 분야는 2026년 1학기 앞 3개월 1곳에서 2026년 2학기 3개월 5곳으로 늘었습니다(변화 +4곳)."


@pytest.fixture(autouse=True)
def cache_in_tmp(monkeypatch, tmp_path):
    import api.main as m
    monkeypatch.setattr(m, "build_cache", lambda: SafeCache(tmp_path))
    monkeypatch.setenv("CHAT_MODEL", "fake-chat")
    logging.getLogger("api").disabled = False


def trend_fake(n=3):
    return FakeLLM([plan(Q_TREND, "통계", ["분야"], tools=["trend_overview"])] * n, [answer((AI, ["trend:ai:change@2026-11"]))] * n)


# ── /api/stats ──
def test_stats_counts_come_from_the_database(conn):  # noqa: F811
    conn.execute("INSERT INTO programs (name, program_year, actual_participants, team_count, satisfaction_score, satisfaction_scale) "
                 "VALUES ('시험 사업', 2026, 40, 8, 4.25, 5.00)")
    pid = conn.execute("SELECT id FROM programs").fetchone()[0]
    did = conn.execute("""INSERT INTO documents (source, doc_type, title, file_path, content_hash, pii_masked)
                          VALUES ('startup_center', 'result_report', 't', 'startup_center/programs/X_result.pdf', 'h-x', true) RETURNING id""").fetchone()[0]
    conn.execute("INSERT INTO program_documents (program_id, document_id) VALUES (%s, %s)", (pid, did))
    try:
        r = make(conn, FakeLLM()).get("/api/stats")
        assert r.status_code == 200
        s = r.json()
        assert s["club_count"] == conn.execute("SELECT count(*) FROM organizations WHERE is_active").fetchone()[0] == 5
        assert s["document_count"] == conn.execute("SELECT count(*) FROM documents WHERE is_current AND pii_masked").fetchone()[0]
        first, last = conn.execute("SELECT min(activity_month), max(activity_month) FROM current_activities").fetchone()
        assert s["data_range"] == {"first": f"{first:%Y-%m}", "last": f"{last:%Y-%m}"} and s["months"] == sorted(s["months"])
        assert s["months"][0] == s["data_range"]["first"] and s["months"][-1] == s["data_range"]["last"]
        mine = next(a for a in s["assets"] if a["file"] == "X_result.pdf")
        assert mine == {"id": f"doc{did}", "type": "결과보고서", "year": 2026, "event": "시험 사업", "file": "X_result.pdf", "gist": "참여 40명, 8팀, 만족도 4.25/5.00"}
        survey = next(a for a in s["assets"] if a["type"] == "만족도 조사")
        assert survey["gist"].startswith("응답 ") and survey["file"] == "survey_responses.csv"
        assert s["internal_document_count"] == len(s["assets"])
        assert all("/" not in a["file"] and "raw_text" not in a for a in s["assets"])                       # 경로 없이 파일명만, 원문 없음
        assert [x["question"] for x in s["suggestions"]] == [x["question"] for x in fixed.SUGGESTIONS] and len(s["suggestions"]) == 4
        assert s["briefs"] and all(set(b) == {"club", "month", "what", "from", "to"} and b["to"] > b["from"] for b in s["briefs"])
        assert s["briefs"][0]["month"] == s["data_range"]["last"]
    finally:
        conn.execute("DELETE FROM program_documents")
        conn.execute("DELETE FROM documents WHERE content_hash = 'h-x'")
        conn.execute("DELETE FROM programs")


def test_stats_is_read_only_and_needs_the_same_token(conn):  # noqa: F811
    c = make(conn, FakeLLM(), token="t0k")
    assert c.get("/api/stats").status_code == 401
    assert c.get("/api/stats", headers={"X-SSU-MATE-TOKEN": "bad"}).status_code == 401
    assert c.get("/api/stats", headers={"X-SSU-MATE-TOKEN": "t0k"}).status_code == 200
    assert c.post("/api/stats", headers={"X-SSU-MATE-TOKEN": "t0k"}).status_code == 405                       # 읽기 전용: GET 만
    assert c.get("/api/stats", headers={"Origin": ORIGIN, "X-SSU-MATE-TOKEN": "t0k"}).headers["access-control-allow-origin"] == ORIGIN


def test_suggested_questions_are_unique_and_real_sentences():
    qs = [s["question"] for s in fixed.SUGGESTIONS]
    assert len(set(qs)) == len(qs) == 4 and all(q.strip() == q and 3 < len(q) <= 40 for q in qs)
    assert {"이번 학기 기획 거리 보여줘", "요즘 관심이 늘어난 분야는?", "반복되는 애로사항 TOP 3", "창업 가능성 있는 동아리는?"} == set(qs)
    assert all(s["id"] and s["title"] and s["desc"] for s in fixed.SUGGESTIONS)


# ── 고정 질문 캐시 ──
def post(c, q, history=None):
    return c.post("/api/chat", json={"question": q, "history": history or []})


def test_fixed_question_second_time_costs_zero_llm_calls_and_is_marked(conn):  # noqa: F811
    llm = trend_fake()
    c = make(conn, llm)
    first = post(c, Q_TREND).json()
    assert first["usage"]["llm_calls"] == 2 and first["usage"]["cache_hit"] is False and len(llm.calls) == 2
    n = len(llm.calls)
    second = post(c, "  " + Q_TREND + "  ").json()                                                          # 공백이 달라도 같은 질문
    assert len(llm.calls) == n                                                                                 # LLM 0회
    assert second["usage"] == {"llm_calls": 0, "input_tokens": 0, "output_tokens": 0, "cache_hit": True}
    assert second["sentences"] == first["sentences"] and second["tool_calls"] == first["tool_calls"]


def test_cache_hit_ignores_history_and_works_without_an_llm_client(conn):  # noqa: F811
    c = make(conn, trend_fake())
    post(c, Q_TREND)
    app = create_app(Settings([ORIGIN], None), FakePool(conn), lambda: (_ for _ in ()).throw(SystemExit("키 없음")))   # LLM 설정이 없는 인스턴스
    hit = post(TestClient(app, raise_server_exceptions=False), Q_TREND, history=[{"role": "user", "text": "앞 질문"}] * 6)
    assert hit.status_code == 200 and hit.json()["usage"]["cache_hit"] is True                                   # 같은 캐시 폴더, 같은 데이터 지문


def test_fixed_cache_depends_on_the_data_fingerprint_and_model(conn, monkeypatch):  # noqa: F811
    llm = trend_fake()
    c = make(conn, llm)
    post(c, Q_TREND)
    n = len(llm.calls)
    conn.execute("INSERT INTO staff_notes (noted_on, source_type, content, pii_masked) VALUES ('2030-01-01', 'x', 'y', true)")   # 데이터가 바뀜
    try:
        again = post(c, Q_TREND).json()
        assert again["usage"]["cache_hit"] is False and len(llm.calls) > n                                      # 답변을 다시 만든다 (계획은 에이전트 캐시)
    finally:
        conn.execute("DELETE FROM staff_notes WHERE content = 'y'")
    monkeypatch.setenv("CHAT_MODEL", "other-model")                                                              # 모델이 바뀌어도 새로 만든다
    assert post(c, Q_TREND).json()["usage"]["cache_hit"] is False


def test_only_fixed_questions_and_only_complete_answers_are_stored(conn):  # noqa: F811
    llm = FakeLLM([plan("딥러닝 질문", "내부", ["딥러닝"])] * 2, [answer(("딥러닝 기록이 있습니다.", []))] * 2)
    c = make(conn, llm)
    r1, r2 = post(c, "딥러닝 질문").json(), post(c, "딥러닝 질문").json()
    assert r1["usage"]["cache_hit"] is False and r2["usage"]["cache_hit"] is False                              # 고정 질문이 아니면 응답 캐시 없음
    # 고정 질문이라도 자료 없음(abstain) 답은 저장하지 않는다
    monkey_llm = FakeLLM([plan(Q_TREND, "내부", ["없는단어xyz"])] * 2)
    c2 = make(conn, monkey_llm)
    a1, a2 = post(c2, "반복되는 애로사항 TOP 3").json(), post(c2, "반복되는 애로사항 TOP 3").json()
    assert a1["abstained"] is True and a2["usage"]["cache_hit"] is False
    assert fixed.cacheable({"sentences": [], "abstained": False}) is False and fixed.cacheable({"sentences": [{}], "abstained": True}) is False


def test_cache_hit_survives_a_read_only_filesystem(conn, monkeypatch, tmp_path):  # noqa: F811
    blocker = tmp_path / "f"
    blocker.write_text("x", encoding="utf-8")
    import api.main as m
    monkeypatch.setattr(m, "build_cache", lambda: SafeCache(blocker / "cache"))                                 # 쓸 수 없는 위치
    llm = trend_fake()
    c = make(conn, llm)
    assert post(c, Q_TREND).status_code == 200                                                                   # 저장 실패해도 답은 나간다
    assert post(c, Q_TREND).json()["usage"]["cache_hit"] is False and len(llm.calls) == 4                        # 적중은 없지만 죽지 않는다
