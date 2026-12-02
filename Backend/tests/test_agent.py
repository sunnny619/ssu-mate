"""챗봇 에이전트 코어 테스트: 가짜 LLM 클라이언트 (네트워크, API 키 없음). 실제 API 테스트는 맨 아래 slow + llm 마커.

구조: 질문마다 LLM 호출 "계획 1회 + 답변 1회" (재요청, 재생성은 합쳐서 추가 1회까지). 호출 횟수는 테스트로 고정한다.
임시 DB 에 labels.json 정답을 LLM 결과로 넣어 둔 상태 (tests/test_tools.py 의 seed) 를 쓴다.
"""
import json
import os
from datetime import date
from types import SimpleNamespace

import pytest
from google.genai import errors as genai_errors

from agent import check, llm as chat_llm, runs, sanitize as sanitize_mod, tools as agent_tools
from agent.answer import Sentence, parse
from agent.cache import Cache
from agent.llm import ChatResult, QuotaExceeded
from agent.loop import ABSTAIN_HEAD, EXTERNAL_NOTICE, Agent
from ingest import config
from test_tools import conn, db_url, load  # noqa: F401  (fixture 재사용)

LIVE_URL = None
try:                                                    # 실제 API 테스트가 쓸 개발 DB 주소 (임시 DB fixture 가 바꾸기 전에 읽어 둔다)
    config.load_env()
    LIVE_URL = config.database_url()
except Exception:                                       # noqa: BLE001
    pass


@pytest.fixture(autouse=True)
def strict_sanitize(monkeypatch):
    """변환표에 없는 문자가 남으면 테스트가 실패하게 한다 (운영에서는 경고 로그만)."""
    monkeypatch.setattr(sanitize_mod, "STRICT", True)


def res(text=""):
    return ChatResult(text=text, input_tokens=100, output_tokens=20, model="fake-chat", thinking="LOW")


def plan(rewritten, qtype, keywords=(), tools=(), start=None, end=None):
    return res(json.dumps({"rewritten": rewritten, "type": qtype, "keywords": list(keywords), "start_month": start,
                           "end_month": end, "tools": [{"name": n, "start": s, "end": e} for n, s, e in tools]},
                          ensure_ascii=False))


def tool(name, start=None, end=None):
    return (name, start, end)


def ans_json(*sents, abstained=False):
    out = []
    for t, g, ids, *rest in sents:                                  # (문장, 태그(무시됨), 출처 id, [제안 여부])
        d = {"text": t, "tag": g, "source_ids": ids}
        if rest:
            d["proposal"] = rest[0]
        out.append(d)
    return res(json.dumps({"sentences": out, "abstained": abstained}, ensure_ascii=False))


class Fake:
    """purpose(plan, answer) 별로 미리 정한 응답을 차례로 돌려준다 (없으면 실패)."""
    model = "fake-chat"

    def __init__(self, plan=(), answer=()):
        self.q = {"plan": list(plan), "answer": list(answer)}
        self.calls = []

    def generate(self, purpose, system, messages, schema=None):
        self.calls.append({"purpose": purpose, "messages": messages, "schema": schema, "system": system})
        if self.q[purpose]:
            return self.q[purpose].pop(0)
        raise AssertionError(f"예상하지 못한 LLM 호출: {purpose}")

    def count(self, purpose=None):
        return sum(1 for c in self.calls if purpose in (None, c["purpose"]))


def agent(conn, fake, tmp_path=None, **kw):  # noqa: F811
    return Agent(conn, fake, cache=Cache(tmp_path, enabled=True) if tmp_path else None, **kw)


def chat_llm_schema_props():
    from agent.answer import SCHEMA
    return SCHEMA["properties"]["sentences"]["items"]["properties"]


def ids_for(conn, kw, n=2):  # noqa: F811
    r = agent_tools.run_tool(conn, "search_evidence", {"keywords": [kw], "limit": 20})
    items = [i for i in r.items if not i.id.startswith("note:")]            # 메모는 doc 이 없어 따로 시험한다
    assert len(items) >= n, r
    return [i.id for i in items[:n]], items[:n]


# ── 도구: search_evidence ──
def test_search_evidence_finds_activities_meetings_and_notes(conn):  # noqa: F811
    r = agent_tools.run_tool(conn, "search_evidence", {"keywords": ["서버"], "limit": 20})
    assert {"act", "meet"} <= {i.id.split(":")[0] for i in r.items} and r.error is None
    assert all("서버" in i.text for i in r.items)                            # 원문 문장
    assert all(i.refs and i.org for i in r.items if not i.id.startswith("note:"))
    assert any(i.id.startswith("note:") for i in agent_tools.run_tool(conn, "search_evidence", {"keywords": ["민원"]}).items)


def test_search_evidence_filters_and_limits(conn):  # noqa: F811
    assert len(agent_tools.run_tool(conn, "search_evidence", {"keywords": ["스터디"], "limit": 20}).items) > 8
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


# ── 도구: 인자 검증 ──
def test_validation_messages_are_friendly_and_do_not_execute(conn):  # noqa: F811
    r = agent_tools.run_tool(conn, "pain_point_stats", {"start": "지난달"})
    assert r.invalid and "YYYY-MM" in r.error and "지난달" in r.error and r.items == []
    assert agent_tools.run_tool(conn, "pain_point_stats", {"nope": 1}).invalid
    assert "keywords" in agent_tools.run_tool(conn, "search_evidence", {}).error
    assert agent_tools.run_tool(conn, "search_evidence", {"keywords": []}).invalid
    assert agent_tools.run_tool(conn, "search_evidence", {"keywords": ["가"], "limit": 99}).repaired      # 범위를 벗어나면 코드가 고침
    bad = agent_tools.run_tool(conn, "pain_point_stats", {"start": "2026-09", "end": "2026-03x"})
    assert bad.invalid and "2026-03x" in bad.error
    unknown = agent_tools.run_tool(conn, "없는도구", {})
    assert unknown.invalid and "쓸 수 있는 도구" in unknown.error


def test_code_repairs_arguments_once(conn):  # noqa: F811
    r = agent_tools.run_tool(conn, "pain_point_stats", {"start": "2026-06-08", "end": "2026.11"})
    assert not r.invalid and r.repaired and r.args == {"start": "2026-06", "end": "2026-11"} and r.items
    swapped = agent_tools.run_tool(conn, "pain_point_stats", {"start": "2026-11", "end": "2026-06"})
    assert swapped.repaired and swapped.args == {"start": "2026-06", "end": "2026-11"}
    s = agent_tools.run_tool(conn, "search_evidence", {"keywords": "딥러닝", "limit": "3"})
    assert s.repaired and s.args["keywords"] == ["딥러닝"] and s.args["limit"] == 3 and len(s.items) == 3
    ok = agent_tools.run_tool(conn, "pain_point_stats", {"start": "2026-06"})
    assert not ok.repaired and not ok.invalid


