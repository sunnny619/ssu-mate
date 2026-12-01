"""파서 회귀 테스트 (가상 데이터 픽스처)

    cd Backend
    pip install -r requirements.txt pytest
    pytest -q
"""
import logging
from pathlib import Path

import pytest

from parsers import parse, detect_doc_type, internal_doc
from parsers.base import parse_date

logging.getLogger("pdfminer").setLevel(logging.ERROR)
FX = Path(__file__).parent / "fixtures"


def fx(name):
    return str(FX / name)


# ── 동아리 활동보고서 ─────────────────────────────────────────
def test_activity_report_one_record_per_page():
    r = parse(fx("activity_report.pdf"))
    assert r["doc_type"] == "activity_report" and r["failures"] == []
    assert [x["activity_date"] for x in r["records"]] == [
        "2026-10-02", "2026-10-06", "2026-10-13", "2026-10-20", "2026-10-24", "2026-10-27"]
    assert r["records"][0]["participant_count"] == 6
    assert all(x["_meta"]["club_name_raw"] == "딥러닝연구회 뉴런" for x in r["records"])


def test_activity_body_spilling_to_next_page_is_joined():
    r = parse(fx("activity_long_body.pdf"))
    assert r["failures"] == []
    assert len(r["records"]) == 3
    assert "9월 30일" in r["records"][0]["activity_body"]


def test_scanned_report_fails_cleanly():
    r = parse(fx("activity_scanned.pdf"), doc_type="activity_report")
    assert r["records"] == [] and r["failures"]


def test_cross_year_period():
    assert parse_date("2025년 12월 29일 ~ 1월 3일")[:2] == ("2025-12-29", "2026-01-03")


# ── 동아리 회의록 ────────────────────────────────────────────
def test_minutes_with_club_name_in_title():
    rec = parse(fx("minutes_named.pdf"))["records"][0]
    assert rec["meeting_date"] == "2026-10-24" and rec["session_no"] == 6
    assert rec["attendee_count"] == 8
    assert rec["_meta"]["club_name_raw"] == "딥러닝연구회 뉴런"
    assert rec["agenda_sections"]["논의안건"].startswith("교내 창업경진대회 출전 결정")
    assert "author" not in rec and rec["_pii"]["names"]          # 이름은 저장 칸에 없다


def test_minutes_with_placeholder_title_has_no_club_name():
    rec = parse(fx("minutes_placeholder.pdf"))["records"][0]
    assert rec["_meta"]["club_name_raw"] is None                 # → 업로드 맥락으로 동아리 결정
    assert rec["session_no"] == 4 and rec["attendee_count"] == 7


# ── 창업지원단 내부 문서 ─────────────────────────────────────
BOOTCAMP = {
    "name": "캠퍼스 창업 부트캠프", "program_year": 2026,
    "started_on": "2026-03-02", "ended_on": "2026-06-19",
    "budget_krw": 12_000_000, "spent_krw": 11_450_000,
    "actual_participants": 48, "team_count": 14,
    "satisfaction_score": 4.3, "satisfaction_scale": 5.0, "satisfaction_respondents": 41,
}


@pytest.mark.parametrize("name", ["bootcamp_result.hwpx", "bootcamp_result.docx"])
def test_internal_doc_same_result_for_hwpx_and_docx(name):
    r = parse(fx(name))
    assert r["doc_type"] == "result_report" and r["failures"] == []
    rec = r["records"][0]
    got = {k: v["value"] for k, v in rec["program_fields"].items()}
    for k, v in BOOTCAMP.items():
        assert got[k] == v, k
    assert rec["participant_stats"]["grade"] == {"1학년": 8, "2학년": 15, "3학년": 14, "4학년": 11}
    assert [i["text"] for i in rec["improvements"]] == [
        "팀 빌딩 단계에서 개발자 매칭 지원 강화",
        "교육 시간대를 저녁으로 조정 검토 (재학생 수업 시간과 겹친다는 의견 다수)"]
    assert all(c["ok"] for c in rec["checks"]) and rec["missing"] == []
    assert [" > ".join(s["path"]) for s in rec["sections"]][1:4] == [
        "Ⅰ. 사업 개요", "Ⅱ. 추진 내용", "Ⅱ. 추진 내용 > 가. 교육 운영"]


def test_internal_doc_drops_name_tables_and_masks_contacts():
    rec = parse(fx("bootcamp_result.hwpx"))["records"][0]
    assert rec["_meta"]["pii_tables_dropped"] == 1
    flat = str(rec["sections"])
    assert "홍길동" not in flat and "20231234" not in flat
    assert "010-1234-5678" not in flat and "[전화번호]" in flat and "[이메일]" in flat


def test_every_field_has_evidence():
    rec = parse(fx("bootcamp_result.hwpx"))["records"][0]
    for k, f in rec["program_fields"].items():
        assert f["evidence"], k


def test_pdf_result_report():
    rec = parse(fx("mentor_result.pdf"))["records"][0]
    got = {k: v["value"] for k, v in rec["program_fields"].items()}
    assert got["budget_krw"] == 6_000_000 and got["spent_krw"] == 5_640_000
    assert got["actual_participants"] == 42 and got["satisfaction_score"] == 4.5
    assert got["cohort_label"] == "상반기"
    assert len(rec["improvements"]) >= 3
    assert all(c["ok"] for c in rec["checks"])


