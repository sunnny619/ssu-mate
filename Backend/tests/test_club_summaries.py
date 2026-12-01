"""structuring summarize-clubs: 가짜 클라이언트로 요약 저장, 재사용, 검증, 보호, 내보내기 (실제 API 는 부르지 않음)."""
import json

import pytest

from structuring import club_summaries as cs
from structuring.llm import LLMCallError, LLMResult
from test_tools import conn, db_url  # noqa: F401  (임시 DB, labels.json 정답을 LLM 결과로 넣어 둔 상태)
from tools import club_profiles as cp
from tools import export_clubs

GOOD = "이 동아리는 스터디와 프로젝트를 함께 운영한다. 최근에는 시범 운영과 발표 준비가 이어졌다. 회의에서는 인력과 지원 관련 어려움이 언급됐다."


class Fake:
    model = "fake-model"

    def __init__(self, *responses):
        self.responses, self.calls = list(responses), []

    def generate(self, system, user, schema):
        self.calls.append(user)
        r = self.responses.pop(0) if self.responses else GOOD
        if isinstance(r, Exception):
            raise r
        if callable(r):
            r = r(user)
        if isinstance(r, str):
            r = {"summary": r, "sources": [json.loads(user.split("\n\n앞선 답")[0])["docs"][0]["file"]]}
        return LLMResult(text=json.dumps(r, ensure_ascii=False), input_tokens=10, output_tokens=5, model="fake-model-001")


@pytest.fixture
def clean(conn):  # noqa: F811
    conn.execute("DELETE FROM club_summaries")
    yield conn
    conn.execute("DELETE FROM club_summaries")


def profiles(conn):
    return cp.club_profiles(conn)


def run(conn, client, **kw):
    return cs.summarize_clubs(conn, client, profiles(conn), printer=lambda x: None, **kw)


def test_input_contains_only_structured_fields_no_contact_or_body(clean):
    p = profiles(clean)[0]
    p["head"] = {"email": "x@ssu.ac.kr"}
    inp = cs.summary_input(p)
    assert set(inp) == {"club", "fields", "recent_flow", "running_projects", "meeting_talk", "connection", "docs"}
    assert "x@ssu.ac.kr" not in json.dumps(inp, ensure_ascii=False)


def test_summary_saved_with_prompt_version_model_and_sources(clean):
    c = Fake()
    s = run(clean, c)
    assert (s["done"], s["calls"], s["invalid"]) == (5, 5, 0)
    row = clean.execute("SELECT summary, source_docs, prompt_version, model, review_status, length(input_hash) "
                        "FROM club_summaries WHERE org_id = 1").fetchone()
    assert row[0] == GOOD and row[2] == cs.PROMPT_VERSION and row[3] == "fake-model-001" and row[4:] == ("auto", 64)
    assert row[1][0]["doc"].startswith("club_union/") and row[1][0]["page"] is None      # 출처 문서


def test_same_input_is_reused_and_changed_input_is_regenerated(clean):
    run(clean, Fake())
    c2 = Fake()
    s = run(clean, c2)
    assert (s["skipped"], s["calls"]) == (5, 0)                       # 입력이 같으면 다시 부르지 않음
    clean.execute("UPDATE activities SET title = title || ' (수정)' WHERE org_id = 1")
    try:
        c3 = Fake()
        s = run(clean, c3)
        assert (s["calls"], s["skipped"]) == (1, 4)                      # 바뀐 동아리만 다시
    finally:
        clean.execute("UPDATE activities SET title = replace(title, ' (수정)', '')")
    s = run(clean, Fake(), redo=True)
    assert s["calls"] == 5


def test_validation_failures_retry_once_then_not_stored(clean):
    bad_two = "문장은 두 개뿐이다. 그래서 틀렸다."
    c = Fake(bad_two, bad_two)
    s = cs.summarize_clubs(clean, c, profiles(clean)[:1], printer=lambda x: None)
    assert (s["invalid"], s["done"], s["calls"]) == (1, 0, 2)
    assert "정확히 3문장" in c.calls[1] and clean.execute("SELECT count(*) FROM club_summaries").fetchone()[0] == 0


