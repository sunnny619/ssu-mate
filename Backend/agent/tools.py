"""도구 레지스트리. 도구마다 이름, 설명, 인자 스키마, 실행 함수가 있고, 결과의 모든 항목에 출처 id 가 붙는다.

trend_overview, pain_point_stats, startup_watchlist 는 Backend/tools 의 함수를 그대로 부르고 결과를 항목(id, 문장)으로
바꾸기만 한다 (로직 복사 없음). 증감, 순위 같은 숫자는 여기서 코드로 계산해 문장에 넣는다 (LLM 이 계산하지 않게).
search_evidence 는 새로 작성: 활동(제목, 본문), 회의록 안건, 담당자 메모에서 키워드 검색 (임베딩 없음).

출처 id 형식
  act:<활동 id>            활동보고서 1페이지         meet:<회의 id>:<안건 이름>   회의록 안건
  note:<메모 id>           담당자 메모                trend:<분야 코드>:<기간 라벨>, trend:<분야 코드>:change, trend:note
  pain:total, pain:<분류>, pain:<분류>:q<n>           sig:<동아리>, sig:<동아리>:<n>
LLM 에 보내는 텍스트는 마스킹된 DB 값만이다 (pii_masked=false 인 문서와 메모는 검색하지 않는다).
"""
import re
import time
from dataclasses import dataclass, field
from datetime import date

from tools.pain import SOURCE_NAMES, pain_point_stats
from tools.trend import month_start, trend_overview
from tools.watchlist import SIGNAL_NAMES, startup_watchlist

PAIN_NAMES = {"people": "인력", "space": "공간", "funding": "지원금", "mentoring": "멘토링", "tech": "기술",
              "promotion": "홍보", "admin": "행정", "other": "기타"}
MEETING_SECTIONS = (("보고안건", "agenda_report"), ("단위보고", "agenda_unit"), ("논의안건", "agenda_discussion"),
                    ("기타안건", "agenda_other"), ("일정공유", "schedule_body"))
MAX_KEYWORDS = 6
SNIPPET_SENTENCES = 2
SNIPPET_CHARS = 240


@dataclass
class Item:
    id: str
    text: str                       # 근거 문장 (숫자는 도구 출력 그대로)
    org: str = ""
    when: str = ""                  # YYYY-MM 또는 날짜
    refs: list = field(default_factory=list)      # [{"doc": 파일, "page": 페이지 또는 None, "where": 설명}]

    def for_llm(self) -> dict:
        d = {"id": self.id, "text": self.text}
        if self.org:
            d["org"] = self.org
        if self.when:
            d["when"] = self.when
        return d


@dataclass
class ToolResult:
    name: str
    args: dict
    items: list
    seconds: float = 0.0
    error: str | None = None

    def for_llm(self) -> dict:
        if self.error:
            return {"error": self.error}
        return {"items": [i.for_llm() for i in self.items]}


@dataclass
class Tool:
    name: str
    description: str
    schema: dict                    # 인자 JSON 스키마 (type: object)
    fn: object                      # fn(conn, **args) -> list[Item]


# ── 도구 1~3: 기존 함수를 감싸기만 ──
def _t_trend(conn, periods):
    plist = []
    for p in periods:
        label, start, end = str(p["label"]), str(p["start"]), str(p["end"])
        month_start(start), month_start(end)                        # 형식 검사 (잘못되면 ValueError)
        plist.append((label, start, end))
    if not plist:
        raise ValueError("periods 가 비어 있음")
    res = trend_overview(conn, plist)
    items = [Item("trend:note", "활동 수는 같은 프로젝트의 페이지를 하나로 묶은 추정치이고, 주 지표는 분야별 활동 동아리 수이다.")]
    span = {label: (s, e) for label, s, e in plist}
    for row in res["topics"]:
        bp = row["by_period"]
        if all(bp[label]["orgs"] == 0 for label in res["periods"]):
            continue
        for label in res["periods"]:
            b, (s, e) = bp[label], span[label]
            names = ", ".join(b["org_names"])
            refs = [{"doc": x["doc"], "page": x["page"], "where": f"{x['org']} {x['month']}"} for x in b["evidence"]]
            items.append(Item(f"trend:{row['code']}:{label}",
                              f"{row['name']} {label}({s}~{e}): 활동 동아리 {b['orgs']}곳({names}), "
                              f"활동 기록 {b['pages']}건, 활동 수(추정) {b['activities']}", refs=refs))
        first, last = res["periods"][0], res["periods"][-1]
        a, z = bp[first]["orgs"], bp[last]["orgs"]
        items.append(Item(f"trend:{row['code']}:change",
                          f"{row['name']}: 활동 동아리 {first} {a}곳, {last} {z}곳 (변화 {z - a:+d}곳)"))
    return items if len(items) > 1 else []                  # 해당 기간에 활동이 없으면 설명 항목(trend:note)만 남으므로 빈 결과로