def test_tool_schemas_declare_formats():
    for name in ("pain_point_stats", "search_evidence"):
        props = agent_tools.SCHEMAS[name]["properties"]
        ym = [p for k, p in props.items() if k in ("start", "end", "start_month", "end_month")]
        assert ym and all(p["pattern"] == agent_tools.YM_PATTERN and "YYYY-MM" in p["description"] for p in ym)
    assert agent_tools.SCHEMAS["trend_overview"]["properties"] == {}         # 기간은 모델이 고르지 못한다


# ── 도구: trend_overview (기간은 코드가 정한다) ──
def test_compare_periods_same_length_and_adjacent():
    assert agent_tools.compare_periods(date(2026, 11, 1)) == [("2026년 1학기 앞 3개월", "2026-03", "2026-05"),
                                                              ("2026년 2학기 3개월", "2026-09", "2026-11")]
    assert agent_tools.compare_periods(date(2026, 8, 1)) == [("2025년 2학기 앞 6개월", "2025-09", "2026-02"),
                                                             ("2026년 1학기 6개월", "2026-03", "2026-08")]
    assert agent_tools.compare_periods(date(2026, 1, 1)) == [("2025년 1학기 앞 5개월", "2025-03", "2025-07"),
                                                             ("2025년 2학기 5개월", "2025-09", "2026-01")]


def test_trend_wrapper_compares_recent_semester_with_the_previous_one(conn):  # noqa: F811
    t = agent_tools.run_tool(conn, "trend_overview", {})
    by = {i.id: i for i in t.items}
    assert "trend:ai:change@2026-11" in by and "+4곳" in by["trend:ai:change@2026-11"].text                          # 1곳 -> 5곳, 증감은 코드가 계산
    assert "2026년 1학기 앞 3개월 1곳" in by["trend:ai:change@2026-11"].text and "2026년 2학기 3개월 5곳" in by["trend:ai:change@2026-11"].text
    assert by["trend:ai:prev@2026-11"].refs and by["trend:ai:recent@2026-11"].refs
    docs = {r["doc"] for r in by["trend:ai:change@2026-11"].refs}                                           # 두 기간의 근거 문서가 모두 붙는다
    assert any(d.endswith(("03.pdf", "04.pdf", "05.pdf")) for d in docs)
    assert any(d.endswith(("09.pdf", "10.pdf", "11.pdf")) for d in docs)
    assert not by["trend:note"].citable and by["trend:ai:change@2026-11"].citable                           # 설명 항목은 인용 불가
    assert agent_tools.run_tool(conn, "trend_overview", {"periods": []}).invalid                    # 모델이 기간을 줄 수 없다


def test_trend_without_previous_data_says_so_and_makes_no_change(conn, monkeypatch):  # noqa: F811
    monkeypatch.setattr(agent_tools, "data_end_month", lambda c: date(2026, 4, 1))              # 최근 2026-03~04, 이전 2025-09~10 (자료 없음)
    t = agent_tools.run_tool(conn, "trend_overview", {})
    ids = {i.id for i in t.items}
    assert "trend:no-prev" in ids and not any(":change@" in i or ":prev@" in i for i in ids)
    assert any(":recent@2026-04" in i for i in ids)
    assert "데이터 없음" in next(i for i in t.items if i.id == "trend:no-prev").text


def test_trend_with_no_data_at_all_is_empty(conn, monkeypatch):  # noqa: F811
    monkeypatch.setattr(agent_tools, "data_end_month", lambda c: date(2025, 1, 1))
    assert agent_tools.run_tool(conn, "trend_overview", {}).items == []


def test_pain_and_watch_items_have_sources_except_the_total(conn):  # noqa: F811
    p = {i.id: i for i in agent_tools.run_tool(conn, "pain_point_stats", {}).items}
    assert p["pain:people@all"].text.startswith("1위 인력 21건") and p["pain:people@all"].refs and p["pain:people:q1@all"].refs
    assert not p["pain:total@all"].citable
    w = agent_tools.run_tool(conn, "startup_watchlist", {}).items
    assert any(i.id.startswith("sig:") and "5종" in i.text and i.citable for i in w)


# ── check.py ──
def test_numbers_are_normalized():
    assert check.numbers("2026-09 에 1,430건, 09월 3.5") == {"2026", "9", "1430", "3.5"}


def test_check_rules(conn):  # noqa: F811
    ids, items = ids_for(conn, "스터디")
    by = {i.id: i for i in items}
    ok = Sentence("근거가 있는 문장.", "동아리", [ids[0]])
    assert check.check_sentences([ok], by) == []
    assert check.check_sentences([Sentence("출처 없음", "동아리", [])], by)[0][0] == 0
    assert "없는 source_ids" in check.check_sentences([Sentence("가짜 id", "내부", ["act:99999"])], by)[0][1]
    assert check.check_sentences([Sentence("일반 문장.", "", [])], by, require_sources=False) == []   # 일반 질문, 안내는 출처 없이 가능
    assert check.check_sentences([Sentence("일반 문장.", "", [])], by)                                # 출처가 필요한 답이면 빠진 출처는 실패
    assert check.check_sentences([Sentence("숫자 987654건.", "동아리", [ids[0]])], by)             # 근거에 없는 숫자
    assert check.check_sentences([Sentence("숫자 987654건.", "", [])], by, require_sources=False)      # 출처 없는 문장도 숫자 금지
    assert check.check_sentences([Sentence("TOP 3 입니다.", "", [])], by, "TOP 3 알려줘", False) == []   # 질문의 숫자는 허용


def test_items_without_sources_cannot_be_cited(conn):  # noqa: F811
    p = {i.id: i for i in agent_tools.run_tool(conn, "pain_point_stats", {}).items}
    fails = check.check_sentences([Sentence("전체 애로사항이 있다.", "내부", ["pain:total@all"])], p)
    assert fails and "출처" in fails[0][1] and "pain:total@all" in fails[0][1]
    assert check.check_sentences([Sentence("인력이 가장 많다.", "내부", ["pain:people@all"])], p) == []


def test_parse_answer_format():
    one = parse({"sentences": [{"text": "가", "tag": "동아리", "source_ids": []}], "abstained": False}).sentences[0]
    assert one.tag == ""                                                             # LLM 이 보낸 tag 는 무시 (코드가 정한다)
    assert "tag" not in chat_llm_schema_props()
    for bad in ({}, {"sentences": [{"text": "가", "source_ids": "x", "tag": "기타"}]},
                {"sentences": [{"text": "", "tag": "일반", "source_ids": []}]},
                {"sentences": [{"text": "가", "tag": "일반", "source_ids": "x"}]}):
        with pytest.raises(ValueError):
            parse(bad)


