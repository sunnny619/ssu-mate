"""pain_point_stats(기간): 분류별 건수, 출처별 건수, 분류마다 대표 원문 2개."""
from .trend import month_start

SOURCES = ("meeting", "survey", "note")
SOURCE_NAMES = {"meeting": "회의록", "survey": "만족도", "note": "메모"}

_BASE = """
    FROM pain_points p
    LEFT JOIN current_meetings m ON m.id = p.meeting_id
    LEFT JOIN documents d ON d.id = p.document_id
    LEFT JOIN staff_notes n ON n.id = p.staff_note_id
    LEFT JOIN organizations o ON o.id = coalesce(p.org_id, n.org_id)
    WHERE p.review_status <> 'rejected'
      AND (p.document_id IS NULL OR d.is_current)
      AND (p.meeting_id IS NULL OR m.id IS NOT NULL)
      AND p.mentioned_month BETWEEN %(s)s AND %(e)s"""
_SRC = """CASE WHEN p.meeting_id IS NOT NULL THEN 'meeting' WHEN p.survey_response_id IS NOT NULL THEN 'survey'
              ELSE 'note' END"""


def _ref(src, doc, ref, meeting_date, noted_on, note_type):
    if src == "meeting":
        return {"doc": doc, "page": None, "where": f"회의 {meeting_date}"}
    if src == "survey":
        return {"doc": doc, "page": None, "where": f"응답 {ref}"}
    return {"doc": None, "page": None, "where": f"담당자 메모 {noted_on} ({note_type})"}


def pain_point_stats(conn, start: str | None = None, end: str | None = None, per_category_quotes=2) -> dict:
    """start, end: 'YYYY-MM' (둘 다 포함, 없으면 전체). 거부(rejected)된 것은 뺀다."""
    prm = {"s": month_start(start) if start else "0001-01-01", "e": month_start(end) if end else "9999-12-01"}
    total = conn.execute("SELECT count(*) " + _BASE, prm).fetchone()[0]
    cats = {}
    for cat, n, orgs in conn.execute(f"SELECT p.category, count(*), count(DISTINCT coalesce(p.org_id, n.org_id)) {_BASE} "
                                     "GROUP BY p.category ORDER BY count(*) DESC, p.category", prm):
        cats[cat] = {"category": cat, "count": n, "orgs": orgs, "by_source": {s: 0 for s in SOURCES}, "quotes": [],
                     "all": []}
    for cat, src, n in conn.execute(f"SELECT p.category, {_SRC}, count(*) {_BASE} GROUP BY 1, 2", prm):
        cats[cat]["by_source"][src] = n
    by_source = {s: 0 for s in SOURCES}
    for c in cats.values():
        for s, n in c["by_source"].items():
            by_source[s] += n
    rows = conn.execute(f"""
        SELECT p.category, {_SRC} AS src, p.quote, p.mentioned_month, d.file_path, p.source_ref, m.meeting_date,
               n.noted_on, n.source_type, coalesce(o.name, '')
        {_BASE} ORDER BY p.category, p.mentioned_month, p.id""", prm).fetchall()
    seen_src = {}
    for cat, src, quote, month, fp, ref, md, nd, nt, org in rows:
        item = {"quote": quote, "month": month.strftime("%Y-%m"), "source": src, "org": org,
                **_ref(src, fp, ref, md, nd, nt)}
        item["rank_in_source"] = seen_src.get((cat, src), 0)
        seen_src[(cat, src)] = item["rank_in_source"] + 1
        cats[cat]["all"].append(item)
    for c in cats.values():            # 대표 원문: 출처가 다양하도록 출처마다 하나씩 먼저, 그다음 이른 달 순
        pick = sorted(c["all"], key=lambda i: (i["rank_in_source"], SOURCES.index(i["source"]), i["month"]))
        c["quotes"] = pick[:per_category_quotes]
    return {"start": start, "end": end, "total": total, "by_source": by_source,
            "categories": list(cats.values())}
