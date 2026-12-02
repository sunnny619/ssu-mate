"""FastAPI 테스트: TestClient + 가짜 LLM (네트워크, API 키 없음. 실제 LLM 호출 금지).
임시 DB 에 정답 데이터를 넣어 둔 상태 (test_tools 의 conn fixture) 를 가짜 풀로 감싸서 쓴다.
"""
import json
import logging
from contextlib import contextmanager

import psycopg
import psycopg_pool
import pytest
from fastapi.testclient import TestClient

from agent import loop as agent_loop, sanitize as sanitize_mod
from agent.llm import ChatResult, QuotaExceeded
from api.main import QUOTA_MESSAGE, create_app
from api.settings import Settings
from structuring.llm import LLMCallError
from test_tools import conn, db_url  # noqa: F401  (fixture 재사용)

ORIGIN = "http://localhost:3000"


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    monkeypatch.setattr(sanitize_mod, "STRICT", True)
    monkeypatch.setattr(agent_loop, "Cache", agent_loop.Cache)          # 캐시는 임시 폴더로 (실제 .cache 를 건드리지 않음)
    logging.getLogger("api").disabled = False                         # 앞서 돈 alembic 의 fileConfig 가 기존 로거를 꺼 둘 수 있다
    import api.main as m
    monkeypatch.setattr(m, "build_cache", lambda: agent_loop.Cache(tmp_path))


def res(obj):
    return ChatResult(text=json.dumps(obj, ensure_ascii=False), input_tokens=100, output_tokens=20, model="fake", thinking="LOW")


def plan(rewritten, qtype, keywords=(), tools=()):
    return res({"rewritten": rewritten, "type": qtype, "keywords": list(keywords), "start_month": None, "end_month": None,
                "tools": [{"name": n, "start": None, "end": None} for n in tools]})


def answer(*sents, abstained=False):
    return res({"sentences": [{"text": t, "source_ids": ids} for t, ids in sents], "abstained": abstained})


class FakeLLM:
    model = "fake"

    def __init__(self, plan=(), answer=(), error=None):
        self.q = {"plan": list(plan), "answer": list(answer)}
        self.calls, self.error = [], error

    def generate(self, purpose, system, messages, schema=None):
        self.calls.append({"purpose": purpose, "text": messages[0].text})
        if self.error:
            raise self.error
        if self.q[purpose]:
            return self.q[purpose].pop(0)
        raise AssertionError(f"예상하지 못한 LLM 호출: {purpose}")


class FakePool:
    def __init__(self, c):
        self.c = c

    @contextmanager
    def connection(self, timeout=None):
        yield self.c


class BrokenPool:
    @contextmanager
    def connection(self, timeout=None):
        raise psycopg_pool.PoolTimeout("연결 시간 초과")
        yield


def make(conn, llm=None, token=None, origins=None, pool=None):  # noqa: F811
    s = Settings(origins or [ORIGIN], token)
    app = create_app(s, pool or FakePool(conn), (lambda: llm) if llm is not None else None)
    return TestClient(app, raise_server_exceptions=False)


def first_ids(conn, kw, n=1):  # noqa: F811
    from agent import tools
    return [i.id for i in tools.run_tool(conn, "search_evidence", {"keywords": [kw], "limit": 20}).items if i.id.startswith(("act:", "meet:"))][:n]