# ── 루프: 호출 수 (계획 1 + 답변 1, 추가는 합쳐서 최대 1) ──
def test_a_normal_question_takes_exactly_two_llm_calls(conn):  # noqa: F811
    ids, _ = ids_for(conn, "딥러닝")
    f = Fake(plan=[plan("딥러닝 스터디는 어떻게 진행되나?", "내부", ["딥러닝"])],
             answer=[ans_json(("딥러닝 스터디 활동이 기록되어 있다.", "동아리", [ids[0]]))])
    t = agent(conn, f).ask("딥러닝 스터디?")
    assert [u["purpose"] for u in t.usage] == ["plan", "answer"] and f.count() == 2
    assert t.to_dict()["tokens"] == {"calls": 2, "input": 200, "output": 40}
    assert [c["name"] for c in t.tool_log] == ["search_evidence"]                     # 모델 계획에 없어도 코드가 먼저 실행
    assert t.tool_log[0]["args"]["keywords"] == ["딥러닝"] and t.tool_log[0]["items"] > 0
    assert not t.answer.abstained and t.sources and t.sources[0]["refs"][0]["doc"].startswith("club_union/")
    assert f.calls[0]["schema"]["required"][-1] == "tools"                             # 계획 호출은 JSON 계획 스키마


def test_general_questions_take_the_plan_call_and_answer_call_without_tools(conn):  # noqa: F811
    f = Fake(plan=[plan("안녕하세요", "일반", tools=[tool("pain_point_stats")])],
             answer=[ans_json(("안녕하세요. 무엇을 도와드릴까요?", "일반", []))])
    t = agent(conn, f).ask("안녕")
    assert t.tool_log == [] and f.count() == 2 and t.answer.sentences[0].tag == "일반"           # 일반 질문은 계획의 도구도 실행하지 않음


def test_regeneration_is_the_only_extra_call(conn):  # noqa: F811
    ids, _ = ids_for(conn, "딥러닝")
    f = Fake(plan=[plan("q", "내부", ["딥러닝"])],
             answer=[ans_json(("틀린 숫자 987654건.", "동아리", [ids[0]])), ans_json(("맞는 문장.", "동아리", [ids[0]]))])
    t = agent(conn, f).ask("q")
    assert f.count() == 3 and [u["purpose"] for u in t.usage] == ["plan", "answer", "answer"] and t.dropped == []
    assert "987654" in f.calls[-1]["messages"][0].text and "숫자" in f.calls[-1]["messages"][0].text    # 이유를 붙여 다시 요청


def test_total_llm_calls_never_exceed_three(conn):  # noqa: F811
    ids, _ = ids_for(conn, "딥러닝")
    bad = ans_json(("근거가 있는 문장.", "동아리", [ids[0]]), ("출처 없는 문장.", "동아리", []))
    # 계획 형식 오류 재요청이 추가 호출을 썼으면, 답변은 재생성 없이 실패 문장을 바로 뺀다
    f = Fake(plan=[res("JSON 아님"), plan("q", "내부", ["딥러닝"])], answer=[bad])
    t = agent(conn, f).ask("q")
    assert f.count() == 3 and f.count("answer") == 1
    assert [s.text for s in t.answer.sentences] == ["근거가 있는 문장."] and len(t.dropped) == 1
    # 반대로 답변을 재생성하면 (추가 호출 사용) 그 뒤로 더 부르지 않는다
    f3 = Fake(plan=[plan("q", "내부", ["딥러닝"])], answer=[bad, bad, bad])
    t3 = agent(conn, f3).ask("q")
    assert f3.count() == 3 and f3.count("answer") == 2                                 # 재생성 1번까지만
    assert [s.text for s in t3.answer.sentences] == ["근거가 있는 문장."]


def test_malformed_plan_falls_back_to_an_internal_search(conn):  # noqa: F811
    ids, _ = ids_for(conn, "딥러닝")
    f = Fake(plan=[res("깨진"), res("또 깨진")], answer=[ans_json(("딥러닝 기록이 있다.", "동아리", [ids[0]]))])
    t = agent(conn, f).ask("딥러닝 질문")
    assert f.count("plan") == 2 and t.qtype == "내부" and t.rewritten == "딥러닝 질문"            # 한 번 다시 요청한 뒤 폴백
    assert t.tool_log[0]["args"]["keywords"] == ["딥러닝", "질문"]                              # 키워드는 질문의 단어에서


# ── 루프: 도구 실행 ──
def test_tool_calls_are_limited_to_three_including_the_forced_search(conn):  # noqa: F811
    ids, _ = ids_for(conn, "딥러닝")
    f = Fake(plan=[plan("q", "통계", ["딥러닝"], tools=[tool("pain_point_stats"), tool("startup_watchlist"), tool("trend_overview")])],
             answer=[ans_json(("딥러닝 활동이 있다.", "동아리", [ids[0]]))])
    t = agent(conn, f).ask("q")
    ran = [c for c in t.tool_log if c["counted"]]
    assert [c["name"] for c in ran] == ["search_evidence", "pain_point_stats", "startup_watchlist"]   # 강제 검색 + 계획 2개
    assert len(t.tool_log) == 4 and "한도" in t.tool_log[3]["error"] and t.tool_log[3]["name"] == "trend_overview"
    assert f.count() == 2


def test_invalid_arguments_do_not_count_toward_the_limit_and_retry_once_at_most(conn):  # noqa: F811
    ids, _ = ids_for(conn, "딥러닝")
    f = Fake(plan=[plan("q", "통계", ["딥러닝"], tools=[tool("pain_point_stats", "지난달", None),
                                                   tool("pain_point_stats", "그저께", None),
                                                   tool("pain_point_stats", "어제", None)])],
             answer=[ans_json(("딥러닝 활동이 있다.", "동아리", [ids[0]]))])
    t = agent(conn, f).ask("q")
    pain = [c for c in t.tool_log if c["name"] == "pain_point_stats"]
    assert len(pain) == 3 and not pain[0]["counted"] and not pain[1]["counted"]                  # 검증 실패는 한도에 세지 않음
    assert "YYYY-MM" in pain[0]["error"] and "두 번까지만" in pain[2]["error"]                      # 같은 도구는 두 번까지만 시도
    assert sum(1 for c in t.tool_log if c["counted"]) == 1                                         # 실행된 건 강제 검색 하나
    f2 = Fake(plan=[plan("q", "통계", ["딥러닝"], tools=[tool("pain_point_stats", "지난달", None), tool("startup_watchlist"),
                                                   tool("trend_overview")])],
              answer=[ans_json(("딥러닝 활동이 있다.", "동아리", [ids[0]]))])
    t2 = agent(conn, f2).ask("q")                                                                  # 실패가 한도를 잡아먹지 않아 나머지 둘이 실행됨
    assert [c["name"] for c in t2.tool_log if c["counted"]] == ["search_evidence", "startup_watchlist", "trend_overview"]