def test_retry_can_fix_the_answer(clean):
    c = Fake("두 문장이다. 틀렸다.", GOOD)
    s = cs.summarize_clubs(clean, c, profiles(clean)[:1], printer=lambda x: None)
    assert (s["done"], s["calls"]) == (1, 2)


@pytest.mark.parametrize("answer,why", [
    ({"summary": GOOD + " 추가", "sources": ["club_union/a.pdf"]}, "3문장"),
    ({"summary": GOOD, "sources": ["club_union/없는문서.pdf"]}, "부분집합"),
    ({"summary": GOOD, "sources": []}, "부분집합"),
    ({"summary": "활동이 777건 있었다. 둘째다. 셋째다.", "sources": None}, "입력에 없는 숫자"),
    ({"summary": "연락은 010-1234-5678 로 한다. 둘째다. 셋째다.", "sources": None}, "전화번호"),
])
def test_validate_rejects(clean, answer, why):
    p = profiles(clean)[0]
    inp = cs.summary_input(p)
    if answer["sources"] is None:
        answer = {**answer, "sources": [inp["docs"][0]["file"]]}
    errors = cs.validate(answer, inp)
    assert any(why in e for e in errors), errors


def test_numbers_that_are_in_the_input_are_allowed(clean):
    p = profiles(clean)[0]
    inp = cs.summary_input(p)
    n = next(x for x in __import__("re").findall(r"\d+", json.dumps(inp, ensure_ascii=False)))
    out = {"summary": f"{n} 이라는 숫자가 입력에 있다. 둘째다. 셋째다.", "sources": [inp["docs"][0]["file"]]}
    assert cs.validate(out, inp) == []


def test_api_error_is_counted_and_nothing_stored(clean):
    s = cs.summarize_clubs(clean, Fake(LLMCallError("한도 초과")), profiles(clean)[:1], printer=lambda x: None)
    assert (s["error"], s["done"]) == (1, 0)


def test_verified_summary_is_never_overwritten(clean):
    run(clean, Fake())
    clean.execute("UPDATE club_summaries SET review_status = 'verified', summary = '사람이 고친 요약.' WHERE org_id = 1")
    s = run(clean, Fake(), redo=True)
    assert s["protected"] == 1
    assert clean.execute("SELECT summary FROM club_summaries WHERE org_id = 1").fetchone()[0] == "사람이 고친 요약."


def test_unmasked_source_docs_are_refused(clean):
    clean.execute("UPDATE documents SET pii_masked = false WHERE id = (SELECT document_id FROM meetings WHERE org_id = 1 LIMIT 1)")
    try:
        c = Fake()
        s = run(clean, c)
        assert s["refused"] == 1 and s["done"] == 4
    finally:
        clean.execute("UPDATE documents SET pii_masked = true")


def test_dry_run_does_not_call_or_store(clean):
    c = Fake()
    s = run(clean, c, dry_run=True)
    assert (s["calls"], s["done"]) == (0, 0) and not c.calls
    assert clean.execute("SELECT count(*) FROM club_summaries").fetchone()[0] == 0


def test_export_includes_summary_only_when_the_input_is_current(clean):
    run(clean, Fake())
    data = export_clubs.build(clean)
    assert all(c["aiSummary"] == GOOD and c["aiSummarySources"] for c in data["clubs"])
    clean.execute("UPDATE activities SET title = title || ' (수정)' WHERE org_id = 1")
    try:
        data = export_clubs.build(clean)
        assert "aiSummary" not in next(c for c in data["clubs"] if c["id"] == "c1")     # 입력이 바뀌어 낡은 요약은 뺌
        assert "aiSummary" in next(c for c in data["clubs"] if c["id"] == "c2")
    finally:
        clean.execute("UPDATE activities SET title = replace(title, ' (수정)', '')")