def test_operation_plan_budget_from_total_row():
    r = parse(fx("club_plan.pdf"))
    assert r["doc_type"] == "operation_plan"
    assert r["records"][0]["program_fields"]["budget_krw"]["value"] == 24_000_000


def test_chunks_carry_section_path_and_repeat_table_header():
    rec = parse(fx("bootcamp_result.hwpx"))["records"][0]
    chunks = internal_doc.to_chunks(rec, max_chars=60)
    assert all(c["section_path"].startswith("2026 캠퍼스 창업 부트캠프 결과보고서") for c in chunks)
    table_chunks = [c for c in chunks if c["content"].startswith("| 사업명")]
    assert len(table_chunks) >= 2                                # 잘게 나눠도 머리글 행이 반복된다


def test_numbered_list_is_not_a_heading():
    state = {"h1": 6, "h2": 0}
    assert internal_doc.heading_level("1. 팀빌딩 시간을 늘릴 것", state) is None
    assert internal_doc.heading_level("7. 향후 계획", state) == (1, "7. 향후 계획")


@pytest.mark.parametrize("text,value", [
    ("12,000천원", 12_000_000), ("1,500만원", 15_000_000), ("6,000,000원", 6_000_000), ("1.2억원", 120_000_000)])
def test_money_units(text, value):
    assert internal_doc.parse_money(text) == value


def test_broken_hwp_file_fails_cleanly(tmp_path):
    p = tmp_path / "broken.hwp"
    p.write_bytes(b"not a hwp file")
    r = parse(str(p), doc_type="result_report")
    assert r["records"] == [] and r["failures"]


# ── 만족도 응답 ──────────────────────────────────────────────
def test_survey_xlsx():
    r = parse(fx("bootcamp_survey.xlsx"))
    assert r["doc_type"] == "survey_result"
    assert r["columns"]["dropped_pii"] == ["이름", "학번"]
    s = r["summary"]["_all"]
    assert s["전반적으로 만족하셨나요? (5점 만점)"] == {"n": 5, "mean": 4.2, "scale": 5.0}
    assert len(r["records"]) == 5 and r["failures"][0]["reason"] == "빈 응답"
    assert "010-9999-0000" not in str(r["records"])
    assert all("이름" not in rec["free_texts"] for rec in r["records"])


# ── 종류 추정 ────────────────────────────────────────────────
@pytest.mark.parametrize("name,kind", [
    ("activity_report.pdf", "activity_report"), ("minutes_named.pdf", "meeting_minutes"),
    ("mentor_result.pdf", "result_report"), ("club_plan.pdf", "operation_plan"),
    ("bootcamp_result.hwpx", "result_report"), ("bootcamp_result.docx", "result_report"),
    ("bootcamp_survey.xlsx", "survey_result")])
def test_detect_doc_type(name, kind):
    assert detect_doc_type(fx(name)) == kind


# ── 목록 항목: ※(주석 표시)와 '끝.'은 항목이 아니다 ─────────────────
# 한글 공문서에서 ※는 주석, '끝.'은 문서 끝 표시. 예전에는 ※ 를 글머리표로 보고 항목으로 넣어
# 결과보고서 꼬리말이 개선사항 마지막 항목으로 들어갔다 (programs.improvements 에 저장됨).
def test_list_items_drops_note_lines():
    assert internal_doc.list_items(["1. 가", "2. 나", "\u203b 세부 일정은 추후 공지"]) == ["가", "나"]


def test_list_items_drops_end_marker():
    assert internal_doc.list_items(["- 가", "끝."]) == ["가"]


def test_note_line_is_not_appended_to_previous_item():
    """※ 줄을 항목에서 빼는 것이지 앞 항목에 이어 붙이는 것이 아니다."""
    assert internal_doc.list_items(["1. 가", "\u203b 참고: 일정 변동 가능", "2. 나"]) == ["가", "나"]


def test_improvements_exclude_note_but_section_keeps_it():
    rec = parse(fx("mentor_result.pdf"))["records"][0]
    texts = [i["text"] for i in rec["improvements"]]
    assert len(texts) == 3 and not any("가상 데이터" in t for t in texts)
    # 검색용 본문(섹션 lines)에는 ※ 줄이 그대로 남는다
    section = next(s for s in rec["sections"] if s["path"] and "개선" in s["path"][-1])
    assert any(ln.startswith("\u203b") and "가상 데이터" in ln for ln in section["lines"])


def test_korean_ordinal_is_only_ga_to_ha():
    """한글 번호는 가.~하. 14자만. 예전 [가-하] 범위는 한글 음절 약 1만 자를 잡아
    PDF 줄바꿈으로 '음. 다음 ...' 처럼 시작하는 이어지는 줄이 새 항목으로 잘렸다."""
    assert internal_doc.list_items(["1. 멘토링을 운영하였", "음. 다음 학기에 확대 예정"]) == [
        "멘토링을 운영하였 음. 다음 학기에 확대 예정"]
    assert internal_doc.list_items(["가. 첫째", "나. 둘째", "하) 마지막"]) == ["첫째", "둘째", "마지막"]