def test_arguments_repaired_by_code_run_normally(conn):  # noqa: F811
    f = Fake(plan=[plan("q", "통계", ["반복되는xyz"], tools=[tool("pain_point_stats", "2026-06-08", "2026-11-30")])],
             answer=[ans_json(("가장 많이 언급된 것은 인력이다.", "내부", ["pain:people@2026-06_2026-11"]))])     # 기간이 id 에 들어간다
    t = agent(conn, f).ask("q")
    c = t.tool_log[1]
    assert c["repaired"] and c["counted"] and c["args"] == {"start": "2026-06", "end": "2026-11"} and not c["error"]
    assert not t.answer.abstained


# ── 루프: abstain, 외부 ──
def test_abstains_without_calling_the_answer_model_when_there_is_no_evidence(conn):  # noqa: F811
    f = Fake(plan=[plan("블록체인 동아리가 있나?", "내부", ["블록체인xyz"])])
    t = agent(conn, f).ask("블록체인?")
    assert t.answer.abstained and f.count("answer") == 0 and f.count() == 1
    assert t.answer.sentences[0].text == ABSTAIN_HEAD and "블록체인xyz" in t.answer.sentences[1].text
    assert all(s.tag == "일반" and not s.source_ids for s in t.answer.sentences)


def test_abstain_looks_at_search_and_sql_tool_results_together(conn):  # noqa: F811
    f = Fake(plan=[plan("반복되는 애로사항 TOP 3", "통계", ["반복되는xyz"], tools=[tool("pain_point_stats")])],
             answer=[ans_json(("가장 많이 언급된 것은 인력 21건이다.", "내부", ["pain:people@all"]))])
    t = agent(conn, f).ask("반복되는 애로사항 TOP 3")
    assert t.tool_log[0]["name"] == "search_evidence" and t.tool_log[0]["items"] == 0          # 강제 검색은 비었다
    assert not t.answer.abstained and f.count("answer") == 1                                   # 그래도 SQL 도구 결과로 답함
    assert t.answer.sentences[0].source_ids == ["pain:people@all"] and not t.dropped
    empty_pain = [tool("pain_point_stats", "2030-01", "2030-02")]
    t2 = agent(conn, Fake(plan=[plan("2030년 애로사항", "통계", ["반복되는xyz"], tools=empty_pain)])).ask("q")
    assert t2.answer.abstained                                                                 # 강제 검색도 SQL 도구도 비면 abstain
    ids, _ = ids_for(conn, "딥러닝")
    f4 = Fake(plan=[plan("q", "통계", ["딥러닝"], tools=empty_pain)], answer=[ans_json(("딥러닝 기록이 있다.", "동아리", [ids[0]]))])
    assert not agent(conn, f4).ask("q").answer.abstained                                       # 검색에만 결과가 있어도 답한다


def test_external_question_says_it_is_not_supported(conn):  # noqa: F811
    f = Fake(plan=[plan("학교 근처 맛집 알려줘", "외부", ["맛집"])])
    t = agent(conn, f).ask("맛집?")
    assert t.answer.sentences[0].text == EXTERNAL_NOTICE and t.answer.abstained and f.count("answer") == 0
    ids, _ = ids_for(conn, "딥러닝")                                                    # 내부 근거가 있으면 그것만 쓴다
    f2 = Fake(plan=[plan("딥러닝 관련 학교 밖 정보", "외부", ["딥러닝"])],
              answer=[ans_json(("내부 기록에는 딥러닝 스터디가 있다.", "동아리", [ids[0]]))])
    t2 = agent(conn, f2).ask("q")
    assert t2.answer.sentences[0].text == EXTERNAL_NOTICE and t2.answer.sentences[1].source_ids == [ids[0]]


# ── 태그는 코드가 정한다 ──
def test_tags_come_from_the_kind_of_the_cited_sources_not_from_the_llm(conn):  # noqa: F811
    good = "AI 분야는 2026년 1학기 앞 3개월 1곳에서 2026년 2학기 3개월 5곳으로 늘었다(변화 +4곳)."
    wrong = ans_json((good, "내부", ["trend:ai:change@2026-11"]))                              # LLM 은 [내부] 라고 했지만 동아리 보고서 근거
    t = agent(conn, Fake(plan=[plan("q", "통계", ["분야"], tools=[tool("trend_overview")])], answer=[wrong])).ask("q")
    assert t.answer.sentences[0].tag == "동아리"
    items = {i.id: i for i in agent_tools.run_tool(conn, "pain_point_stats", {}).items}
    survey_only = [x for x in items.values() if x.refs and all("survey" in (r["doc"] or "") for r in x.refs)]
    assert survey_only and all(x.kind == "내부" for x in survey_only if x.docs is None)       # 만족도 조사만 근거면 내부
    people = items["pain:people@all"]
    assert all("survey" in r["doc"] for r in people.refs)                                   # 대표 3개는 모두 만족도 응답인데
    assert any("meeting_minutes" in d for d in people.docs) and people.kind == "동아리"      # 전체 근거에 회의록이 있으면 동아리
    notes = agent_tools.run_tool(conn, "search_evidence", {"keywords": ["민원"]}).items
    assert any(i.kind == "메모" for i in notes if i.id.startswith("note:"))


def test_tag_priority_is_club_then_internal_then_note_and_no_sources_is_general():
    from agent.answer import assign_tags
    from agent.tools import Item
    club = Item("act:1", "a", refs=[{"doc": "club_union/activity_reports/x.pdf", "page": 1, "where": "w"}])
    internal = Item("pain:x", "b", refs=[{"doc": "startup_center/survey_responses.csv", "page": None, "where": "w"}])
    note = Item("note:1", "c", refs=[{"doc": None, "page": None, "where": "w"}])
    by = {i.id: i for i in (club, internal, note)}
    ss = [Sentence("a", "", ["note:1", "pain:x", "act:1"]), Sentence("b", "", ["note:1", "pain:x"]), Sentence("c", "", ["note:1"]),
          Sentence("d", "", [])]
    assign_tags(ss, by)
    assert [s.tag for s in ss] == ["동아리", "내부", "메모", "일반"]
    meeting = Item("pain:y", "d", refs=[{"doc": "club_union/meeting_minutes/m.pdf", "page": None, "where": "w"}])
    assert meeting.kind == "동아리"


def test_sources_over_three_show_three_and_report_the_total():
    s = Sentence("가", "동아리", ["a:1", "a:2", "a:3", "a:4", "a:5"]).to_dict()
    assert s["shown_source_ids"] == ["a:1", "a:2", "a:3"] and s["total_sources"] == 5 and len(s["source_ids"]) == 5
    assert Sentence("가", "일반", []).to_dict()["total_sources"] == 0