# ── 정상 답변 ──
def test_chat_returns_sentences_with_tag_and_sources(conn):  # noqa: F811
    ids = first_ids(conn, "딥러닝", 5)
    llm = FakeLLM([plan("딥러닝 스터디?", "내부", ["딥러닝"])], [answer(("딥러닝 스터디 기록이 있습니다.", ids))])
    r = make(conn, llm).post("/api/chat", json={"question": "딥러닝 스터디?"})
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {"sentences", "abstained", "tool_calls", "usage"} and body["abstained"] is False
    s = body["sentences"][0]
    assert s["tag"] == "동아리" and s["text"] == "딥러닝 스터디 기록이 있습니다."
    assert len(s["sources"]) == min(3, len(ids)) and s["total_sources"] == len(ids)             # 대표 3개 + 전체 수
    src = s["sources"][0]
    assert set(src) == {"id", "label", "org", "file", "page_or_date"} and src["file"].endswith(".pdf") and "/" not in src["file"]
    assert body["tool_calls"][0]["name"] == "search_evidence" and body["tool_calls"][0]["ok"] is True
    assert isinstance(body["tool_calls"][0]["ms"], int)
    assert body["usage"] == {"llm_calls": 2, "input_tokens": 200, "output_tokens": 40, "cache_hit": False}


def test_abstain_and_external_notice(conn):  # noqa: F811
    r = make(conn, FakeLLM([plan("블록체인?", "내부", ["블록체인xyz"])])).post("/api/chat", json={"question": "블록체인?"})
    b = r.json()
    assert r.status_code == 200 and b["abstained"] is True and "notice" not in b
    assert all(s["tag"] == "일반" and s["sources"] == [] and s["total_sources"] == 0 for s in b["sentences"])
    assert b["usage"]["llm_calls"] == 1
    r2 = make(conn, FakeLLM([plan("맛집 알려줘", "외부", ["맛집xyz"])])).post("/api/chat", json={"question": "맛집"})
    b2 = r2.json()
    assert b2["notice"] == "외부 검색은 아직 지원하지 않습니다." and b2["abstained"] is True
    assert all(s["text"] != b2["notice"] for s in b2["sentences"])


def test_general_question_is_answered_with_the_general_tag(conn):  # noqa: F811
    llm = FakeLLM([plan("목표 잡는 법", "일반")], [answer(("대상과 기간, 기대 변화를 먼저 적으세요.", []))])
    b = make(conn, llm).post("/api/chat", json={"question": "기획안 쓸 때 목표를 어떻게 잡아?"}).json()
    assert b["abstained"] is False and b["sentences"][0]["tag"] == "일반" and b["tool_calls"] == []


def test_question_is_validated(conn):  # noqa: F811
    c = make(conn, FakeLLM())
    for bad in ({}, {"question": ""}, {"question": "   "}, {"question": "가" * 501}, {"question": "q", "history": [{"role": "x", "text": "a"}]}):
        r = c.post("/api/chat", json=bad)
        assert r.status_code == 422 and r.json()["error"] == "invalid_request", bad


# ── history ──
def test_only_the_last_four_history_turns_are_used_and_old_numbers_are_removed(conn):  # noqa: F811
    names = ["가가", "나나", "다다", "라라", "마마", "바바", "사사"]
    hist = [{"role": "user" if i % 2 == 0 else "assistant", "text": f"{names[i]} 이야기 {i}0곳"} for i in range(7)]
    llm = FakeLLM([plan("블록체인?", "내부", ["블록체인xyz"])])
    make(conn, llm).post("/api/chat", json={"question": "그건?", "history": hist})
    sent = json.loads(llm.calls[0]["text"])
    assert [h["text"].split()[0] for h in sent["history"]] == ["라라", "마마", "바바", "사사"]            # 5턴 이상이면 마지막 4턴
    assistant = [h for h in sent["history"] if h["role"] == "assistant"]
    assert assistant and all(not any(ch.isdigit() for ch in h["text"]) for h in assistant)
    assert "0곳" in next(h["text"] for h in sent["history"] if h["role"] == "user")                  # 사용자 말은 그대로


def test_history_is_optional_and_empty_by_default(conn):  # noqa: F811
    llm = FakeLLM([plan("블록체인?", "내부", ["블록체인xyz"])])
    make(conn, llm).post("/api/chat", json={"question": "블록체인?"})
    assert json.loads(llm.calls[0]["text"])["history"] == []


