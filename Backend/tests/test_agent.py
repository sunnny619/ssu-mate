"""챗봇 에이전트 코어 테스트: 가짜 LLM 클라이언트 (네트워크, API 키 없음). 실제 API 테스트는 맨 아래 slow + llm 마커.

임시 DB 에 labels.json 정답을 LLM 결과로 넣어 둔 상태 (tests/test_tools.py 의 seed) 를 쓴다.
"""
import json
import os

import pytest

from agent import check, llm as chat_llm, tools as agent_tools
from agent.answer import Sentence, parse
from agent.cache import Cache
from agent.llm import ChatResult, ToolCallReq
from agent.loop import ABSTAIN_HEAD, EXTERNAL_NOTICE, Agent
from ingest import config
from test_tools import conn, db_url, load  # noqa: F401  (fixture 재사용)

LIVE_URL = None
try:                                                    # 실제 API 테스트가 쓸 개발 DB 주소 (임시 DB fixture 가 바꾸기 전에 읽어 둔다)
    config.load_env()
    LIVE_URL = config.database_url()
except Exception:                                       # noqa: BLE001
    pass


def res(text="", calls=()):
    return ChatResult(text=text, calls=list(calls), input_tokens=100, output_tokens=20, model="fake-chat")


def rw(rewritten, qtype, keywords=(), start=None, end=None):
    return res(json.dumps({"rewritten": rewritten, "type": qtype, "keywords": list(keywords),
                           "start_month": start, "end_month": end}, ensure_ascii=False))


def ans_json(*sents, abstained=False):
    return res(json.dumps({"sentences": [{"text": t, "tag": g, "source_ids": ids} for t, g, ids in sents],
                           "abstained": abstained}, ensure_ascii=False))


class Fake:
    """purpose 별로 미리 정한 응답을 차례로 돌려준다 (없으면 도구는 '충분함', 그 밖은 실패)."""
    model = "fake-chat"

    def __init__(self, rewrite=(), tools=(), answer=()):
        self.q = {"rewrite": list(rewrite), "tools": list(tools), "answer": list(answer)}
        self.calls = []

    def generate(self, purpose, system, messages, tools=None, schema=None):
        self.calls.append({"purpose": purpose, "messages": messages, "tools": tools, "schema": schema})
        if self.q[purpose]:
            return self.q[purpose].pop(0)
        if purpose == "tools":
            return res("충분함")
        raise AssertionError(f"예상하지 못한 LLM 호출: {purpose}")

    def count(self, purpose):
        return sum(1 for c in self.calls if c["purpose"] == purpose)


def agent(conn, fake, tmp_path=None, **kw):  # noqa: F811
    cache = Cache(tmp_path, enabled=True) if tmp_path else None
    return Agent(conn, fake, cache=cache, **kw)


def ids_for(conn, kw, n=2):  # noqa: F811
    r = agent_tools.run_tool(conn, "search_evidence", {"keywords": [kw], "limit": 20})
    items = [i for i in r.items if not i.id.startswith("note:")]            # 메모는 doc 이 없어 따로 시험한다
    assert len(items) >= n, r
    return [i.id for i in items[:n]], items[:n]


# ── 도구 ──
def test_search_evidence_finds_activities_meetings_and_notes(conn):  # noqa: F811
    r = agent_tools.run_tool(conn, "search_evidence", {"keywords": ["서버"], "limit": 20})
    kinds = {i.id.split(":")[0] for i in r.items}
    assert {"act", "meet"} <= kinds and r.error is None
    assert all("서버" in i.text for i in r.items)                            # 원문 문장
    assert all(i.refs and i.org for i in r.items if not i.id.startswith("note:"))
    notes = agent_tools.run_tool(conn, "search_evidence", {"keywords": ["민원"]})
    assert any(i.id.startswith("note:") for i in notes.items)