def test_new_topic_is_reported_as_new_without_a_change_number(conn, monkeypatch):  # noqa: F811
    real = agent_tools.trend_overview

    def with_new_topic(c, periods):                                   # 가상 데이터에는 새로 등장한 분야가 없어 결과를 하나 만든다
        out = real(c, periods)
        (plabel, *_), (rlabel, *_) = periods
        row = next(r for r in out["topics"] if r["code"] == "non_tech")
        row["by_period"][plabel] = {**row["by_period"][plabel], "pages": 2, "orgs": 0, "org_names": [], "activities": 0, "evidence": []}
        row["by_period"][rlabel] = {**row["by_period"][rlabel], "pages": 1, "orgs": 1, "org_names": ["가나"], "activities": 1,
                                    "evidence": [{"doc": "club_union/activity_reports/x.pdf", "page": 1, "org": "가나", "month": "2026-09"}]}
        return out
    monkeypatch.setattr(agent_tools, "trend_overview", with_new_topic)
    t = {i.id: i for i in agent_tools.run_tool(conn, "trend_overview", {}).items}
    new = [i for k, i in t.items() if ":new@" in k]
    assert [i.id for i in new] == ["trend:non_tech:new@2026-11"] and all("새로 등장" in i.text and "변화" not in i.text and i.citable for i in new)
    for i in new:
        code = i.id.split(":")[1]
        assert f"trend:{code}:change@2026-11" not in t and f"trend:{code}:prev@2026-11" not in t         # 0곳 항목, 증감 항목이 없다
        assert f"trend:{code}:recent@2026-11" in t
    assert "trend:ai:change@2026-11" in t                                                         # 이전 기간이 있던 분야는 그대로


# ── 추천 유형: 코드가 정한 도구 3개, [제안] 태그 ──
REC_TOOLS = ["trend_overview", "pain_point_stats", "startup_watchlist"]
EV_AI = "AI 분야는 2026년 1학기 앞 3개월 1곳에서 2026년 2학기 3개월 5곳으로 늘었다(변화 +4곳)."
PAIN = "pain:people@all"
TREND = "trend:ai:change@2026-11"
SIG = "sig:창업동아리 그로우업@all"


def rec_fake(*sents):
    return Fake(plan=[plan("이번 학기에 기획할 프로그램을 추천해 달라", "추천", [], tools=[tool("pain_point_stats", "2030-01", "2030-02")])],
                answer=[ans_json(*sents)] * 2)


def test_recommend_runs_the_three_fixed_tools_whatever_the_model_planned(conn):  # noqa: F811
    f = rec_fake((EV_AI, "x", [TREND]), ("인력 연결 프로그램을 창업 동아리 학생에게 제안합니다.", "x", [PAIN, TREND], True))
    t = agent(conn, f).ask("기획 추천해줘")
    assert [c["name"] for c in t.tool_log] == REC_TOOLS                  # 모델이 고른 기간 인자와 상관없이 고정 계획, 검색 없음
    assert all(c["counted"] and not c["error"] and c["args"] == {} for c in t.tool_log)
    assert sum(1 for c in t.tool_log if c["counted"]) <= 3
    assert f.count() == 2 and not t.answer.abstained and not t.dropped
    assert [s.tag for s in t.answer.sentences] == ["동아리", "제안"]
    assert t.answer.sentences[1].source_ids == [PAIN, TREND]               # 제안의 출처는 근거 항목


def test_recommend_answer_format_reaches_the_llm_with_all_three_kinds_of_evidence(conn):  # noqa: F811
    f = rec_fake((EV_AI, "x", [TREND]), ("멘토 연결 프로그램을 제안합니다.", "x", [PAIN], True))
    agent(conn, f).ask("아이디어를 추천해줘")
    sent = json.loads(f.calls[1]["messages"][0].text)
    assert sent["type"] == "추천"
    prefixes = {i["id"].split(":")[0] for i in sent["evidence"]}
    assert {"trend", "pain", "sig"} <= prefixes
    system = f.calls[1]["system"]
    assert "proposal" in system and "무엇을" in system and "누구에게" in system and "어떤 근거로" in system and "창업지원단 담당자" in system


def test_proposal_without_evidence_ids_is_removed(conn):  # noqa: F811
    f = rec_fake((EV_AI, "x", [TREND]), ("근거 없는 제안입니다.", "x", [], True), ("없는 id 를 인용한 제안입니다.", "x", ["act:99999"], True),
                 ("근거 있는 제안입니다.", "x", [SIG], True))
    t = agent(conn, f).ask("기획 추천해줘")
    assert [s.text for s in t.answer.sentences] == [EV_AI, "근거 있는 제안입니다."]
    assert t.answer.sentences[1].tag == "제안"
    assert len(t.dropped) == 2 and any("근거 id" in d["reason"] for d in t.dropped)


def test_proposal_with_a_new_number_is_removed(conn):  # noqa: F811
    f = rec_fake((EV_AI, "x", [TREND]), ("신청 학생 77명을 대상으로 인력 연결을 제안합니다.", "x", [PAIN], True), ("인력 연결 프로그램을 제안합니다.", "x", [PAIN], True))
    t = agent(conn, f).ask("기획 추천해줘")
    assert [s.text for s in t.answer.sentences] == [EV_AI, "인력 연결 프로그램을 제안합니다."]
    assert any("77" in d["reason"] for d in t.dropped)
    # 질문에 있던 숫자도 제안에는 쓸 수 없다 (근거 문장과 달리)
    from agent.check import check_sentences
    by = {i.id: i for i in agent_tools.run_tool(conn, "pain_point_stats", {}).items}
    prop = Sentence("프로그램 77개를 제안합니다.", "", [PAIN], True)
    assert check_sentences([prop], by, "77개 추천해줘")
    assert check_sentences([Sentence("프로그램 77개입니다.", "", [PAIN], False)], by, "77개 추천해줘") == []


def test_proposal_flag_is_ignored_outside_the_recommend_type(conn):  # noqa: F811
    ids, _ = ids_for(conn, "딥러닝")
    f = Fake(plan=[plan("q", "내부", ["딥러닝"])], answer=[ans_json(("딥러닝 기록이 있다.", "x", [ids[0]], True))])
    t = agent(conn, f).ask("q")
    assert t.answer.sentences[0].tag == "동아리" and not t.answer.sentences[0].proposal


def test_recommend_turn_survives_the_cache(conn, tmp_path):  # noqa: F811
    f = rec_fake((EV_AI, "x", [TREND]), ("인력 연결 프로그램을 제안합니다.", "x", [PAIN], True))
    a = agent(conn, f, tmp_path)
    t1, n = a.ask("기획 추천해줘"), f.count()
    t2 = a.ask("기획 추천해줘")
    assert f.count() == n and t2.cached and [s.tag for s in t2.answer.sentences] == ["동아리", "제안"] and t2.answer.sentences[1].proposal