# ── 오류 ──
def test_daily_quota_becomes_503(conn, caplog):  # noqa: F811
    r = make(conn, FakeLLM(error=QuotaExceeded("429 per day"))).post("/api/chat", json={"question": "q"})
    assert r.status_code == 503 and r.json() == {"error": "daily_quota", "message": QUOTA_MESSAGE}
    assert QUOTA_MESSAGE == "오늘 LLM 사용 한도를 다 썼습니다. 17:00 이후 다시 시도해 주세요."


def test_llm_error_becomes_502_without_stack_trace(conn, caplog):  # noqa: F811
    with caplog.at_level(logging.ERROR, logger="api"):
        r = make(conn, FakeLLM(error=LLMCallError("boom secret-detail"))).post("/api/chat", json={"question": "q"})
    assert r.status_code == 502 and r.json()["error"] == "llm_error"
    assert "boom" not in r.text and "Traceback" not in r.text
    assert "Traceback" in caplog.text                                        # 스택트레이스는 로그에만


def test_llm_not_configured_is_502(conn, monkeypatch):  # noqa: F811
    def no_model():
        raise SystemExit("CHAT_MODEL 이 없습니다")
    app = create_app(Settings([ORIGIN], None), FakePool(conn), no_model)
    r = TestClient(app, raise_server_exceptions=False).post("/api/chat", json={"question": "q"})
    assert r.status_code == 502 and "CHAT_MODEL" not in r.text


def test_db_errors_become_500(conn, caplog):  # noqa: F811
    with caplog.at_level(logging.ERROR, logger="api"):
        r = make(conn, FakeLLM(), pool=BrokenPool()).post("/api/chat", json={"question": "q"})
    assert r.status_code == 500 and r.json()["error"] == "db_error" and "Traceback" not in r.text
    assert make(conn, FakeLLM(), pool=BrokenPool()).get("/api/sources/act:1").status_code == 500


def test_unexpected_errors_become_500_with_cors_headers(conn):  # noqa: F811
    class Boom(FakeLLM):
        def generate(self, *a, **k):
            raise RuntimeError("내부 비밀 경로 C:/x")
    r = make(conn, Boom()).post("/api/chat", json={"question": "q"}, headers={"Origin": ORIGIN})
    assert r.status_code == 500 and r.json()["error"] == "internal" and "비밀" not in r.text
    assert r.headers["access-control-allow-origin"] == ORIGIN


# ── 토큰, CORS ──
def test_token_is_checked_when_configured(conn):  # noqa: F811
    llm = FakeLLM([plan("블록체인?", "내부", ["블록체인xyz"])])
    c = make(conn, llm, token="s3cret")
    assert c.post("/api/chat", json={"question": "q"}).status_code == 401
    r = c.post("/api/chat", json={"question": "q"}, headers={"X-SSU-MATE-TOKEN": "wrong"})
    assert r.status_code == 401 and r.json()["error"] == "unauthorized" and "s3cret" not in r.text
    assert c.get("/api/sources/act:1").status_code == 401
    assert c.post("/api/chat", json={"question": "q"}, headers={"X-SSU-MATE-TOKEN": "s3cret"}).status_code == 200
    assert c.get("/api/health").status_code == 200                           # health 는 토큰 없이


def test_without_a_token_setting_everything_passes_and_start_logs_a_warning(conn, caplog):  # noqa: F811
    with caplog.at_level(logging.WARNING, logger="api"):
        with TestClient(create_app(Settings([ORIGIN], None), FakePool(conn), lambda: FakeLLM())) as c:   # with: 시작 이벤트 실행
            assert c.get("/api/health").status_code == 200
    assert "API_TOKEN" in caplog.text