def test_search_evidence_filters_and_limits(conn):  # noqa: F811
    allr = agent_tools.run_tool(conn, "search_evidence", {"keywords": ["스터디"], "limit": 20}).items
    assert len(allr) > 8
    assert len(agent_tools.run_tool(conn, "search_evidence", {"keywords": ["스터디"]}).items) == 8        # 기본 8
    march = agent_tools.run_tool(conn, "search_evidence", {"keywords": ["스터디"], "start_month": "2026-03",
                                                           "end_month": "2026-03", "limit": 20}).items
    assert march and all(i.when.startswith("2026-03") for i in march)
    assert agent_tools.run_tool(conn, "search_evidence", {"keywords": ["존재하지않는단어xyz"]}).items == []
    assert agent_tools.run_tool(conn, "search_evidence", {"keywords": ["100%_"]}).items == []              # % _ 는 글자 그대로


def test_search_evidence_skips_unmasked_documents(conn):  # noqa: F811
    before = len(agent_tools.run_tool(conn, "search_evidence", {"keywords": ["스터디"], "limit": 20}).items)
    conn.execute("UPDATE documents SET pii_masked = false WHERE doc_type = 'activity_report'")
    try:
        after = agent_tools.run_tool(conn, "search_evidence", {"keywords": ["스터디"], "limit": 20}).items
        assert len(after) < before and not any(i.id.startswith("act:") for i in after)
    finally:
        conn.execute("UPDATE documents SET pii_masked = true")


def test_tool_errors_do_not_raise(conn):  # noqa: F811
    assert agent_tools.run_tool(conn, "없는도구", {}).error
    assert "keywords" in agent_tools.run_tool(conn, "search_evidence", {"keywords": []}).error
    assert agent_tools.run_tool(conn, "trend_overview", {"periods": [{"label": "a", "start": "2026-13", "end": "x"}]}).error
    assert agent_tools.run_tool(conn, "search_evidence", {"nope": 1}).error


def test_wrappers_give_ids_and_code_computed_numbers(conn):  # noqa: F811
    t = agent_tools.run_tool(conn, "trend_overview", {"periods": [{"label": "1학기", "start": "2026-03", "end": "2026-06"},
                                                                  {"label": "2학기", "start": "2026-09", "end": "2026-11"}]})
    by = {i.id: i for i in t.items}
    assert "trend:ai:change" in by and "1곳" in by["trend:ai:change"].text and "5곳" in by["trend:ai:change"].text
    assert "+4곳" in by["trend:ai:change"].text and by["trend:ai:2학기"].refs                       # 증감은 코드가 계산
    p = agent_tools.run_tool(conn, "pain_point_stats", {})
    pb = {i.id: i for i in p.items}
    assert pb["pain:people"].text.startswith("1위 인력 21건") and "pain:people:q1" in pb and pb["pain:people:q1"].refs
    w = agent_tools.run_tool(conn, "startup_watchlist", {})
    assert any(i.id.startswith("sig:") and "5종" in i.text for i in w.items)


# ── check.py ──
def test_numbers_are_normalized():
    assert check.numbers("2026-09 에 1,430건, 09월 3.5") == {"2026", "9", "1430", "3.5"}


def test_check_rules(conn):  # noqa: F811
    ids, items = ids_for(conn, "스터디")
    by = {i.id: i for i in items}
    n = next(iter(check.numbers(items[0].text)), None)
    ok = Sentence("근거가 있는 문장.", "동아리", [ids[0]])
    assert check.check_sentences([ok], by) == []
    assert check.check_sentences([Sentence("출처 없음", "동아리", [])], by)[0][0] == 0
    assert "없는 source_ids" in check.check_sentences([Sentence("가짜 id", "내부", ["act:99999"])], by)[0][1]
    assert check.check_sentences([Sentence("일반 문장.", "일반", [])], by) == []
    assert check.check_sentences([Sentence("메모 문장", "메모", [ids[0]])], by)                   # 메모는 note: 만
    assert check.check_sentences([Sentence("숫자 987654건.", "동아리", [ids[0]])], by)             # 근거에 없는 숫자
    assert check.check_sentences([Sentence("숫자 987654건.", "일반", [])], by)                     # 일반도 숫자 금지
    assert check.check_sentences([Sentence("TOP 3 입니다.", "일반", [])], by, "TOP 3 알려줘") == []    # 질문의 숫자는 허용
    if n:
        assert check.check_sentences([Sentence(f"{n} 이 있다.", "동아리", [ids[0]])], by) == []