def test_recommend_abstains_when_all_three_tools_are_empty(conn, monkeypatch):  # noqa: F811
    for name in REC_TOOLS:
        monkeypatch.setattr(agent_tools.REGISTRY[name], "fn", lambda c, **k: [])
    f = Fake(plan=[plan("기획 추천", "추천", [])])
    t = agent(conn, f).ask("기획 추천해줘")
    assert t.answer.abstained and f.count("answer") == 0 and [c["name"] for c in t.tool_log] == REC_TOOLS


def test_prompts_narrow_general_and_give_examples():
    from agent import prompts
    p = prompts.PLAN_SYSTEM
    assert "추천" in prompts.PLAN_SCHEMA["properties"]["type"]["enum"] and "창업지원단 담당자" in p and "학생을 대상으로 하는 지원 프로그램" in p
    assert p.count("기획 추천해줘") >= 1 and "아이디어를 추천해줘" in p and "이번 학기에 뭘 기획하면 좋을까?" in p        # 추천 예시 3
    assert "기획안 목표 어떻게 잡아?" in p and "안녕하세요" in p                                                           # 일반 예시 2
    assert "딥러닝 스터디 활동이 어땠어?" in p and "그로우업의 최근 회의 내용은?" in p                                     # 내부 예시 2
    assert "일반이 아니다" in p                                                                                          # 기획, 프로그램, 동아리 관련은 일반 금지
    from agent import PROMPT_VERSION
    assert PROMPT_VERSION == "chat-v4"


# ── 일반 질문 ──
def test_general_advice_question_is_answered_with_the_general_tag_not_abstained(conn):  # noqa: F811
    q = "기획안 쓸 때 목표를 어떻게 잡아?"
    f = Fake(plan=[plan(q, "일반")],
             answer=[ans_json(("목표는 대상, 기간, 기대 변화를 한 문장으로 먼저 적어 보세요.", "일반", []))])
    t = agent(conn, f).ask(q)
    assert not t.answer.abstained and t.tool_log == [] and f.count() == 2
    assert [s.tag for s in t.answer.sentences] == ["일반"] and t.sources == []
    sent = json.loads(f.calls[1]["messages"][0].text)
    assert sent["type"] == "일반" and sent["evidence"] == []
    assert "일반" in f.calls[0]["system"] and "기획안" in f.calls[0]["system"]            # 계획 프롬프트가 이런 질문을 일반으로 분류하게 안내
    assert "abstain 하지 말고" in f.calls[1]["system"]                                    # 답변 프롬프트가 기권하지 말라고 안내


def test_general_answer_with_invented_numbers_or_sources_is_still_checked(conn):  # noqa: F811
    bad = ans_json(("보통 87%가 그렇게 합니다.", "일반", []), ("근거 없는 id.", "일반", ["act:1"]), ("숫자 없는 조언.", "일반", []))
    t = agent(conn, Fake(plan=[plan("목표?", "일반")], answer=[bad, bad])).ask("목표?")
    assert [s.text for s in t.answer.sentences] == ["숫자 없는 조언."]


# ── sanitize: 키보드로 칠 수 있는 문자만 ──
@pytest.mark.parametrize("raw,want", [
    ("\u2192 \u21d2 \u27a1", "-> -> ->"), ("\u2190 \u21d0", "<- <-"), ("\u2194 \u21d4", "<-> <->"),
    ("AI\u00b7데이터", "AI/데이터"), ("AI\u318d데이터", "AI/데이터"), ("가\u2027나\u2219다\u2022라", "가/나/다/라"),
    ("AI \u00b7 데이터", "AI, 데이터"),
    ("가\u2014나", "가 - 나"), ("가 \u2013 나", "가 - 나"), ("가\u2015나", "가 - 나"),
    ("\u2018가\u2019", "'가'"), ("\u201c가\u201d", '"가"'), ("가\u2026", "가..."), ("3\u00d74", "3x4"), ("\u203b참고", "*참고"),
    ("\u2460 가 \u2461 나", "1. 가 2. 나"), ("가\u00a0나", "가 나"), ("가\u200b나", "가나"),
])
def test_sanitize_rules(raw, want):
    assert sanitize_mod.sanitize(raw) == want


def test_sanitize_real_sentence_and_leftovers(caplog, monkeypatch):
    real = "AI\u00b7데이터 분야는 1곳 \u2192 5곳으로 늘었습니다(변화 +4곳)."
    assert sanitize_mod.sanitize(real) == "AI/데이터 분야는 1곳 -> 5곳으로 늘었습니다(변화 +4곳)."
    assert sanitize_mod.leftovers(sanitize_mod.convert(real)) == []
    with pytest.raises(ValueError):                                   # 테스트에서는 STRICT: 변환표에 없는 문자가 남으면 실패
        sanitize_mod.sanitize("\u2605 별")
    monkeypatch.setattr(sanitize_mod, "STRICT", False)
    monkeypatch.setattr(sanitize_mod.log, "disabled", False)        # alembic fileConfig 가 기존 로거를 꺼 둘 수 있다
    with caplog.at_level("WARNING", logger="agent.sanitize"):
        assert sanitize_mod.sanitize("\u2605 별") == "\u2605 별"          # 운영에서는 그대로 두고 경고만
    assert "U+2605" in caplog.text


def test_checks_use_the_original_sentence_and_sanitize_runs_after(conn):  # noqa: F811
    good = "AI\u00b7데이터: 활동 동아리 2026년 1학기 앞 3개월 1곳 \u2192 2026년 2학기 3개월 5곳 (변화 +4곳)."
    wrong = "AI\u00b7데이터 분야는 1곳 \u2192 6곳."                                   # 6곳은 근거에 없음: 원래 문장 기준 검사에서 걸려야 함
    f = Fake(plan=[plan("q", "통계", ["분야"], tools=[tool("trend_overview")])],
             answer=[ans_json((good, "내부", ["trend:ai:change@2026-11"]), (wrong, "내부", ["trend:ai:change@2026-11"]))] * 2)
    t = agent(conn, f).ask("q")
    assert [s.text for s in t.answer.sentences] == [sanitize_mod.convert(good)]
    assert "/" in t.answer.sentences[0].text and "->" in t.answer.sentences[0].text
    assert t.dropped and t.dropped[0]["text"] == wrong and "6" in t.dropped[0]["reason"]     # dropped 에는 바꾸기 전 문장
    src = t.sources[0]                                                                       # 근거 문장(text)은 원문 그대로
    assert src["text"] == next(i.text for i in agent_tools.run_tool(conn, "trend_overview", {}).items if i.id == "trend:ai:change@2026-11")
    assert all(sanitize_mod.leftovers(r["where"]) == [] for r in src["refs"])


