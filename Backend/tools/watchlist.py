"""startup_watchlist(): 창업 신호가 있는 동아리별 신호 종류, 월, 근거 문장, 문서, 페이지."""

SIGNAL_NAMES = {"launch": "서비스 출시", "real_users": "실사용자 확보", "revenue_model": "수익 모델",
                "startup_competition": "창업 대회", "business_entity": "사업자 등록"}


def startup_watchlist(conn) -> list:
    rows = conn.execute("""
        SELECT o.name, s.signal_type, s.signal_month, s.evidence_quote, d.file_path, a.source_page, 'activity', s.review_status
        FROM startup_signals s
        JOIN current_activities a ON a.id = s.activity_id AND a.structured_at IS NOT NULL
        JOIN documents d ON d.id = a.document_id JOIN organizations o ON o.id = s.org_id
        WHERE s.review_status <> 'rejected'
        UNION ALL
        SELECT o.name, s.signal_type, s.signal_month, s.evidence_quote, d.file_path, NULL, 'meeting', s.review_status
        FROM startup_signals s
        JOIN current_meetings m ON m.id = s.meeting_id
        JOIN documents d ON d.id = m.document_id JOIN organizations o ON o.id = s.org_id
        WHERE s.review_status <> 'rejected'
        ORDER BY 1, 3, 2, 4""").fetchall()
    by = {}
    for org, typ, month, quote, fp, page, kind, review in rows:
        by.setdefault(org, []).append({"type": typ, "month": month.strftime("%Y-%m"), "quote": quote, "doc": fp,
                                       "page": page, "kind": kind, "review_status": review})
    out = [{"org": org, "signal_types": sorted({s["type"] for s in sigs}), "signals": sigs} for org, sigs in by.items()]
    out.sort(key=lambda x: (-len(x["signal_types"]), x["org"]))
    return out
