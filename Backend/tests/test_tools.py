"""tools (trend_overview, pain_point_stats, startup_watchlist, report) 테스트.

임시 DB 에 labels.json (LABEL_CHANGES.md 의 수정이 이미 반영된 정답) 을 'LLM 이 정답을 냈다면' 의 결과로 넣고,
도구의 SQL 이 expected_stats.json 과 같은 숫자를 내는지 본다. 활동 수(묶음 기준 추정치)는 대조하지 않고 값만 출력한다.
LLM 이 실제로 낸 결과와의 차이는 테스트가 아니라 리포트에서 본다.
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
from structuring import vocab
from tools import quality, report
from tools.pain import pain_point_stats
from tools.trend import trend_overview
from tools.watchlist import startup_watchlist

BACKEND = Path(__file__).resolve().parents[1]
FAKE = BACKEND.parent / "data" / "fake"
TEST_DB = "ssumate_test_tools"
PERIODS = [("h1", "2026-03", "2026-06"), ("h2", "2026-09", "2026-11")]
EXPECTED_KEYS = {"h1": "topic_stats_h1_2026-03_to_06", "h2": "topic_stats_h2_2026-09_to_11"}
SRC_KEYS = {"meeting": "meeting_minutes", "survey": "survey", "note": "staff_notes"}


def load():
    L = json.loads((FAKE / "eval" / "labels.json").read_text(encoding="utf-8"))
    E = json.loads((FAKE / "eval" / "expected_stats.json").read_text(encoding="utf-8"))
    return L, E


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


def seed(c, L):
    """정답 파일을 그대로 DB 에 넣는다 (club_union 문서만. edge_cases 는 expected_stats 에 포함되지 않음)."""
    org_id = {}
    for i, o in enumerate(L["organizations"], 1):
        c.execute("INSERT INTO organizations (id, name, org_type, division) VALUES (%s, %s, %s, %s)",
                  (i, o["name"], o["org_type"], o.get("division")))
        org_id[o["key"]] = i
    doc_id = {}
    meet_month = {m["doc"]: m["meeting_date"][:8] + "01" for m in L["meetings"]}
    for d in L["documents"]:
        if not d["file"].startswith("club_union/"):
            continue
        month = d["report_month"] or meet_month.get(d["file"])
        doc_id[d["file"]] = c.execute(
            """INSERT INTO documents (source, org_id, org_resolved_by, doc_type, title, report_month, file_path,
                                      content_hash, pii_masked) VALUES ('club_union', %s, 'upload_context', %s, %s, %s,
                                      %s, %s, true) RETURNING id""",
            (org_id[d["org"]], d["doc_type"], d["file"], month, d["file"], d["file"])).fetchone()[0]
    topic_id = dict(c.execute("SELECT code, id FROM topics").fetchall())
    proj_id = {}
    for p in L["projects"]:
        proj_id[p["key"]] = c.execute(
            "INSERT INTO club_projects (org_id, title, activity_type) VALUES (%s, %s, %s) RETURNING id",
            (org_id[p["org"]], p["title"], p["activity_type"])).fetchone()[0]
    acts = 0
    for a in L["activities"]:
        if a["doc"] not in doc_id:
            continue
        llm = a["llm"]
        aid = c.execute(
            """INSERT INTO activities (document_id, org_id, activity_month, activity_date, activity_type, title, body,
                                       roles, evidence_quote, extraction_model, prompt_version, structured_at,
                                       extracted_at, source_page, item_index, project_id)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'gold', 'gold', now(), now(), %s, %s, %s) RETURNING id""",
            (doc_id[a["doc"]], org_id[a["org"]], a["activity_month"], a["activity_date"], llm["activity_type"],
             llm["title_reference"], a["body"], llm["roles"], llm["evidence_quote"], a["page_no"], a["page_no"] - 1,
             proj_id.get(a["project"]))).fetchone()[0]
        acts += 1
        for t in llm["topics"]:
            c.execute("INSERT INTO activity_topics (activity_id, topic_id) VALUES (%s, %s)", (aid, topic_id[t]))
        for s in llm["startup_signals"]:
            c.execute("""INSERT INTO startup_signals (org_id, activity_id, signal_type, signal_month, evidence_quote,
                                                      extraction_model, prompt_version)
                         VALUES (%s, %s, %s, %s, %s, 'gold', 'gold')""",
                      (org_id[a["org"]], aid, s["type"], a["activity_month"], s["evidence"]))
    for m in L["meetings"]:
        cols = {vocab.MEETING_SECTIONS[k]: v for k, v in m["sections"].items()}
        mid = c.execute(
            f"""INSERT INTO meetings (document_id, org_id, meeting_date, attendee_count, {', '.join(cols)})
                VALUES (%s, %s, %s, %s, {', '.join(['%s'] * len(cols))}) RETURNING id""",
            (doc_id[m["doc"]], org_id[m["org"]], m["meeting_date"], m["attendee_count"], *cols.values())).fetchone()[0]
        month = m["meeting_date"][:8] + "01"
        for p in m["pain_points"]:
            c.execute("""INSERT INTO pain_points (document_id, meeting_id, org_id, category, mentioned_month, quote,
                                                  extraction_model, prompt_version)
                         VALUES (%s, %s, %s, %s, %s, %s, 'gold', 'gold')""",
                      (doc_id[m["doc"]], mid, org_id[m["org"]], p["category"], month, p["quote"]))
        for s in m["startup_signals"]:
            c.execute("""INSERT INTO startup_signals (org_id, meeting_id, signal_type, signal_month, evidence_quote,
                                                      extraction_model, prompt_version)
                         VALUES (%s, %s, %s, %s, %s, 'gold', 'gold')""",
                      (org_id[m["org"]], mid, s["type"], month, s["evidence"]))
    sdoc = c.execute("""INSERT INTO documents (source, doc_type, title, file_path, content_hash, pii_masked)
                        VALUES ('startup_center', 'survey_result', 's', 'startup_center/survey_responses.csv', 'survey',
                                true) RETURNING id""").fetchone()[0]
    for row, s in enumerate(L["survey_responses"], 2):
        rid = c.execute("""INSERT INTO survey_responses (document_id, row_no, response_id, free_texts)
                           VALUES (%s, %s, %s, '{}') RETURNING id""", (sdoc, row, s["response_id"])).fetchone()[0]
        for p in s["pain_points"]:
            c.execute("""INSERT INTO pain_points (document_id, survey_response_id, source_ref, category,
                                                  mentioned_month, quote, extraction_model, prompt_version)
                         VALUES (%s, %s, %s, %s, %s, %s, 'gold', 'gold')""",
                      (sdoc, rid, s["response_id"], p["category"], s["mentioned_month"] or "2025-11-01", p["quote"]))
    for n in L["staff_notes"]:
        nid = c.execute("""INSERT INTO staff_notes (noted_on, source_type, content, pii_masked)
                           VALUES (%s, %s, %s, true) RETURNING id""",
                        (n["noted_on"], n["source_type"], n["content"])).fetchone()[0]
        for p in n["pain_points"]:
            c.execute("""INSERT INTO pain_points (staff_note_id, category, mentioned_month, quote, extraction_model,
                                                  prompt_version) VALUES (%s, %s, %s, %s, 'gold', 'gold')""",
                      (nid, p["category"], n["noted_on"][:8] + "01", p["quote"]))
    return acts


@pytest.fixture(scope="module")
def conn(db_url):
    L, _ = load()
    with psycopg.connect(db_url, autocommit=True) as c:
        c.execute("TRUNCATE organizations, documents, staff_notes RESTART IDENTITY CASCADE")
        seed(c, L)
        yield c


# ── trend_overview ──
def test_trend_org_counts_and_pages_match_expected_stats(conn):
    _, E = load()
    t = trend_overview(conn, PERIODS)
    by = {r["code"]: r["by_period"] for r in t["topics"]}
    for label, key in EXPECTED_KEYS.items():
        exp = E[key]
        for code, vals in exp.items():
            assert by[code][label]["orgs"] == vals["orgs"], (label, code)
            assert by[code][label]["pages"] == vals["pages"], (label, code)
        for code in set(by) - set(exp):           # expected_stats 에 없는 분야는 0 이어야 한다
            assert by[code][label]["orgs"] == 0, (label, code)


def test_trend_activity_count_is_flagged_estimate_and_only_printed(conn, capsys):
    _, E = load()
    t = trend_overview(conn, PERIODS, grouping_recall=quality.grouping("v1")["recall"])
    assert t["activities_is_estimate"] is True
    assert t["grouping_recall"] == pytest.approx(0.682)
    assert "68.2%" in t["caution"]
    assert "측정되지 않았습니다" in trend_overview(conn, PERIODS)["caution"]
    with capsys.disabled():
        for label, key in EXPECTED_KEYS.items():
            for code, vals in E[key].items():
                got = next(r for r in t["topics"] if r["code"] == code)["by_period"][label]["activities"]
                print(f"  [값만 출력] {label} {code}: 활동 수 {got} (기대 distinct {vals['distinct_activities']}, "
                      f"페이지 {vals['pages']})")


def test_trend_evidence_has_doc_and_page(conn):
    t = trend_overview(conn, PERIODS)
    ai = next(r for r in t["topics"] if r["code"] == "ai")["by_period"]["h2"]
    assert len(ai["evidence"]) == ai["pages"]
    assert all(i["doc"].startswith("club_union/") and i["page"] >= 1 for i in ai["evidence"])


# ── pain_point_stats ──
def test_pain_totals_and_sources_match_expected_stats(conn):
    _, E = load()
    p = pain_point_stats(conn)
    assert {c["category"]: c["count"] for c in p["categories"]} == E["pain_points_total"]
    assert p["total"] == sum(E["pain_points_total"].values())
    for src, key in SRC_KEYS.items():
        got = {c["category"]: c["by_source"][src] for c in p["categories"] if c["by_source"][src]}
        assert got == E["pain_points_by_source"][key], src


def test_pain_representative_quotes(conn):
    p = pain_point_stats(conn)
    for c in p["categories"]:
        assert len(c["quotes"]) == min(2, c["count"])
        assert len({q["quote"] for q in c["quotes"]}) == len(c["quotes"])
        for q in c["quotes"]:
            assert q["quote"] and (q["doc"] or q["where"])      # 출처가 있다
    people = next(c for c in p["categories"] if c["category"] == "people")
    assert len({q["source"] for q in people["quotes"]}) == 2     # 출처가 다양한 것을 먼저 고른다


def test_pain_period_filter(conn):
    p = pain_point_stats(conn, "2026-03", "2026-06")
    assert 0 < p["total"] < pain_point_stats(conn)["total"]
    assert all(q["month"] >= "2026-03" and q["month"] <= "2026-06" for c in p["categories"] for q in c["all"])


# ── startup_watchlist ──
def test_watchlist_matches_expected_stats(conn):
    _, E = load()
    w = startup_watchlist(conn)
    assert {x["org"]: x["signal_types"] for x in w} == {k: sorted(v["signal_types"])
                                                         for k, v in E["startup_watchlist"].items()}
    for x in w:
        got = {(s["type"], s["month"], s["doc"], s["page"]) for s in x["signals"]}
        exp = {(s["type"], s["month"], s["doc"], s.get("page_no")) for s in E["startup_watchlist"][x["org"]]["signals"]}
        assert got == exp, x["org"]
        assert all(s["quote"] for s in x["signals"])


# ── LABEL_CHANGES.md 반영 ──
def test_label_changes_are_reflected(conn):
    L, E = load()
    # business_entity 정의 확정: 서류 준비, 대표자 결정은 포함 (growup 2026-11 p1 과 11-18 회의), 멘토가 필요하다는 언급은 제외
    be = [s for x in startup_watchlist(conn) for s in x["signals"] if s["type"] == "business_entity"]
    assert {(s["doc"], s["page"]) for s in be} == {("club_union/activity_reports/growup_2026-11.pdf", 1),
                                                   ("club_union/meeting_minutes/growup_2026-11-18.pdf", None)}
    assert not any("neuron" in s["doc"] for s in be)
    assert "business_entity" in next(x for x in startup_watchlist(conn) if "그로우업" in x["org"])["signal_types"]
    pains = pain_point_stats(conn)
    cats = {c["category"]: c for c in pains["categories"]}
    assert "tech" not in cats                                           # lockpick 서버 구축 조언: tech -> mentoring
    assert any("서버" in q["quote"] and "조언" in q["quote"] for q in cats["mentoring"]["all"])
    assert any("개발 직군 지원자는 없음" in q["quote"] for q in cats["people"]["all"])    # growup 09-16: 정답에 추가
    assert cats["admin"]["count"] == E["pain_points_total"]["admin"] == 6                # B06, M08 이 admin 으로
    assert cats["other"]["count"] == 1                                                   # A03, C02, M08 이 other 에서 빠짐


# ── report ──
def add_runs(c, version, label, n=3):
    for i in range(n):
        c.execute("""INSERT INTO llm_runs (call_id, target_table, target_id, prompt_version, model, input_hash, status,
                                           run_label)
                     VALUES (gen_random_uuid(), 'activities', %s, %s, 'gemini-test', 'h', 'ok', %s)""",
                  (1000 + i, version, label))


@pytest.fixture
def runs(conn):
    conn.execute("DELETE FROM llm_runs")
    yield
    conn.execute("DELETE FROM llm_runs")


def test_report_is_one_self_contained_html(conn, runs):
    add_runs(conn, "v1", "restore:v1-test-r3")
    doc, data = report.build_html(conn, report.parse_periods(report.DEFAULT_PERIODS),
                                  labels_path=FAKE / "eval" / "labels.json")
    assert doc.startswith("<!doctype html>")
    assert not re.search(r"<(script|link|img)|https?://|src=|@import", doc)       # 외부 파일 없음
    assert "해석: 프롬프트 v1, gemini-test, 실행 v1-test-r3" in doc                 # restore: 접두어는 원래 실행 이름으로
    assert "92.1%" in doc and "68.2%" in doc and "추정치" in doc
    assert doc.count("<h2>") == 3
    assert "club_union/activity_reports/growup_2026-09.pdf" in doc                   # 근거 문서
    assert doc.count("검수 전</span>") >= sum(len(x["signals"]) for x in data["watch"])   # 신호마다 검수 전 표시
    top5 = [c["category"] for c in data["pain"]["categories"][:5]]
    assert len(top5) == 5 and top5[0] == "people"


def test_report_does_not_print_accuracy_for_mixed_versions(conn, runs):
    add_runs(conn, "v1", "a", 2)
    add_runs(conn, "v2", "b", 1)
    doc, _ = report.build_html(conn, report.parse_periods(report.DEFAULT_PERIODS))
    assert "섞여 있어 정확도를 싣지 않습니다" in doc
    assert "92.1%" not in doc and "68.2%" not in doc and "71.2%" not in doc


def test_signals_not_in_labels_go_to_a_separate_check_list(conn, runs):
    add_runs(conn, "v1", "a")
    labels = FAKE / "eval" / "labels.json"
    aid = conn.execute("""SELECT a.id FROM activities a WHERE NOT EXISTS
                          (SELECT 1 FROM startup_signals s WHERE s.activity_id = a.id) ORDER BY a.id LIMIT 1""").fetchone()[0]
    conn.execute("""INSERT INTO startup_signals (org_id, activity_id, signal_type, signal_month, evidence_quote,
                                                 extraction_model, prompt_version)
                    SELECT org_id, id, 'launch', activity_month, evidence_quote, 'x', 'x' FROM activities WHERE id = %s""",
                 (aid,))
    try:
        doc, data = report.build_html(conn, report.parse_periods(report.DEFAULT_PERIODS), labels_path=labels)
        assert len(data["flagged"]) == 1 and data["flagged"][0]["type"] == "launch"
        assert all(s["quote"] != data["flagged"][0]["quote"] for x in data["watch"] for s in x["signals"])
        assert "별도 확인 목록" in doc
        assert "오탐 가능성" in report.render_flagged(data["flagged"], labels)
        doc2, data2 = report.build_html(conn, report.parse_periods(report.DEFAULT_PERIODS))   # 정답 없이는 그대로 싣는다
        assert data2["flagged"] == [] and any(s["quote"] == data["flagged"][0]["quote"]
                                              for x in data2["watch"] for s in x["signals"])
    finally:
        conn.execute("DELETE FROM startup_signals WHERE extraction_model = 'x'")


def test_gold_seed_has_no_flagged_signals(conn, runs):
    add_runs(conn, "v1", "a")
    _, data = report.build_html(conn, report.parse_periods(report.DEFAULT_PERIODS),
                                labels_path=FAKE / "eval" / "labels.json")
    assert data["flagged"] == []
