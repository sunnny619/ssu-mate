"""DB -> Frontend 의 Club 타입(src/types/ssu-mate.ts)과 같은 모양의 dict. 숫자와 목록은 SQL 과 규칙으로만 만든다 (LLM 없음).

"최근" 의 기준은 오늘이 아니라 데이터의 마지막 달(구조화된 현재 문서의 가장 늦은 activity_month)이다.
이름, 전화번호는 DB 에 없다 (원칙 5). head 는 organizations.contact_email 만, 없으면 None. members 는 내보내지 않는다.
LLM 이 만든 값(분야, 신호, 애로사항)은 검수 전이라 connectionReasons 에 그렇게 적는다.
"""
from collections import Counter
from datetime import date

ACTIVITY_MONTHS = 12            # activity: 최근 12개월 월별 활동 기록 수
FIELD_MONTHS = 6                # tags, fields: 최근 6개월 분야 빈도
RUNNING_MONTHS = 2              # running: 최근 2개월에 기록 있는 club_projects
RECENT_MONTHS = 3               # connection 에서 보는 최근 활동량
TALKING_MAX = 3
TAGS_MAX = 6
FLOW_MAX = 6

# connection 규칙: 창업 신호 종류 수와 최근 3개월 활동 기록 수
HIGH_SIGNAL_TYPES, HIGH_RECENT = 3, 4         # 둘 다 만족하면 높음 (근거 많음)
MID_SIGNAL_TYPES, MID_RECENT = 1, 4           # 하나라도 만족하면 보통, 아니면 낮음 (근거 적음)

SIGNAL_NAMES = {"launch": "서비스 출시", "real_users": "실사용자 확보", "revenue_model": "수익 모델",
                "startup_competition": "창업 대회", "business_entity": "사업자 등록"}
PAIN_NAMES = {"people": "인력", "space": "공간", "funding": "지원금", "mentoring": "멘토링", "tech": "기술",
              "promotion": "홍보", "admin": "행정", "other": "기타"}
# 애로사항 분류 -> 사업 유형 대응표 [제안]. 담당자가 정한 것이 아니라 출발점 제안이다.
RECOMMENDED = {
    "people": "팀빌딩, 인력 매칭 프로그램",
    "space": "공간 지원 사업",
    "funding": "활동비, 시제품 제작 지원",
    "mentoring": "전문가 멘토링",
    "tech": "장비, 개발 환경 지원",
    "promotion": "홍보, 성과 공유 프로그램",
    "admin": "행정 절차 안내, 컨설팅",
}
RECOMMENDED_MAX = 2
PROPOSAL = "[제안] "
DIVISIONS = {"교양분과", "연대사업분과", "연행예술분과", "종교분과", "창작전시분과", "체육분과", "학술분과"}