def _t_pain(conn, start=None, end=None):
    res = pain_point_stats(conn, start, end)
    if not res["total"]:
        return []                                            # 0건짜리 요약 항목만 남기면 abstain 판단이 흐려진다
    items = [Item("pain:total", f"전체 애로사항 {res['total']}건 (회의록 {res['by_source']['meeting']}건, "
                                f"만족도 {res['by_source']['survey']}건, 메모 {res['by_source']['note']}건)")]
    for rank, c in enumerate(res["categories"], 1):
        src = ", ".join(f"{SOURCE_NAMES[s]} {n}건" for s, n in c["by_source"].items() if n)
        name = PAIN_NAMES.get(c["category"], c["category"])
        items.append(Item(f"pain:{c['category']}", f"{rank}위 {name} {c['count']}건 (출처별: {src}; 동아리가 특정된 건의 "
                                                   f"동아리 수 {c['orgs']}곳)"))
        for n, q in enumerate(c["quotes"], 1):
            items.append(Item(f"pain:{c['category']}:q{n}", q["quote"], org=q["org"], when=q["month"],
                              refs=[{"doc": q["doc"], "page": None, "where": q["where"]}]))
    return items


def _t_watch(conn):
    items = []
    for x in startup_watchlist(conn):
        types = ", ".join(SIGNAL_NAMES[t] for t in x["signal_types"])
        items.append(Item(f"sig:{x['org']}", f"{x['org']}: 창업 신호 {len(x['signal_types'])}종({types}), "
                                             f"신호 {len(x['signals'])}건 (LLM 해석, 검수 전)", org=x["org"]))
        for n, s in enumerate(x["signals"], 1):
            items.append(Item(f"sig:{x['org']}:{n}", f"{SIGNAL_NAMES[s['type']]}: {s['quote']}", org=x["org"],
                              when=s["month"], refs=[{"doc": s["doc"], "page": s["page"], "where": s["month"]}]))
    return items


# ── 도구 4: 새로 작성 ──
def _like(keyword: str) -> str:
    return "%" + keyword.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", text or "") if s.strip()]


def _snippet(texts, keywords) -> tuple[str, int]:
    """키워드가 들어 있는 문장을 앞에서 몇 개 (원문 그대로). → (문장, 맞은 키워드 수)"""
    kws = [k.lower() for k in keywords]
    hit_kw, picked = set(), []
    for text in texts:
        for s in _sentences(text):
            low = s.lower()
            found = [k for k in kws if k in low]
            if found and s not in picked and len(picked) < SNIPPET_SENTENCES:
                picked.append(s)
            hit_kw.update(found)
    return " ".join(picked)[:SNIPPET_CHARS], len(hit_kw)


def _t_search(conn, keywords, start_month=None, end_month=None, limit=8):
    kws = [k.strip() for k in (keywords or []) if isinstance(k, str) and k.strip()][:MAX_KEYWORDS]
    if not kws:
        raise ValueError("keywords 가 비어 있음")
    limit = max(1, min(int(limit or 8), 20))
    lo = month_start(start_month) if start_month else date(1, 1, 1)
    hi = month_start(end_month) if end_month else date(9999, 12, 1)
    pats = [_like(k) for k in kws]
    cands = []                                                                     # (점수, 월, id, Item)
    for aid, org, month, title, body, fp, page in conn.execute("""
            SELECT a.id, o.name, a.activity_month, a.title, a.body, d.file_path, a.source_page
            FROM current_activities a JOIN documents d ON d.id = a.document_id AND d.pii_masked
            JOIN organizations o ON o.id = a.org_id
            WHERE a.activity_month BETWEEN %s AND %s AND (coalesce(a.title, '') ILIKE ANY(%s) OR a.body ILIKE ANY(%s))""",
                                         (lo, hi, pats, pats)):
        text, n = _snippet([title or "", body or ""], kws)
        if n:
            cands.append((n, month, f"act:{aid}", Item(f"act:{aid}", text, org=org, when=f"{month:%Y-%m}",
                                                     refs=[{"doc": fp, "page": page, "where": f"{month:%Y-%m}"}])))
    for row in conn.execute("""
            SELECT m.id, o.name, m.meeting_date, d.file_path, m.agenda_report, m.agenda_unit, m.agenda_discussion,
                   m.agenda_other, m.schedule_body
            FROM current_meetings m JOIN documents d ON d.id = m.document_id AND d.pii_masked
            JOIN organizations o ON o.id = m.org_id WHERE m.meeting_month BETWEEN %s AND %s""", (lo, hi)):
        mid, org, mdate, fp = row[:4]
        for (section, _), text in zip(MEETING_SECTIONS, row[4:]):
            snip, n = _snippet([text or ""], kws)
            if n:
                cands.append((n, mdate, f"meet:{mid}:{section}",
                              Item(f"meet:{mid}:{section}", snip, org=org, when=str(mdate),
                                   refs=[{"doc": fp, "page": None, "where": f"회의 {mdate} {section}"}])))
    for nid, noted_on, stype, content, org in conn.execute("""
            SELECT n.id, n.noted_on, n.source_type, n.content, coalesce(o.name, '')
            FROM staff_notes n LEFT JOIN organizations o ON o.id = n.org_id
            WHERE n.pii_masked AND n.noted_on >= %s AND n.noted_on < %s AND n.content ILIKE ANY(%s)""",
                                                 (lo, _next_month(hi), pats)):
        snip, n = _snippet([content], kws)
        if n:
            cands.append((n, noted_on, f"note:{nid}", Item(f"note:{nid}", snip, org=org, when=str(noted_on),
                                                         refs=[{"doc": None, "page": None,
                                                                "where": f"담당자 메모 {noted_on} ({stype})"}])))
    cands.sort(key=lambda c: (-c[0], -c[1].toordinal(), c[2]))
    return [c[3] for c in cands[:limit]]