def test_parse_answer_format():
    a = parse({"sentences": [{"text": "가", "tag": "일반", "source_ids": []}], "abstained": False})
    assert a.sentences[0].tag == "일반"
    for bad in ({}, {"sentences": [{"text": "가", "tag": "기타", "source_ids": []}]},
                {"sentences": [{"text": "", "tag": "일반", "source_ids": []}]},
                {"sentences": [{"text": "가", "tag": "일반", "source_ids": "x"}]}):
        with pytest.raises(ValueError):
            parse(bad)


# ── 루프 ──
def test_search_is_forced_first_even_if_the_model_calls_nothing(conn):  # noqa: F811
    ids, _ = ids_for(conn, "딥러닝")
    f = Fake(rewrite=[rw("딥러닝 스터디는 어떻게 진행되나?", "내부", ["딥러닝"])],
             answer=[ans_json(("딥러닝 스터디 활동이 기록되어 있다.", "동아리", [ids[0]]))])
    t = agent(conn, f).ask("딥러닝 스터디?")
    assert [c["name"] for c in t.tool_log] == ["search_evidence"]                     # 모델이 안 불렀어도 코드가 호출
    assert t.tool_log[0]["args"]["keywords"] == ["딥러닝"] and t.tool_log[0]["items"] > 0
    assert f.count("tools") == 1 and f.count("answer") == 1 and not t.answer.abstained
    assert t.sources and t.sources[0]["refs"][0]["doc"].startswith("club_union/")


def test_general_questions_do_not_search(conn):  # noqa: F811
    f = Fake(rewrite=[rw("안녕하세요", "일반")], answer=[ans_json(("안녕하세요. 무엇을 도와드릴까요?", "일반", []))])
    t = agent(conn, f).ask("안녕")
    assert t.tool_log == [] and f.count("tools") == 0 and t.answer.sentences[0].tag == "일반"


def test_tool_calls_are_limited_to_three_per_question(conn):  # noqa: F811
    ids, _ = ids_for(conn, "딥러닝")
    greedy = res("", [ToolCallReq("pain_point_stats", {}), ToolCallReq("startup_watchlist", {}),
                      ToolCallReq("trend_overview", {"periods": [{"label": "a", "start": "2026-03", "end": "2026-04"}]})])
    f = Fake(rewrite=[rw("애로사항과 창업 신호를 알려줘", "통계", ["딥러닝"])], tools=[greedy, greedy, greedy],
             answer=[ans_json(("딥러닝 활동이 있다.", "동아리", [ids[0]]))])
    t = agent(conn, f).ask("q")
    ran = [c for c in t.tool_log if not c["error"]]
    assert [c["name"] for c in ran] == ["search_evidence", "pain_point_stats", "startup_watchlist"]   # 강제 검색 1 + 모델이 부른 2
    assert len(t.tool_log) == 4 and "한도" in t.tool_log[3]["error"] and t.tool_log[3]["name"] == "trend_overview"   # 3번째는 거부, 기록은 남음
    assert f.count("tools") == 1                                                      # 한도가 차면 더 묻지 않음
    sent_back = f.calls[1]["messages"][-1].results                                    # 한도 초과 호출이 있었다면 오류로 되돌려 줌
    assert sent_back and all("items" in r or "error" in r for _, r in sent_back)
    over = Fake(rewrite=[rw("q", "내부", ["딥러닝"])], tools=[res("", [ToolCallReq("pain_point_stats", {})] * 4)],
                answer=[ans_json(("딥러닝 활동이 있다.", "동아리", [ids[0]]))])
    t2 = agent(conn, over).ask("q")
    assert sum(1 for c in t2.tool_log if not c["error"]) == 3                          # 실제 실행은 정확히 3회 (강제 1 + 2)
    assert any("한도" in (c["error"] or "") for c in t2.tool_log)                      # 넘친 호출은 실행하지 않고 오류로 기록


def test_abstains_without_calling_the_answer_model_when_there_is_no_evidence(conn):  # noqa: F811
    f = Fake(rewrite=[rw("블록체인 동아리가 있나?", "내부", ["블록체인xyz"])])
    t = agent(conn, f).ask("블록체인?")
    assert t.answer.abstained and f.count("answer") == 0
    assert t.answer.sentences[0].text == ABSTAIN_HEAD and "블록체인xyz" in t.answer.sentences[1].text
    assert all(s.tag == "일반" and not s.source_ids for s in t.answer.sentences)


