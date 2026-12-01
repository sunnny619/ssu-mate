"""trend_overview(기간들): 분야별 활동 동아리 수(주 지표)와 활동 수(보조, 추정)."""
from datetime import date

from . import quality


def month_start(ym: str) -> date:
    y, m = ym.split("-")
    return date(int(y), int(m), 1)


def trend_overview(conn, periods, grouping_recall=None) -> dict:
    """periods: [(라벨, 'YYYY-MM', 'YYYY-MM'), ...] (끝 달 포함).

    주 지표 orgs: 그 분야 활동이 있는 동아리 수 (count DISTINCT org_id).
    보조 지표 activities: 프로젝트 묶음 하나 또는 묶이지 않은 활동 하나를 1로 센 수. 추정치. pages 는 참고용 페이지 수.
    LLM 구조화가 끝난(structured_at) 현재 문서의 활동만. 근거는 (동아리, 문서, 페이지, 제목).
    grouping_recall: 지금 해석 버전의 묶기 재현율 (quality.grouping). 결과에 그대로 싣는다.
    """
    topics = conn.execute("SELECT id, code, name FROM topics ORDER BY id").fetchall()
    out = {"periods": [p[0] for p in periods], "topics": [], "activities_is_estimate": True,
           "grouping_recall": grouping_recall, "caution": quality.caution(grouping_recall)}
    per = {}
    for label, start, end in periods:
        s, e = month_start(start), month_start(end)
        counts = {r[0]: r[1:] for r in conn.execute("""
            SELECT t.code, count(DISTINCT a.org_id), count(DISTINCT coalesce('p' || a.project_id, 'a' || a.id)),
                   count(a.id)
            FROM topics t
            LEFT JOIN activity_topics x ON x.topic_id = t.id
            LEFT JOIN current_activities a ON a.id = x.activity_id AND a.structured_at IS NOT NULL
                                           AND a.activity_month BETWEEN %s AND %s
            GROUP BY t.id""", (s, e))}
        ev = {}
        for code, org, fp, page, title, month, pid in conn.execute("""
            SELECT t.code, o.name, d.file_path, a.source_page, a.title, a.activity_month, a.project_id
            FROM current_activities a
            JOIN activity_topics x ON x.activity_id = a.id JOIN topics t ON t.id = x.topic_id
            JOIN documents d ON d.id = a.document_id JOIN organizations o ON o.id = a.org_id
            WHERE a.structured_at IS NOT NULL AND a.activity_month BETWEEN %s AND %s
            ORDER BY t.id, o.name, a.activity_month, a.id""", (s, e)):
            ev.setdefault(code, []).append({"org": org, "doc": fp, "page": page, "title": title,
                                            "month": month.strftime("%Y-%m"), "project_id": pid})
        per[label] = (counts, ev)
    for _, code, name in topics:
        row = {"code": code, "name": name, "by_period": {}}
        for label, _, _ in periods:
            counts, ev = per[label]
            orgs, acts, pages = counts.get(code, (0, 0, 0))
            items = ev.get(code, [])
            row["by_period"][label] = {"orgs": orgs, "org_names": sorted({i["org"] for i in items}),
                                       "activities": acts, "pages": pages, "evidence": items}
        out["topics"].append(row)
    return out