def test_notices_and_labels_are_sanitized_and_quotes_are_not(conn):  # noqa: F811
    assert sanitize_mod.leftovers(EXTERNAL_NOTICE + ABSTAIN_HEAD) == []
    t = agent(conn, Fake(plan=[plan("학교 근처 맛집 알려줘", "외부", ["맛집xyz"])])).ask("q")
    assert all(sanitize_mod.leftovers(s.text) == [] for s in t.answer.sentences)
    item = agent_tools.Item("act:1", "원문\u00b7인용 \u2192 그대로", org="A\u00b7B", refs=[{"doc": "d", "page": 1, "where": "w\u2014x"}])
    from agent.loop import _sources
    from agent.answer import Answer
    out = _sources(Answer([Sentence("가", "동아리", ["act:1"])]), {"act:1": item})[0]
    assert out["text"] == "원문\u00b7인용 \u2192 그대로" and out["org"] == "A/B" and out["refs"][0]["where"] == "w - x"


# ── 루프: 검사 ──
def test_sentences_without_valid_sources_are_removed(conn):  # noqa: F811
    ids, _ = ids_for(conn, "딥러닝")
    bad = ans_json(("근거가 있는 문장.", "동아리", [ids[0]]), ("출처가 없는 문장.", "동아리", []),
                   ("없는 id 를 댄 문장.", "내부", ["act:99999"]))
    f = Fake(plan=[plan("q", "내부", ["딥러닝"])], answer=[bad, bad])
    t = agent(conn, f).ask("q")
    assert f.count("answer") == 2 and [s.text for s in t.answer.sentences] == ["근거가 있는 문장."]
    assert len(t.dropped) == 2 and "source_ids" in t.dropped[0]["reason"]
    assert "2번 문장" in f.calls[-1]["messages"][0].text and "3번 문장" in f.calls[-1]["messages"][0].text


def test_change_items_carry_sources_so_the_sentence_survives_the_check(conn):  # noqa: F811
    good = "AI 분야는 2026년 1학기 앞 3개월 1곳에서 2026년 2학기 3개월 5곳으로 늘었다(변화 +4곳)."
    ans = ans_json((good, "내부", ["trend:ai:change@2026-11"]), ("설명만 있는 항목을 인용한 문장.", "내부", ["trend:note"]))
    f = Fake(plan=[plan("관심이 늘어난 분야", "통계", ["분야"], tools=[tool("trend_overview")])], answer=[ans, ans])
    t = agent(conn, f).ask("관심이 늘어난 분야는?")
    kept = [s.text for s in t.answer.sentences]
    assert kept == [good]
    assert t.sources and t.sources[0]["id"] == "trend:ai:change@2026-11" and t.sources[0]["refs"]       # 출처 목록이 비지 않는다
    assert any("출처" in d["reason"] for d in t.dropped)


def test_all_sentences_dropped_means_abstain(conn):  # noqa: F811
    ids, _ = ids_for(conn, "딥러닝")
    bad = ans_json(("출처 없음.", "동아리", []))
    t = agent(conn, Fake(plan=[plan("q", "내부", ["딥러닝"])], answer=[bad, bad])).ask("q")
    assert t.answer.abstained and t.answer.sentences[0].text == ABSTAIN_HEAD


def test_malformed_answer_json_is_retried_once(conn):  # noqa: F811
    ids, _ = ids_for(conn, "딥러닝")
    f = Fake(plan=[plan("q", "내부", ["딥러닝"])], answer=[res("이건 JSON 이 아님"), ans_json(("딥러닝 기록이 있다.", "동아리", [ids[0]]))])
    t = agent(conn, f).ask("q")
    assert f.count("answer") == 2 and t.answer.sentences[0].text == "딥러닝 기록이 있다."


def test_history_is_sent_to_the_plan_call(conn):  # noqa: F811
    f = Fake(plan=[plan("그 동아리의 서버 문제는?", "내부", [])], answer=[ans_json(("서버 이야기.", "일반", []), abstained=True)])
    t = agent(conn, f).ask("그건?", history=[{"role": "user", "text": "락픽 알려줘"}])
    sent = json.loads(f.calls[0]["messages"][0].text)
    assert sent["history"][0]["text"] == "락픽 알려줘" and sent["question"] == "그건?" and sent["data_range"]["last"] == "2026-11"
    assert t.rewritten == "그 동아리의 서버 문제는?" and t.tool_log[0]["args"]["keywords"][0] == "동아리의"


# ── 캐시, 사용량 ──
def test_cache_returns_the_same_turn_without_the_answer_call(conn, tmp_path):  # noqa: F811
    ids, _ = ids_for(conn, "딥러닝")
    f = Fake(plan=[plan("q", "내부", ["딥러닝"])], answer=[ans_json(("딥러닝 기록이 있다.", "동아리", [ids[0]]))])
    a = agent(conn, f, tmp_path)
    t1 = a.ask("딥러닝?")
    n = f.count()
    t2 = a.ask("딥러닝?")
    assert f.count() == n and t2.cached and t2.usage == []                              # 계획도, 답변도 다시 부르지 않음
    assert t2.answer.to_dict() == t1.answer.to_dict()
    conn.execute("INSERT INTO staff_notes (noted_on, source_type, content, pii_masked) VALUES ('2030-01-01', 'x', 'y', true)")
    try:                                                                                # 데이터가 바뀌면 지문이 달라져 캐시 무효
        f.q["answer"].append(ans_json(("딥러닝 기록이 있다.", "동아리", [ids[0]])))
        assert not a.ask("딥러닝?").cached and f.count() == n + 1
    finally:
        conn.execute("DELETE FROM staff_notes WHERE content = 'y'")


def test_usage_is_printed_per_call(conn):  # noqa: F811
    ids, _ = ids_for(conn, "딥러닝")
    lines = []
    f = Fake(plan=[plan("q", "내부", ["딥러닝"])], answer=[ans_json(("딥러닝 기록이 있다.", "동아리", [ids[0]]))])
    t = agent(conn, f, printer=lines.append).ask("q")
    assert sum(1 for x in lines if x.startswith("[LLM]")) == 2
    assert [u["thinking"] for u in t.usage] == ["LOW", "LOW"]


# ── 클라이언트: 모델, 속도 제한, 생각 수준, 하루 한도 ──
def _client(monkeypatch, model="chat-model-a", **env):
    monkeypatch.setattr(config, "load_env", lambda: None)
    monkeypatch.setenv("GEMINI_API_KEY", "dummy")
    monkeypatch.setenv("CHAT_MODEL", model)
    monkeypatch.setenv("LLM_RPM", "6000")                                  # 시험이 속도 제한 때문에 기다리지 않게 (모델별 제한기는 첫 값을 기억)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    return chat_llm.ChatClient()


def test_chat_model_is_required_and_never_falls_back_to_gemini_model(monkeypatch):
    monkeypatch.delenv("CHAT_MODEL", raising=False)
    monkeypatch.setenv("GEMINI_MODEL", "structuring-model")
    monkeypatch.setenv("GEMINI_API_KEY", "dummy")
    monkeypatch.setattr(config, "load_env", lambda: None)
    with pytest.raises(SystemExit) as e:
        chat_llm.ChatClient()
    assert "CHAT_MODEL" in str(e.value) and "대체하지 않습니다" in str(e.value)