def test_abstain_looks_at_search_and_sql_tool_results_together(conn):  # noqa: F811
    # 키워드 검색은 0건이지만 SQL 도구(pain_point_stats)에는 데이터가 있는 통계 질문: abstain 하지 않고 답한다
    ask_tools = res("", [ToolCallReq("pain_point_stats", {})])
    f = Fake(rewrite=[rw("반복되는 애로사항 TOP 3", "통계", ["반복되는xyz"])], tools=[ask_tools],
             answer=[ans_json(("가장 많이 언급된 것은 인력 21건이다.", "내부", ["pain:people"]))])
    t = agent(conn, f).ask("반복되는 애로사항 TOP 3")
    assert t.tool_log[0]["name"] == "search_evidence" and t.tool_log[0]["items"] == 0          # 강제 검색은 비었다
    assert not t.answer.abstained and f.count("answer") == 1                                   # 그래도 SQL 도구 결과로 답함
    assert t.answer.sentences[0].source_ids == ["pain:people"] and not t.dropped
    # 강제 검색도, 모델이 부른 SQL 도구도 모두 비면 abstain (LLM 답변 호출 없음)
    empty_pain = res("", [ToolCallReq("pain_point_stats", {"start": "2030-01", "end": "2030-02"})])
    f2 = Fake(rewrite=[rw("2030년 애로사항", "통계", ["반복되는xyz"])], tools=[empty_pain])
    t2 = agent(conn, f2).ask("q")
    assert t2.answer.abstained and f2.count("answer") == 0
    empty_trend = res("", [ToolCallReq("trend_overview", {"periods": [{"label": "x", "start": "2030-01", "end": "2030-02"}]})])
    f3 = Fake(rewrite=[rw("2030년 분야", "통계", ["반복되는xyz"])], tools=[empty_trend])
    t3 = agent(conn, f3).ask("q")
    assert t3.answer.abstained and f3.count("answer") == 0
    # 강제 검색에 결과가 있으면 SQL 도구가 비어도 답한다
    ids, _ = ids_for(conn, "딥러닝")
    f4 = Fake(rewrite=[rw("q", "통계", ["딥러닝"])], tools=[empty_pain],
              answer=[ans_json(("딥러닝 기록이 있다.", "동아리", [ids[0]]))])
    assert not agent(conn, f4).ask("q").answer.abstained


def test_external_question_says_it_is_not_supported(conn):  # noqa: F811
    f = Fake(rewrite=[rw("학교 근처 맛집 알려줘", "외부", ["맛집"])])
    t = agent(conn, f).ask("맛집?")
    assert t.answer.sentences[0].text == EXTERNAL_NOTICE and t.answer.abstained and f.count("answer") == 0
    ids, _ = ids_for(conn, "딥러닝")                                                    # 내부 근거가 있으면 그것만 쓴다
    f2 = Fake(rewrite=[rw("딥러닝 관련 학교 밖 정보", "외부", ["딥러닝"])],
              answer=[ans_json(("내부 기록에는 딥러닝 스터디가 있다.", "동아리", [ids[0]]))])
    t2 = agent(conn, f2).ask("q")
    assert t2.answer.sentences[0].text == EXTERNAL_NOTICE and t2.answer.sentences[1].source_ids == [ids[0]]


def test_sentences_without_valid_sources_are_removed(conn):  # noqa: F811
    ids, _ = ids_for(conn, "딥러닝")
    bad = ans_json(("근거가 있는 문장.", "동아리", [ids[0]]), ("출처가 없는 문장.", "동아리", []),
                   ("없는 id 를 댄 문장.", "내부", ["act:99999"]))
    f = Fake(rewrite=[rw("q", "내부", ["딥러닝"])], answer=[bad, bad])
    t = agent(conn, f).ask("q")
    assert f.count("answer") == 2                                                     # 1번 다시 생성
    assert [s.text for s in t.answer.sentences] == ["근거가 있는 문장."]
    assert len(t.dropped) == 2 and "source_ids" in t.dropped[0]["reason"]
    retry_prompt = f.calls[-1]["messages"][0].text
    assert "2번 문장" in retry_prompt and "3번 문장" in retry_prompt                    # 이유를 붙여 다시 요청


