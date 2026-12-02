"""GET /api/stats: 홈, 마이페이지가 쓰는 실제 데이터 요약 (읽기 전용 SQL 만, 파일 경로는 파일명만).

숫자는 모두 SQL 로 센다. 문서 원문(raw_text) 은 내보내지 않는다.
"""
from .fixed import SUGGESTIONS
from .format import basename

DOC_TYPE_NAMES = {"operation_plan": "운영계획서", "result_report": "결과보고서", "survey_result": "만족도 조사", "business_plan": "사업계획서"}
INTERNAL_TYPES = tuple(DOC_TYPE_NAMES)
BRIEF_MONTHS = 2          # 최근 몇 달의 새 문서를 브리핑으로
BRIEF_LIMIT = 8


def _ym(d):
    return f"{d:%Y-%m}" if d else None


def _assets(conn):
    out = []
    rows = conn.execute("""
        SELECT d.id, d.doc_type, d.title, d.file_path, p.name, p.program_year, p.actual_participants, p.team_count,
               p.satisfaction_score, p.satisfaction_scale
        FROM documents d LEFT JOIN program_documents pd ON pd.document_id = d.id LEFT JOIN programs p ON p.id = pd.program_id
        WHERE d.is_current AND d.pii_masked AND d.doc_type = ANY(%s)
        ORDER BY p.program_year DESC NULLS LAST, p.name NULLS LAST, d.doc_type, d.id""", (list(INTERNAL_TYPES),)).fetchall()
    survey_n = conn.execute("SELECT count(*) FROM survey_responses").fetchone()[0]
    for did, dtype, title, path, program, year, participants, teams, score, scale in rows:
        facts = []
        if dtype == "survey_result" and not program:                      # 사업에 연결되지 않은 만족도 응답 파일
            out.append({"id": f"doc{did}", "type": DOC_TYPE_NAMES[dtype], "year": year, "event": "만족도 조사 응답", "file": basename(path),
                        "gist": f"응답 {survey_n}건"})
            continue
        if participants:
            facts.append(f"참여 {participants}명")
        if teams:
            facts.append(f"{teams}팀")
        if score is not None and scale:
            facts.append(f"만족도 {score}/{scale}")
        out.append({"id": f"doc{did}", "type": DOC_TYPE_NAMES.get(dtype, dtype), "year": year, "event": program or title or basename(path),
                    "file": basename(path), "gist": ", ".join(facts)})
    return out


def _briefs(conn):
    """최근 BRIEF_MONTHS 개월에 새로 들어온 활동보고서, 회의록을 동아리별로. from, to 는 그 달 전후의 누적 문서 수."""
    months = [r[0] for r in conn.execute("""SELECT DISTINCT report_month FROM documents WHERE is_current AND pii_masked AND org_id IS NOT NULL
                                           AND doc_type IN ('activity_report', 'meeting_minutes') AND report_month IS NOT NULL
                                           ORDER BY 1 DESC LIMIT %s""", (BRIEF_MONTHS,))]
    out = []
    for m in months:
        for org, reports, meetings, before in conn.execute("""
                SELECT o.name,
                       count(*) FILTER (WHERE d.doc_type = 'activity_report' AND d.report_month = %(m)s),
                       count(*) FILTER (WHERE d.doc_type = 'meeting_minutes' AND d.report_month = %(m)s),
                       count(*) FILTER (WHERE d.report_month < %(m)s)
                FROM documents d JOIN organizations o ON o.id = d.org_id
                WHERE d.is_current AND d.pii_masked AND d.doc_type IN ('activity_report', 'meeting_minutes') AND d.report_month <= %(m)s
                GROUP BY o.name ORDER BY o.name""", {"m": m}):
            added = reports + meetings
            if not added:
                continue
            parts = ([f"활동보고서 {reports}건"] if reports else []) + ([f"회의록 {meetings}건"] if meetings else [])
            out.append({"club": org, "month": _ym(m), "what": f"{m.month}월 {', '.join(parts)}이 추가되었습니다", "from": before, "to": before + added})
    return out[:BRIEF_LIMIT]


def stats(conn) -> dict:
    clubs = conn.execute("SELECT count(*) FROM organizations WHERE is_active").fetchone()[0]
    docs = conn.execute("SELECT count(*) FROM documents WHERE is_current AND pii_masked").fetchone()[0]
    months = [_ym(r[0]) for r in conn.execute("""SELECT m FROM (SELECT activity_month AS m FROM current_activities
                                                 UNION SELECT meeting_month FROM current_meetings) x WHERE m IS NOT NULL ORDER BY 1""")]
    assets = _assets(conn)
    return {"club_count": clubs, "document_count": docs, "internal_document_count": len(assets),
            "data_range": {"first": months[0] if months else None, "last": months[-1] if months else None}, "months": months,
            "suggestions": [dict(s) for s in SUGGESTIONS], "assets": assets, "briefs": _briefs(conn)}