def _next_month(d: date) -> date:
    return date(d.year + (d.month == 12), d.month % 12 + 1, 1) if d.year < 9999 else d


SCHEMAS = {
    "trend_overview": {
        "type": "object", "required": ["periods"],
        "properties": {"periods": {"type": "array", "minItems": 1, "maxItems": 4, "items": {
            "type": "object", "required": ["label", "start", "end"],
            "properties": {"label": {"type": "string", "description": "기간 이름 (예: 1학기, 최근 3개월)"},
                           "start": {"type": "string", "description": "시작 달 YYYY-MM"},
                           "end": {"type": "string", "description": "끝 달 YYYY-MM (포함)"}}}}}},
    "pain_point_stats": {
        "type": "object", "properties": {"start": {"type": "string", "description": "시작 달 YYYY-MM (없으면 전체)"},
                                         "end": {"type": "string", "description": "끝 달 YYYY-MM (없으면 전체)"}}},
    "startup_watchlist": {"type": "object", "properties": {}},
    "search_evidence": {
        "type": "object", "required": ["keywords"],
        "properties": {"keywords": {"type": "array", "minItems": 1, "maxItems": MAX_KEYWORDS, "items": {"type": "string"},
                                    "description": "찾을 단어 (본문에 그대로 나오는 짧은 말)"},
                       "start_month": {"type": "string", "description": "YYYY-MM"},
                       "end_month": {"type": "string", "description": "YYYY-MM"},
                       "limit": {"type": "integer", "description": "최대 결과 수 (기본 8)"}}},
}

REGISTRY = {
    "trend_overview": Tool("trend_overview",
                           "기간별로 분야마다 활동한 동아리 수(주 지표), 활동 기록 수, 기간 사이 변화를 돌려준다. "
                           "관심이 늘거나 줄어든 분야, 분야별 추세 질문에 쓴다. 기간은 같은 길이로 나눠 비교한다.",
                           SCHEMAS["trend_overview"], _t_trend),
    "pain_point_stats": Tool("pain_point_stats",
                             "애로사항 분류별 건수와 순위, 출처별(회의록, 만족도, 메모) 건수, 분류마다 대표 원문 인용을 돌려준다. "
                             "반복되는 애로사항, 어려움 TOP 질문에 쓴다.", SCHEMAS["pain_point_stats"], _t_pain),
    "startup_watchlist": Tool("startup_watchlist",
                              "창업 신호(서비스 출시, 실사용자, 수익 모델, 창업 대회, 사업자 등록)가 있는 동아리와 신호별 근거 문장을 "
                              "돌려준다. 창업 가능성이 있는 동아리 질문에 쓴다.", SCHEMAS["startup_watchlist"], _t_watch),
    "search_evidence": Tool("search_evidence",
                            "활동보고서(제목, 본문), 회의록 안건, 담당자 메모에서 키워드로 원문 문장을 찾는다. 동아리 활동 내용, "
                            "특정 주제의 근거를 찾을 때 쓴다.", SCHEMAS["search_evidence"], _t_search),
}


def run_tool(conn, name: str, args: dict) -> ToolResult:
    """도구 1회 실행 (걸린 시간 기록). 알 수 없는 도구, 잘못된 인자는 error 로 돌려주고 예외를 던지지 않는다."""
    t0 = time.perf_counter()
    args = dict(args or {})
    tool = REGISTRY.get(name)
    if tool is None:
        return ToolResult(name, args, [], 0.0, error=f"알 수 없는 도구: {name}")
    try:
        items = tool.fn(conn, **args)
        return ToolResult(name, args, items, time.perf_counter() - t0)
    except (ValueError, TypeError, KeyError) as e:
        try:
            conn.rollback()
        except Exception:                                                          # noqa: BLE001
            pass
        return ToolResult(name, args, [], time.perf_counter() - t0, error=f"인자 오류: {e}")