def test_number_mismatch_is_regenerated_once_then_dropped(conn):  # noqa: F811
    ids, items = ids_for(conn, "딥러닝")
    wrong = ans_json(("딥러닝 스터디가 987654건 있다.", "동아리", [ids[0]]))
    right = ans_json(("딥러닝 스터디 기록이 있다.", "동아리", [ids[0]]))
    f = Fake(rewrite=[rw("q", "내부", ["딥러닝"])], answer=[wrong, right])
    t = agent(conn, f).ask("q")
    assert f.count("answer") == 2 and t.dropped == []
    assert "숫자" in f.calls[-1]["messages"][0].text and "987654" in f.calls[-1]["messages"][0].text
    assert t.answer.sentences[0].text == "딥러닝 스터디 기록이 있다."
    f2 = Fake(rewrite=[rw("q", "내부", ["딥러닝"])],
              answer=[ans_json(("틀린 숫자 987654건.", "동아리", [ids[0]]), ("맞는 문장.", "동아리", [ids[1]])),
                      ans_json(("여전히 틀린 숫자 987654건.", "동아리", [ids[0]]), ("맞는 문장.", "동아리", [ids[1]]))])
    t2 = agent(conn, f2).ask("q")
    assert [s.text for s in t2.answer.sentences] == ["맞는 문장."] and "987654" in t2.dropped[0]["text"]


def test_all_sentences_dropped_means_abstain(conn):  # noqa: F811
    ids, _ = ids_for(conn, "딥러닝")
    bad = ans_json(("출처 없음.", "동아리", []))
    f = Fake(rewrite=[rw("q", "내부", ["딥러닝"])], answer=[bad, bad])
    t = agent(conn, f).ask("q")
    assert t.answer.abstained and t.answer.sentences[0].text == ABSTAIN_HEAD


def test_malformed_json_is_retried(conn):  # noqa: F811
    ids, _ = ids_for(conn, "딥러닝")
    f = Fake(rewrite=[rw("q", "내부", ["딥러닝"])],
             answer=[res("이건 JSON 이 아님"), ans_json(("딥러닝 기록이 있다.", "동아리", [ids[0]]))])
    t = agent(conn, f).ask("q")
    assert f.count("answer") == 2 and t.answer.sentences[0].text == "딥러닝 기록이 있다."


def test_rewrite_uses_history_and_falls_back_to_question_words(conn):  # noqa: F811
    f = Fake(rewrite=[rw("그 동아리의 서버 문제는?", "내부", [])], answer=[ans_json(("서버 이야기.", "일반", []))])
    t = agent(conn, f).ask("그건?", history=[{"role": "user", "text": "락픽 알려줘"}])
    sent = json.loads(f.calls[0]["messages"][0].text)
    assert sent["history"][0]["text"] == "락픽 알려줘" and sent["question"] == "그건?"
    assert t.rewritten == "그 동아리의 서버 문제는?"
    assert t.tool_log[0]["args"]["keywords"][0] == "동아리의"                           # 키워드가 비면 질문의 단어를 쓴다


def test_cache_returns_the_same_turn_without_llm_calls(conn, tmp_path):  # noqa: F811
    ids, _ = ids_for(conn, "딥러닝")
    f = Fake(rewrite=[rw("q", "내부", ["딥러닝"])], answer=[ans_json(("딥러닝 기록이 있다.", "동아리", [ids[0]]))])
    a = agent(conn, f, tmp_path)
    t1 = a.ask("딥러닝?")
    n = len(f.calls)
    t2 = a.ask("딥러닝?")
    assert len(f.calls) == n and t2.cached and t2.usage == []                          # 다시 부르지 않음 (다시 쓰기까지 캐시)
    assert t2.answer.to_dict() == t1.answer.to_dict()
    conn.execute("UPDATE pain_points SET quote = quote || ' ' WHERE id = (SELECT min(id) FROM pain_points)")   # 데이터가 바뀌면
    try:                                                                                # 지문이 달라져 캐시 무효
        f.q["answer"].append(ans_json(("딥러닝 기록이 있다.", "동아리", [ids[0]])))
        conn.execute("INSERT INTO staff_notes (noted_on, source_type, content, pii_masked) VALUES ('2030-01-01', 'x', 'y', true)")
        t3 = a.ask("딥러닝?")
        assert not t3.cached
    finally:
        conn.execute("DELETE FROM staff_notes WHERE content = 'y'")
        conn.execute("UPDATE pain_points SET quote = rtrim(quote) WHERE quote LIKE '% '")


