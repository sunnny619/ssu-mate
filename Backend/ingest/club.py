"""동아리 문서 적재: 활동보고서 → activities, 회의록 → meetings.

파서가 읽은 칸만 채운다. LLM 칸(activity_type, title, evidence_quote, extraction_model,
prompt_version, extracted_at, structured_at)은 NULL 로 둔다 (04 의 '모두 채우거나 모두 비우거나' 제약).
"""
from .masking import mask_text

SECTION_COLS = {"보고안건": "agenda_report", "단위보고": "agenda_unit",
                "논의안건": "agenda_discussion", "기타안건": "agenda_other"}


def pii_names(doc_type, records) -> list:
    """마스킹용 이름 목록. 회의록만 파서가 준다 (참석자, 작성자). DB에는 저장하지 않는다."""
    if doc_type != "meeting_minutes":
        return []
    return sorted({n for r in records for n in r.get("_pii", {}).get("names", [])})


def report_month_from(doc_type, records):
    """manifest 에 보고 월이 없을 때: 첫 레코드의 년월 (activity_ym / meeting_ym = 'YYYYMM')."""
    key = "activity_ym" if doc_type == "activity_report" else "meeting_ym"
    for r in records:
        ym = r.get(key)
        if ym:
            return f"{ym[:4]}-{ym[4:6]}-01"
    return None


def raw_text(doc_type, records, names) -> str | None:
    if doc_type == "activity_report":
        parts = [f"[{r['page_no']}페이지] {r.get('activity_body') or ''}" for r in records]
    else:
        parts = [(r.get("agenda_body") or "") + ("\n[일정공유]\n" + r["schedule_body"] if r.get("schedule_body") else "")
                 for r in records]
    text = "\n\n".join(p for p in parts if p.strip())
    return mask_text(text, names) if text else None


def write_activities(conn, doc_id, org_id, records) -> int:
    # 활동보고서는 파서가 이름 목록을 주지 않는다: 본문 속 이름은 패턴 외에는 못 가린다 (masking.py 한계)
    for i, r in enumerate(records):
        conn.execute(
            """INSERT INTO activities (document_id, org_id, activity_month, activity_date, activity_end_date,
                                       location, participant_count, participant_raw, body, source_page, item_index)
               VALUES (%s, %s, date_trunc('month', %s::date)::date, %s, %s, %s, %s, %s, %s, %s, %s)""",
            (doc_id, org_id, r["activity_date"], r["activity_date"], r["activity_end_date"],
             mask_text(r.get("location")), r.get("participant_count"), r.get("participant_raw"),
             mask_text(r["activity_body"]), r["page_no"], i))
    return len(records)


def write_meetings(conn, doc_id, org_id, records, names) -> int:
    for r in records:
        sec = r.get("agenda_sections") or {}
        cols = {col: mask_text(sec.get(key), names) for key, col in SECTION_COLS.items()}
        conn.execute(
            """INSERT INTO meetings (document_id, org_id, meeting_date, session_no, location, attendee_count,
                                     agenda_report, agenda_unit, agenda_discussion, agenda_other, schedule_body)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
            (doc_id, org_id, r["meeting_date"], r.get("session_no"), mask_text(r.get("location"), names),
             r["attendee_count"], cols["agenda_report"], cols["agenda_unit"], cols["agenda_discussion"],
             cols["agenda_other"], mask_text(r.get("schedule_body"), names)))
    return len(records)