def test_cors_headers(conn):  # noqa: F811
    c = make(conn, FakeLLM(), token="t")
    pre = c.options("/api/chat", headers={"Origin": ORIGIN, "Access-Control-Request-Method": "POST",
                                          "Access-Control-Request-Headers": "content-type,x-ssu-mate-token"})
    assert pre.status_code == 200 and pre.headers["access-control-allow-origin"] == ORIGIN       # 토큰 없이도 사전 요청은 통과
    assert "x-ssu-mate-token" in pre.headers["access-control-allow-headers"].lower()
    ok = c.get("/api/health", headers={"Origin": ORIGIN})
    assert ok.headers["access-control-allow-origin"] == ORIGIN
    other = c.get("/api/health", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in other.headers
    unauth = c.post("/api/chat", json={"question": "q"}, headers={"Origin": ORIGIN})
    assert unauth.status_code == 401 and unauth.headers["access-control-allow-origin"] == ORIGIN   # 오류 응답도 브라우저가 읽을 수 있게


def test_default_origins_and_env(monkeypatch):
    monkeypatch.delenv("ALLOWED_ORIGINS", raising=False)
    monkeypatch.delenv("API_TOKEN", raising=False)
    import ingest.config as cfg
    monkeypatch.setattr(cfg, "load_env", lambda: None)
    s = Settings.from_env()
    assert s.allowed_origins == ["http://localhost:3000", "https://ssu-mate.vercel.app"] and s.api_token is None
    monkeypatch.setenv("ALLOWED_ORIGINS", "http://a.example, http://b.example  # 메모")
    monkeypatch.setenv("API_TOKEN", "tok")
    s = Settings.from_env()
    assert s.allowed_origins == ["http://a.example", "http://b.example"] and s.api_token == "tok"


# ── health ──
def test_health_reports_db_and_model_without_secrets(conn, monkeypatch):  # noqa: F811
    monkeypatch.setenv("CHAT_MODEL", "some-model")
    monkeypatch.setenv("GEMINI_API_KEY", "SUPER-SECRET-KEY")
    import api.main as m
    monkeypatch.setattr(m.config, "load_env", lambda: None)
    app = create_app(Settings([ORIGIN], None), FakePool(conn))                 # client_factory 없음 = 실제 설정 기준
    b = TestClient(app).get("/api/health").json()
    assert b == {"status": "ok", "db": True, "chat_model_configured": True}
    monkeypatch.delenv("CHAT_MODEL")
    r = TestClient(app).get("/api/health")
    assert r.json()["chat_model_configured"] is False and r.json()["status"] == "degraded"
    assert "SUPER-SECRET-KEY" not in r.text
    down = TestClient(create_app(Settings([ORIGIN], None), BrokenPool())).get("/api/health").json()
    assert down["db"] is False and down["status"] == "degraded"


# ── 출처 상세 ──
def test_source_detail_for_activity_meeting_note_and_derived(conn):  # noqa: F811
    c = make(conn, FakeLLM())
    act = c.get("/api/sources/" + first_ids(conn, "딥러닝")[0]).json()
    assert act["org"] and act["file"].endswith(".pdf") and "/" not in act["file"] and act["text"]
    meet_id = next(i for i in first_ids(conn, "서버", 20) if i.startswith("meet:"))
    meet = c.get("/api/sources/" + meet_id).json()
    assert meet["page_or_date"].startswith("2026-") and meet["text"] and meet["file"].endswith(".pdf")
    from agent import tools
    note_id = next(i.id for i in tools.run_tool(conn, "search_evidence", {"keywords": ["민원"]}).items if i.id.startswith("note:"))
    note = c.get("/api/sources/" + note_id).json()
    assert note["file"] is None and "담당자 메모" in note["label"] and note["text"]
    ai = c.get("/api/sources/trend:ai:change@2026-11").json()
    assert "+4곳" in ai["text"] and ai["refs"] and all("/" not in r["file"] for r in ai["refs"])
    assert c.get("/api/sources/sig:창업동아리 그로우업@all").status_code == 200


def test_source_detail_not_found_and_unmasked_documents_are_hidden(conn):  # noqa: F811
    c = make(conn, FakeLLM())
    for sid in ("act:99999999", "meet:1:없는안건", "note:99999999", "zzz:1", "trend:nope:change@2026-11", "act:abc", "trend:ai:change", "pain:people",
                "pain:people@_", "pain:people@2026-13_", "pain:people@2026-03", "sig:창업동아리 그로우업", "sig:없는곳@all",
                "trend:ai:change@2026-13", "trend:ai:change@x"):
        r = c.get("/api/sources/" + sid)
        assert r.status_code == 404 and r.json()["error"] == "not_found", sid
    aid = first_ids(conn, "딥러닝")[0]
    conn.execute("UPDATE documents SET pii_masked = false")
    try:
        assert c.get("/api/sources/" + aid).status_code == 404                  # 마스킹 전 문서는 내보내지 않는다
    finally:
        conn.execute("UPDATE documents SET pii_masked = true")


def test_calculated_source_ids_carry_their_arguments_and_survive_a_restart(conn):  # noqa: F811
    from agent import tools
    default = {i.id for i in tools.run_tool(conn, "pain_point_stats", {}).items}
    period = {i.id: i for i in tools.run_tool(conn, "pain_point_stats", {"start": "2026-03", "end": "2026-11"}).items}
    assert "pain:people@all" in default and "pain:people@2026-03_2026-11" in period          # 기본값도 id 에 명시
    assert {i.id for i in tools.run_tool(conn, "pain_point_stats", {"start": "2026-03"}).items} >= {"pain:people@2026-03_"}
    assert any(i.id.startswith("sig:") and i.id.endswith("@all") for i in tools.run_tool(conn, "startup_watchlist", {}).items)
    assert all(i.id.endswith("@2026-11") for i in tools.run_tool(conn, "trend_overview", {}).items if i.citable)
    llm = FakeLLM([plan("애로사항", "통계", ["애로사항xyz"], ["pain_point_stats"])],
                  [answer(("인력이 가장 많이 언급되었습니다.", ["pain:people@all"]))])
    first = make(conn, llm)
    cited = first.post("/api/chat", json={"question": "애로사항?"}).json()["sentences"][0]["sources"][0]["id"]
    assert cited == "pain:people@all"
    restarted = make(conn, FakeLLM())                                                       # 서버를 다시 띄운 것과 같다: 기억하는 상태가 없다
    for sid in (cited, "pain:people@2026-03_2026-11", "pain:people:q1@all", "trend:ai:change@2026-11",
                "sig:창업동아리 그로우업@all", "sig:창업동아리 그로우업:1@all"):
        a, b = first.get("/api/sources/" + sid), restarted.get("/api/sources/" + sid)
        assert a.status_code == 200 and a.json() == b.json(), sid
    assert restarted.get("/api/sources/pain:people@all").json()["text"].startswith("1위 인력")
    assert restarted.get("/api/sources/pain:people@2026-03_2026-11").json()["id"] == "pain:people@2026-03_2026-11"
    assert restarted.get("/api/sources/pain:people@2030-01_2030-02").status_code == 404      # 그 기간에 자료가 없으면 항목도 없다


def test_trend_source_uses_the_month_in_its_id_not_the_current_data_end(conn):  # noqa: F811
    c = make(conn, FakeLLM())
    old = c.get("/api/sources/trend:ai:change@2026-05")                                      # 데이터 마지막 달이 2026-05 였을 때의 비교
    assert old.status_code in (200, 404)
    if old.status_code == 200:
        assert "2025년 2학기" in old.json()["text"] or "2026년 1학기" in old.json()["text"]
    assert "2026년 2학기 3개월" in c.get("/api/sources/trend:ai:change@2026-11").json()["text"]


# ── 읽기 전용 풀 ──
def test_pool_connections_are_read_only(db_url):  # noqa: F811
    from api.main import make_pool
    pool = make_pool(Settings([ORIGIN], None))
    pool.open(wait=True, timeout=10)
    try:
        with pool.connection() as c:
            assert c.execute("SELECT 1").fetchone() == (1,)
            with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
                c.execute("INSERT INTO staff_notes (noted_on, source_type, content, pii_masked) VALUES ('2030-01-01', 'x', 'y', true)")
    finally:
        pool.close()