def test_usage_is_recorded_per_call(conn):  # noqa: F811
    ids, _ = ids_for(conn, "딥러닝")
    lines = []
    f = Fake(rewrite=[rw("q", "내부", ["딥러닝"])], answer=[ans_json(("딥러닝 기록이 있다.", "동아리", [ids[0]]))])
    t = agent(conn, f, printer=lines.append).ask("q")
    assert [u["purpose"] for u in t.usage] == ["rewrite", "tools", "answer"]
    assert t.to_dict()["tokens"] == {"calls": 3, "input": 300, "output": 60}
    assert sum(1 for x in lines if x.startswith("[LLM]")) == 3 and any("토큰" in x for x in lines)


# ── 클라이언트 설정 ──
def test_chat_model_is_required_and_never_falls_back_to_gemini_model(monkeypatch):
    monkeypatch.delenv("CHAT_MODEL", raising=False)
    monkeypatch.setenv("GEMINI_MODEL", "structuring-model")
    monkeypatch.setenv("GEMINI_API_KEY", "dummy")
    monkeypatch.setattr(config, "load_env", lambda: None)             # .env 를 다시 읽어 CHAT_MODEL 이 생기지 않게
    with pytest.raises(SystemExit) as e:
        chat_llm.ChatClient()
    assert "CHAT_MODEL" in str(e.value) and "대체하지 않습니다" in str(e.value)


def test_rate_limiter_is_separate_per_model(monkeypatch):
    monkeypatch.setattr(config, "load_env", lambda: None)
    monkeypatch.setenv("GEMINI_API_KEY", "dummy")
    monkeypatch.setenv("CHAT_MODEL", "chat-model-a")
    monkeypatch.setenv("LLM_RPM", "6")
    a = chat_llm.ChatClient()
    b = chat_llm.ChatClient()
    assert a.model == "chat-model-a" and a.limiter is b.limiter and a.limiter.interval == pytest.approx(10.0)
    assert chat_llm.limiter_for("structuring-model", 6) is not a.limiter                 # 모델마다 따로 센다


# ── 실제 API (slow + llm): 질문 5개 1회. RUN_LLM_TESTS=1 이고 CHAT_MODEL 이 있어야 돈다 ──
QUESTIONS = ["요즘 관심이 늘어난 분야는?", "반복되는 애로사항 TOP 3", "창업 가능성 있는 동아리는?",
             "AI 창업 프로그램 기획 근거가 있어?", "학교 근처 맛집 알려줘"]


@pytest.mark.slow
@pytest.mark.llm
def test_real_api_five_questions_once():
    import psycopg
    from agent.__main__ import render

    assert LIVE_URL, "개발 DB 주소(.env DATABASE_URL)가 없음"
    client = chat_llm.ChatClient()
    out, calls, tin, tout = [], 0, 0, 0
    with psycopg.connect(LIVE_URL, autocommit=True) as c:
        a = Agent(c, client, cache=Cache(enabled=False), printer=print)
        for q in QUESTIONS:
            t = a.ask(q)
            out.append(t)
            calls += len(t.usage)
            tin += sum(u["input"] for u in t.usage)
            tout += sum(u["output"] for u in t.usage)
            print("\n" + "=" * 70 + "\n" + render(t))
    print(f"\n[합계] 질문 {len(QUESTIONS)}개, LLM 호출 {calls}회, 입력 {tin:,} / 출력 {tout:,} 토큰, 모델 {client.model}")
    for t in out:
        ok = {s.id for s in t.sources}
        for s in t.answer.sentences:
            assert s.tag == "일반" or (s.source_ids and set(s.source_ids) <= ok)
    assert out[-1].answer.sentences[0].text == EXTERNAL_NOTICE                       # 맛집 질문
    assert os.environ.get("CHAT_MODEL")