def test_rate_limiter_is_separate_per_model(monkeypatch):
    a, b = _client(monkeypatch, "chat-model-rpm", LLM_RPM="6"), _client(monkeypatch, "chat-model-rpm", LLM_RPM="6")
    assert a.model == "chat-model-rpm" and a.limiter is b.limiter and a.limiter.interval == pytest.approx(10.0)
    assert chat_llm.limiter_for("structuring-model", 6) is not a.limiter                 # 모델마다 따로 센다


def _stub(client, outcomes, seen):
    def generate_content(model, contents, config):
        seen.append(config)
        o = outcomes.pop(0)
        if isinstance(o, Exception):
            raise o
        return SimpleNamespace(usage_metadata=SimpleNamespace(prompt_token_count=10, candidates_token_count=5, thoughts_token_count=1),
                               candidates=[SimpleNamespace(content=SimpleNamespace(parts=[SimpleNamespace(text="{}", thought=False)]))],
                               model_version="m-1")
    client.client = SimpleNamespace(models=SimpleNamespace(generate_content=generate_content))


def _level(cfg):
    lv = cfg.thinking_config.thinking_level
    return str(getattr(lv, "value", lv))


def test_thinking_is_minimal_for_the_plan_and_low_for_the_answer(monkeypatch):
    c = _client(monkeypatch)
    seen = []
    _stub(c, [None, None], seen)
    r1 = c.generate("plan", "s", [chat_llm.Message("user", "q")], {"type": "object"})
    r2 = c.generate("answer", "s", [chat_llm.Message("user", "q")], {"type": "object"})
    assert [_level(s) for s in seen] == ["MINIMAL", "LOW"] and (r1.thinking, r2.thinking) == ("MINIMAL", "LOW")
    assert r1.input_tokens == 10 and r1.output_tokens == 6                              # 출력 = 답변 + 생각 토큰
    c2 = _client(monkeypatch, CHAT_THINK_PLAN="medium", CHAT_THINK_ANSWER="high")
    assert c2.levels == {"plan": "MEDIUM", "answer": "HIGH"}
    with pytest.raises(SystemExit):
        _client(monkeypatch, CHAT_THINK_PLAN="없는수준")


def test_thinking_level_falls_back_one_step_when_the_model_refuses_it(monkeypatch):
    c = _client(monkeypatch)
    seen = []
    refuse = genai_errors.ClientError(400, {"error": {"message": "Thinking level MINIMAL is not supported for this model"}})
    _stub(c, [refuse, None, None], seen)
    r = c.generate("plan", "s", [chat_llm.Message("user", "q")], {"type": "object"})
    assert r.thinking == "LOW" and c.levels["plan"] == "LOW" and len(seen) == 2          # 한 단계 올려 다시 시도, 이후 기억
    c.generate("plan", "s", [chat_llm.Message("user", "q")], {"type": "object"})
    assert [_level(s) for s in seen] == ["MINIMAL", "LOW", "LOW"]


def test_daily_quota_is_not_retried(monkeypatch):
    c = _client(monkeypatch)
    seen = []
    quota = genai_errors.ClientError(429, {"error": {"message": "Generate content requests per day limit exceeded on Free Tier"}})
    _stub(c, [quota, None], seen)
    with pytest.raises(QuotaExceeded):
        c.generate("plan", "s", [chat_llm.Message("user", "q")], {"type": "object"})
    assert len(seen) == 1                                                                # 기다려도 풀리지 않으니 재시도하지 않는다


# ── 실제 실행 스크립트: 429 가 나면 남은 질문은 건너뛰고 거기까지 저장 ──
def test_run_questions_stops_on_quota_and_keeps_partial_results(conn, tmp_path):  # noqa: F811
    ids, _ = ids_for(conn, "딥러닝")

    class Quota(Fake):
        def generate(self, purpose, system, messages, schema=None):
            if purpose == "answer" and self.count("answer") >= 2:
                raise QuotaExceeded("API 오류 429 (하루 한도 초과)")
            return super().generate(purpose, system, messages, schema)
    f = Quota(plan=[plan(f"q{n}", "내부", ["딥러닝"]) for n in (1, 2, 3)],
              answer=[ans_json(("딥러닝 기록이 있다.", "동아리", [ids[0]])) for _ in range(2)])
    printed = []
    out = runs.run_questions(conn, f, ["Q1", "Q2", "Q3", "Q4", "Q5"], printer=printed.append)
    assert [r["question"] for r in out["results"]] == ["Q1", "Q2"]
    assert out["skipped"] == ["Q3", "Q4", "Q5"] and out["stopped"]["at"] == "Q3" and "429" in out["stopped"]["reason"]
    assert out["totals"] == {"questions_answered": 2, "questions_skipped": 3, "llm_calls": 4, "input": 400, "output": 80}
    path = runs.save(out, tmp_path / "r.json")
    assert json.loads(path.read_text(encoding="utf-8"))["skipped"] == ["Q3", "Q4", "Q5"]
    assert any("[중단]" in x for x in printed)


def test_run_questions_does_not_swallow_other_errors(conn):  # noqa: F811
    class Boom(Fake):
        def generate(self, *a, **k):
            raise chat_llm.LLMCallError("API 오류 500: 서버")
    with pytest.raises(chat_llm.LLMCallError):
        runs.run_questions(conn, Boom(), ["Q1"], printer=lambda x: None)


# ── 실제 API (slow + llm): 질문 5개 1회. RUN_LLM_TESTS=1 이고 CHAT_MODEL 이 있어야 돈다 ──
@pytest.mark.slow
@pytest.mark.llm
def test_real_api_five_questions_once():
    import psycopg
    from agent.__main__ import render
    from agent.loop import Turn

    assert LIVE_URL, "개발 DB 주소(.env DATABASE_URL)가 없음"
    client = chat_llm.ChatClient()
    with psycopg.connect(LIVE_URL, autocommit=True) as c:
        out = runs.run_questions(c, client, printer=print)
    path = runs.save(out)
    for r in out["results"]:
        print("\n" + "=" * 70 + "\n" + render(Turn.from_dict(r)))
    t = out["totals"]
    print(f"\n[합계] 질문 {t['questions_answered']}개 답함, {t['questions_skipped']}개 건너뜀, LLM 호출 {t['llm_calls']}회, "
          f"입력 {t['input']:,} / 출력 {t['output']:,} 토큰, 모델 {client.model}\n[저장] {path}")
    for r in out["results"]:
        ok = {s["id"] for s in r["sources"]}
        for s in r["answer"]["sentences"]:
            assert s["tag"] == "일반" or (s["source_ids"] and set(s["source_ids"]) <= ok)
    assert os.environ.get("CHAT_MODEL")