def add_months(d: date, n: int) -> date:
    i = d.year * 12 + d.month - 1 + n
    return date(i // 12, i % 12 + 1, 1)


def ym(d: date) -> str:
    return f"{d:%Y.%m}"


def data_end_month(conn):
    return conn.execute("SELECT max(activity_month) FROM current_activities WHERE structured_at IS NOT NULL").fetchone()[0]


def classify_connection(signal_types: int, recent: int) -> str:
    if signal_types >= HIGH_SIGNAL_TYPES and recent >= HIGH_RECENT:
        return "높음"
    if signal_types >= MID_SIGNAL_TYPES or recent >= MID_RECENT:
        return "보통"
    return "낮음"


def club_profiles(conn) -> list[dict]:
    end = data_end_month(conn)
    if end is None:
        return []
    months = [add_months(end, -k) for k in range(ACTIVITY_MONTHS - 1, -1, -1)]
    orgs = conn.execute("""
        SELECT id, name, division, intro, contact_email FROM organizations
        WHERE org_type = 'club' AND is_active ORDER BY id""").fetchall()
    return [p for p in (_profile(conn, o, end, months) for o in orgs) if p is not None]


def _profile(conn, org, end, months):
    org_id, name, division, intro, email = org
    acts = conn.execute("""
        SELECT a.id, a.activity_month, a.title, a.project_id, d.file_path, a.source_page, d.id
        FROM current_activities a JOIN documents d ON d.id = a.document_id
        WHERE a.org_id = %s AND a.structured_at IS NOT NULL ORDER BY a.activity_month, a.id""", (org_id,)).fetchall()
    meetings = conn.execute("""
        SELECT m.id, m.meeting_date, m.session_no, m.agenda_discussion, m.agenda_report, d.file_path, d.id
        FROM current_meetings m JOIN documents d ON d.id = m.document_id
        WHERE m.org_id = %s ORDER BY m.meeting_date DESC, m.id DESC""", (org_id,)).fetchall()
    if not acts and not meetings:
        return None

    # activity: 최근 12개월 월별 활동 기록(페이지) 수
    per_month = Counter(a[1] for a in acts)
    activity = [per_month.get(m, 0) for m in months]
    since = lambda n: add_months(end, -(n - 1))          # noqa: E731  (end 를 포함해 n개월)

    # tags, fields: 최근 6개월 분야 빈도순 (한글 이름)
    topics = conn.execute("""
        SELECT t.name, count(*) FROM current_activities a
        JOIN activity_topics x ON x.activity_id = a.id JOIN topics t ON t.id = x.topic_id
        WHERE a.org_id = %s AND a.structured_at IS NOT NULL AND a.activity_month >= %s
        GROUP BY t.id, t.name ORDER BY count(*) DESC, t.id""", (org_id, since(FIELD_MONTHS))).fetchall()
    fields = [n for n, _ in topics][:TAGS_MAX]

    # running: 최근 2개월에 기록 있는 club_projects 제목
    running = [r[0] for r in conn.execute("""
        SELECT p.title FROM club_projects p JOIN current_activities a ON a.project_id = p.id
        WHERE p.org_id = %s AND a.activity_month >= %s
        GROUP BY p.id, p.title ORDER BY max(a.activity_month) DESC, p.id""", (org_id, since(RUNNING_MONTHS)))]

    # talking: 최근 회의의 애로사항 인용, 모자라면 논의안건 줄
    talking = []
    for q, in conn.execute("""
            SELECT p.quote FROM pain_points p JOIN current_meetings m ON m.id = p.meeting_id
            WHERE p.org_id = %s AND p.review_status <> 'rejected'
            ORDER BY m.meeting_date DESC, p.id""", (org_id,)):
        if q not in talking:
            talking.append(q)
    for m in meetings:
        for line in (m[3] or "").splitlines():
            line = line.strip().lstrip("-*• ").strip()
            if line and line not in talking:
                talking.append(line)
    talking = talking[:TALKING_MAX]

    # activityFlow: 월별 활동 제목 이어 붙이기 (LLM 없음). 최근 FLOW_MAX 개월
    by_month = {}
    for a in acts:
        by_month.setdefault(a[1], [])
        if a[2] not in by_month[a[1]]:
            by_month[a[1]].append(a[2])
    flow = [{"month": f"{m.month}월", "text": ", ".join(by_month[m][:3])} for m in sorted(by_month)[-FLOW_MAX:]]

    signals = conn.execute("""
        SELECT s.signal_type, s.activity_id, s.meeting_id FROM startup_signals s
        LEFT JOIN current_activities a ON a.id = s.activity_id
        LEFT JOIN current_meetings m ON m.id = s.meeting_id
        WHERE s.org_id = %s AND s.review_status <> 'rejected' AND (a.id IS NOT NULL OR m.id IS NOT NULL)""",
                           (org_id,)).fetchall()
    types = sorted({s[0] for s in signals})
    recent = sum(1 for a in acts if a[1] >= since(RECENT_MONTHS))
    connection = classify_connection(len(types), recent)
    reasons = [f"창업 신호 {len(types)}종" + (f" ({', '.join(SIGNAL_NAMES[t] for t in types)})" if types else ""),
               f"최근 {RECENT_MONTHS}개월 활동 기록 {recent}건",
               "신호는 LLM 해석이며 검수 전"]

    pains = Counter(r[0] for r in conn.execute("""
        SELECT p.category FROM pain_points p JOIN current_meetings m ON m.id = p.meeting_id
        WHERE p.org_id = %s AND p.review_status <> 'rejected'""", (org_id,)))
    recommended = [PROPOSAL + RECOMMENDED[c] for c, _ in sorted(pains.items(), key=lambda kv: (-kv[1], kv[0]))
                   if c in RECOMMENDED][:RECOMMENDED_MAX]

    docs = _docs(conn, org_id, acts, meetings)
    p = {
        "id": f"c{org_id}",
        "name": name,
        "division": division if division in DIVISIONS else "미분류",
        "intro": intro,
        "head": {"email": email} if email else None,
        "activity": activity,
        "activityMonths": [f"{m.month}월" for m in months],
        "running": running,
        "talking": talking,
        "tags": fields,
        "docs": docs,
        "fields": fields,
        "activityFlow": flow,
        "connection": connection,
        "connectionReasons": reasons,
        "recommendedTypes": recommended,
    }
    return p


def _docs(conn, org_id, acts, meetings) -> list[dict]:
    """현재 버전 문서(최신순). aiTags = 그 문서 활동의 분야, aiFinding = 신호, 애로사항 요약 1줄 (규칙으로 만든 문장)."""
    topic_names = {}
    for aid, name in conn.execute("""SELECT x.activity_id, t.name FROM activity_topics x JOIN topics t ON t.id = x.topic_id
                                     JOIN current_activities a ON a.id = x.activity_id WHERE a.org_id = %s
                                     ORDER BY t.id""", (org_id,)):
        topic_names.setdefault(aid, []).append(name)
    act_signals, meet_signals, meet_pains = {}, {}, {}
    for aid, mid, t in conn.execute("""SELECT activity_id, meeting_id, signal_type FROM startup_signals
                                       WHERE org_id = %s AND review_status <> 'rejected'""", (org_id,)):
        (act_signals.setdefault(aid, set()) if aid else meet_signals.setdefault(mid, set())).add(t)
    for mid, c in conn.execute("""SELECT meeting_id, category FROM pain_points
                                  WHERE org_id = %s AND meeting_id IS NOT NULL AND review_status <> 'rejected'""",
                               (org_id,)):
        meet_pains.setdefault(mid, Counter())[c] += 1

    def finding(signals, pains):
        parts = []
        if signals:
            parts.append("창업 신호: " + ", ".join(SIGNAL_NAMES[t] for t in sorted(signals)))
        if pains:
            parts.append("애로사항: " + ", ".join(f"{PAIN_NAMES[c]} {n}건" for c, n in sorted(pains.items())))
        return " / ".join(parts) or None

    by_doc = {}
    for aid, month, title, _, fp, page, did in acts:
        d = by_doc.setdefault(did, {"month": month, "file": fp, "titles": [], "tags": [], "signals": set()})
        if title not in d["titles"]:
            d["titles"].append(title)
        for t in topic_names.get(aid, []):
            if t not in d["tags"]:
                d["tags"].append(t)
        d["signals"] |= act_signals.get(aid, set())
    docs = []
    for did, d in by_doc.items():
        item = {"type": "활동보고서", "date": ym(d["month"]),
                "title": f"{d['month'].year}년 {d['month'].month}월 활동보고서 - " + ", ".join(d["titles"][:2]),
                "file": d["file"], "_sort": d["month"]}
        if d["tags"]:
            item["aiTags"] = d["tags"]
        f = finding(d["signals"], None)
        if f:
            item["aiFinding"] = f
        docs.append(item)
    for mid, mdate, session, disc, report, fp, did in meetings:
        topic = next((ln.strip() for ln in (disc or report or "").splitlines() if ln.strip()), "")
        head = f"{session}차 정기회의" if session else "정기회의"
        item = {"type": "회의록", "date": ym(mdate), "title": f"{head} - {topic[:40]}" if topic else head,
                "file": fp, "_sort": mdate}
        f = finding(meet_signals.get(mid), meet_pains.get(mid))
        if f:
            item["aiFinding"] = f
        docs.append(item)
    docs.sort(key=lambda d: (d["_sort"], d["file"]), reverse=True)
    for d in docs:
        d.pop("_sort")
    return docs
