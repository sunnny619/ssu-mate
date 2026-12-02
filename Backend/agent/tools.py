"""도구 레지스트리. 도구마다 이름, 설명, 인자 스키마, 실행 함수가 있고, 결과의 모든 항목에 출처 id 가 붙는다.

trend_overview, pain_point_stats, startup_watchlist 는 Backend/tools 의 함수를 그대로 부르고 결과를 항목(id, 문장)으로
바꾸기만 한다 (로직 복사 없음). 증감, 순위 같은 숫자는 여기서 코드로 계산해 문장에 넣는다 (LLM 이 계산하지 않게).
search_evidence 는 새로 작성: 활동(제목, 본문), 회의록 안건, 담당자 메모에서 키워드 검색 (임베딩 없음).

- trend_overview 는 인자가 없다. 비교 기간은 코드가 정한다: 데이터의 마지막 달 기준 "최근 학기"와 "직전 학기의 앞 같은 개월 수".
  이전 기간에 데이터가 없으면 증감을 만들지 않고 "이전 기간 데이터 없음" 항목을 준다. 증감은 인접한 두 기간끼리만.
- 인자는 실행 전에 스키마(형식 포함)로 검증한다. 틀리면 코드가 한 번만 고쳐 보고(날짜를 YYYY-MM 으로 자르기 등), 그래도 틀리면
  친절한 오류를 돌려준다. 검증 실패는 도구 호출 한도에 세지 않는다 (loop.py).
- 출처가 없는(refs 가 비어 있는) 항목은 인용할 수 없다 (check.py).

출처 id 형식
  act:<활동 id>            활동보고서 1페이지         meet:<회의 id>:<안건 이름>   회의록 안건
  note:<메모 id>           담당자 메모
계산한 항목의 id 는 끝에 계산 인자를 붙여 (@), 서버를 다시 띄워도 /api/sources 가 같은 결과를 다시 만든다. 기본값도 명시한다.
  trend:<분야 코드>:prev|recent|change|new@<데이터 마지막 달 YYYY-MM>   (설명용 trend:note, trend:no-prev 는 인용 불가라 인자 없음)
  pain:total@<기간>, pain:<분류>@<기간>, pain:<분류>:q<n>@<기간>   기간: all (전체) | <시작>_<끝> (YYYY-MM, 한쪽만이면 다른 쪽 비움: 2026-03_)
  sig:<동아리>@all, sig:<동아리>:<n>@all
LLM 에 보내는 텍스트는 마스킹된 DB 값만이다 (pii_masked=false 인 문서와 메모는 검색하지 않는다).
"""
import re
import time
from dataclasses import dataclass, field
from datetime import date

from tools.club_profiles import add_months, data_end_month
from tools.pain import SOURCE_NAMES, pain_point_stats
from tools.trend import month_start, trend_overview
from tools.watchlist import SIGNAL_NAMES, startup_watchlist

PAIN_NAMES = {"people": "인력", "space": "공간", "funding": "지원금", "mentoring": "멘토링", "tech": "기술",
              "promotion": "홍보", "admin": "행정", "other": "기타"}
MEETING_SECTIONS = (("보고안건", "agenda_report"), ("단위보고", "agenda_unit"), ("논의안건", "agenda_discussion"),
                    ("기타안건", "agenda_other"), ("일정공유", "schedule_body"))
MAX_KEYWORDS = 6
MAX_KEYWORD_LEN = 30
SNIPPET_SENTENCES = 2
SNIPPET_CHARS = 240
REFS_PER_SOURCE = 3
CLUB_DOC_HINTS = ("club_union/", "activity_report", "meeting_minute")      # 동아리 활동보고서, 회의록 경로 조각
YM_PATTERN = r"^\d{4}-(0[1-9]|1[0-2])$"
_YM = re.compile(YM_PATTERN)


@dataclass
class Item:
    id: str
    text: str                       # 근거 문장 (숫자는 도구 출력 그대로)
    org: str = ""
    when: str = ""                  # YYYY-MM 또는 날짜
    refs: list = field(default_factory=list)      # [{"doc": 파일, "page": 페이지 또는 None, "where": 설명}]
    docs: list | None = None                      # 이 항목이 모은 전체 근거 문서 (종류 판단용). 없으면 refs 의 문서

    @property
    def kind(self) -> str:
        """출처 종류 (태그의 근거): 동아리(활동보고서, 회의록) / 내부(창업지원단 문서, 만족도) / 메모.
        id 로 정해지는 것(act, meet, sig, trend 는 동아리 자료에서 나옴, note 는 메모)을 먼저 보고,
        그 밖(pain 등)은 근거 문서 경로로 본다: 동아리 문서가 하나라도 있으면 동아리, 다른 문서만 있으면 내부."""
        head = self.id.split(":", 1)[0]
        if head == "note":
            return "메모"
        if head in ("act", "meet", "sig", "trend"):
            return "동아리"
        docs = [d for d in (self.docs if self.docs is not None else [r.get("doc") for r in self.refs]) if d]
        if any(h in d for d in docs for h in CLUB_DOC_HINTS):
            return "동아리"
        return "내부" if docs else "메모"

    @property
    def citable(self) -> bool:
        """출처(refs)가 있어야 인용할 수 있다."""
        return bool(self.refs)

    def for_llm(self) -> dict:
        d = {"id": self.id, "text": self.text}
        if self.org:
            d["org"] = self.org
        if self.when:
            d["when"] = self.when
        if not self.citable:
            d["citable"] = False                 # 설명용 항목: source_ids 에 넣을 수 없다
        return d


@dataclass
class ToolResult:
    name: str
    args: dict
    items: list
    seconds: float = 0.0
    error: str | None = None
    invalid: bool = False           # 인자 검증 실패 (실행하지 않음, 도구 호출 한도에 세지 않음)
    repaired: bool = False          # 코드가 인자를 고쳐서 실행함

    def for_llm(self) -> dict:
        if self.error:
            return {"error": self.error}
        return {"items": [i.for_llm() for i in self.items]}


@dataclass
class Tool:
    name: str
    description: str
    schema: dict                    # 인자 JSON 스키마 (type: object, properties, required)
    fn: object                      # fn(conn, **args) -> list[Item]


# ── 학기 기간: 코드가 정한다 ──
def semester_start(d: date) -> date:
    """한국 대학 학사력: 1학기 3~8월, 2학기 9~다음해 2월. d 가 속한 학기의 시작 달."""
    if 3 <= d.month <= 8:
        return date(d.year, 3, 1)
    return date(d.year if d.month >= 9 else d.year - 1, 9, 1)


def semester_name(start: date) -> str:
    return f"{start.year}년 {1 if start.month == 3 else 2}학기"


def compare_periods(last: date):
    """마지막 달 기준 [(직전 학기 앞부분), (최근 학기)]: 같은 개월 수. → [(라벨, 'YYYY-MM', 'YYYY-MM'), ...]"""
    cur = semester_start(last)
    prev = semester_start(add_months(cur, -1))
    k = (last.year - cur.year) * 12 + last.month - cur.month + 1             # 최근 학기에서 지난 개월 수 (1~6)
    prev_end = add_months(prev, k - 1)
    return [(f"{semester_name(prev)} 앞 {k}개월", f"{prev:%Y-%m}", f"{prev_end:%Y-%m}"),
            (f"{semester_name(cur)} {k}개월", f"{cur:%Y-%m}", f"{last:%Y-%m}")]


# ── 도구 1~3: 기존 함수를 감싸기만 ──
def _t_trend(conn, _end=None):
    """_end: 내부 전용 (YYYY-MM). /api/sources 가 id 의 @인자로 같은 기간을 다시 계산할 때만 쓴다 (모델은 줄 수 없다)."""
    last = month_start(_end) if _end else data_end_month(conn)
    if last is None:
        return []
    at = f"@{last:%Y-%m}"
    periods = compare_periods(last)
    res = trend_overview(conn, periods)
    (plabel, ps, pe), (rlabel, rs, re_) = periods
    prev_total = sum(row["by_period"][plabel]["pages"] for row in res["topics"])
    items = [Item("trend:note", "활동 수는 같은 프로젝트의 페이지를 하나로 묶은 추정치이고, 주 지표는 분야별 활동 동아리 수이다.")]
    if not prev_total:
        if not sum(row["by_period"][rlabel]["pages"] for row in res["topics"]):
            return []
        items.append(Item("trend:no-prev", f"이전 기간({plabel}, {ps}~{pe}) 데이터 없음: 증감을 계산하지 않음"))
    for row in res["topics"]:
        prev, rec = row["by_period"][plabel], row["by_period"][rlabel]
        if not (prev["orgs"] or rec["orgs"]):
            continue
        is_new = bool(prev_total) and not prev["orgs"]            # 이전 기간 0곳: "늘었다"가 아니라 새로 등장 (증감 숫자 없음)
        for key, label, s, e, b in (("prev", plabel, ps, pe, prev), ("recent", rlabel, rs, re_, rec)):
            if key == "prev" and (not prev_total or is_new):
                continue
            refs = [{"doc": x["doc"], "page": x["page"], "where": f"{x['org']} {x['month']}"} for x in b["evidence"]]
            items.append(Item(f"trend:{row['code']}:{key}{at}",
                              f"{row['name']} {label}({s}~{e}): 활동 동아리 {b['orgs']}곳({', '.join(b['org_names'])}), "
                              f"활동 기록 {b['pages']}건, 활동 수(추정) {b['activities']}", refs=refs))
        if is_new:
            refs = [{"doc": x["doc"], "page": x["page"], "where": f"{x['org']} {x['month']}"} for x in rec["evidence"][:3]]
            items.append(Item(f"trend:{row['code']}:new{at}",
                              f"{row['name']}: {rlabel}에 새로 등장한 분야 (활동 동아리 {rec['orgs']}곳, "
                              f"{plabel}에는 활동 기록 없음, 증감은 계산하지 않음)", refs=refs))
        elif prev_total:                                        # 증감은 인접한 두 기간끼리만 (이전 데이터가 있을 때)
            refs = [{"doc": x["doc"], "page": x["page"], "where": f"{x['org']} {x['month']}"}
                    for b in (prev, rec) for x in b["evidence"][:2]]
            items.append(Item(f"trend:{row['code']}:change{at}",
                              f"{row['name']}: 활동 동아리 {plabel} {prev['orgs']}곳, {rlabel} {rec['orgs']}곳 "
                              f"(변화 {rec['orgs'] - prev['orgs']:+d}곳)", refs=refs))
    return items


def _quote_refs(quotes):
    return [{"doc": q["doc"], "page": None, "where": q["where"]} for q in quotes[:REFS_PER_SOURCE]]


def _t_pain(conn, start=None, end=None):
    res = pain_point_stats(conn, start, end)
    if not res["total"]:
        return []                                            # 0건짜리 요약 항목만 남기면 abstain 판단이 흐려진다
    at = "@all" if not (start or end) else f"@{start or ''}_{end or ''}"
    items = [Item(f"pain:total{at}", f"전체 애로사항 {res['total']}건 (회의록 {res['by_source']['meeting']}건, "
                                f"만족도 {res['by_source']['survey']}건, 메모 {res['by_source']['note']}건)")]
    for rank, c in enumerate(res["categories"], 1):
        src = ", ".join(f"{SOURCE_NAMES[s]} {n}건" for s, n in c["by_source"].items() if n)
        name = PAIN_NAMES.get(c["category"], c["category"])
        items.append(Item(f"pain:{c['category']}{at}", f"{rank}위 {name} {c['count']}건 (출처별: {src}; 동아리가 특정된 건의 "
                                                   f"동아리 수 {c['orgs']}곳)", refs=_quote_refs(c["all"]),
                          docs=[q["doc"] for q in c["all"]]))               # 태그는 대표 3개가 아니라 전체 근거의 문서 종류로
        for n, q in enumerate(c["quotes"], 1):
            items.append(Item(f"pain:{c['category']}:q{n}{at}", q["quote"], org=q["org"], when=q["month"],
                              refs=[{"doc": q["doc"], "page": None, "where": q["where"]}]))
    return items


def _t_watch(conn):
    items = []
    for x in startup_watchlist(conn):
        types = ", ".join(SIGNAL_NAMES[t] for t in x["signal_types"])
        refs = [{"doc": s["doc"], "page": s["page"], "where": s["month"]} for s in x["signals"][:REFS_PER_SOURCE]]
        items.append(Item(f"sig:{x['org']}@all", f"{x['org']}: 창업 신호 {len(x['signal_types'])}종({types}), "
                                             f"신호 {len(x['signals'])}건 (LLM 해석, 검수 전)", org=x["org"], refs=refs))
        for n, s in enumerate(x["signals"], 1):
            items.append(Item(f"sig:{x['org']}:{n}@all", f"{SIGNAL_NAMES[s['type']]}: {s['quote']}", org=x["org"],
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


_YM_PROP = {"type": "string", "pattern": YM_PATTERN, "description": "YYYY-MM 형식 (예: 2026-06). 날짜(일)는 쓰지 않는다"}
SCHEMAS = {
    "trend_overview": {"type": "object", "properties": {}},       # 인자 없음: 비교 기간은 코드가 정한다
    "pain_point_stats": {"type": "object", "properties": {"start": _YM_PROP, "end": _YM_PROP}},
    "startup_watchlist": {"type": "object", "properties": {}},
    "search_evidence": {
        "type": "object", "required": ["keywords"],
        "properties": {"keywords": {"type": "array", "minItems": 1, "maxItems": MAX_KEYWORDS,
                                    "items": {"type": "string", "minLength": 1, "maxLength": MAX_KEYWORD_LEN},
                                    "description": "찾을 단어 (본문에 그대로 나오는 짧은 말)"},
                       "start_month": _YM_PROP, "end_month": _YM_PROP,
                       "limit": {"type": "integer", "minimum": 1, "maximum": 20, "description": "최대 결과 수 (기본 8)"}}},
}

REGISTRY = {
    "trend_overview": Tool("trend_overview",
                           "분야별 활동 동아리 수(주 지표), 활동 기록 수를 최근 학기와 직전 학기(같은 개월 수)로 비교하고 증감을 돌려준다. "
                           "인자 없음 (기간은 시스템이 정한다). 관심이 늘거나 줄어든 분야, 분야별 추세 질문에 쓴다.",
                           SCHEMAS["trend_overview"], _t_trend),
    "pain_point_stats": Tool("pain_point_stats",
                             "애로사항 분류별 건수와 순위, 출처별(회의록, 만족도, 메모) 건수, 분류마다 대표 원문 인용을 돌려준다. "
                             "반복되는 애로사항, 어려움 TOP 질문에 쓴다. start, end 는 YYYY-MM (생략하면 전체 기간).",
                             SCHEMAS["pain_point_stats"], _t_pain),
    "startup_watchlist": Tool("startup_watchlist",
                              "창업 신호(서비스 출시, 실사용자, 수익 모델, 창업 대회, 사업자 등록)가 있는 동아리와 신호별 근거 문장을 "
                              "돌려준다. 인자 없음. 창업 가능성이 있는 동아리 질문에 쓴다.", SCHEMAS["startup_watchlist"], _t_watch),
    "search_evidence": Tool("search_evidence",
                            "활동보고서(제목, 본문), 회의록 안건, 담당자 메모에서 키워드로 원문 문장을 찾는다 (내부, 통계, 외부 질문에서는 "
                            "시스템이 먼저 자동 실행한다).", SCHEMAS["search_evidence"], _t_search),
}
PLANNABLE = ("trend_overview", "pain_point_stats", "startup_watchlist")        # 계획에 넣을 수 있는 도구 (검색은 코드가 강제 실행)


# ── 인자 검증 ──
def validate_args(name: str, args: dict) -> list[str]:
    """스키마(형식 포함)로 검증. 친절한 오류 문장 목록 (비어 있으면 통과)."""
    schema = REGISTRY[name].schema
    props, req = schema.get("properties", {}), schema.get("required", [])
    errs = []
    for k in args:
        if k not in props:
            errs.append(f"허용되지 않는 인자 '{k}' (허용: {', '.join(props) or '없음'})")
    for k in req:
        if k not in args:
            errs.append(f"필수 인자 '{k}' 가 없음")
    for k, v in args.items():
        p = props.get(k)
        if not p:
            continue
        if p["type"] == "string":
            if not isinstance(v, str):
                errs.append(f"'{k}' 는 문자열이어야 함 (받은 값: {v!r})")
            elif "pattern" in p and not _YM.match(v):
                errs.append(f"'{k}' 는 YYYY-MM 형식이어야 함, 예: 2026-06 (받은 값: {v!r})")
        elif p["type"] == "integer":
            if isinstance(v, bool) or not isinstance(v, int) or not p["minimum"] <= v <= p["maximum"]:
                errs.append(f"'{k}' 는 {p['minimum']}~{p['maximum']} 사이의 정수여야 함 (받은 값: {v!r})")
        elif p["type"] == "array":
            if not isinstance(v, list) or not p["minItems"] <= len(v) <= p["maxItems"]:
                errs.append(f"'{k}' 는 문자열 {p['minItems']}~{p['maxItems']}개의 목록이어야 함 (받은 값: {v!r})")
            elif not all(isinstance(x, str) and 1 <= len(x.strip()) <= MAX_KEYWORD_LEN for x in v):
                errs.append(f"'{k}' 의 각 항목은 1~{MAX_KEYWORD_LEN}자 문자열이어야 함 (받은 값: {v!r})")
    s, e = args.get("start", args.get("start_month")), args.get("end", args.get("end_month"))
    if isinstance(s, str) and isinstance(e, str) and _YM.match(s) and _YM.match(e) and s > e:
        errs.append(f"시작 달({s})이 끝 달({e})보다 늦음")
    return errs


_LOOSE_YM = re.compile(r"^\s*(\d{4})[-./년 ]\s*(\d{1,2})(?:[-./월 ]\s*\d{0,2}\s*일?)?\s*$")


def repair_args(name: str, args: dict) -> dict:
    """코드가 한 번만 해 보는 보정: 날짜를 YYYY-MM 으로 자르기, 시작과 끝 바꾸기, 문자열 하나를 목록으로, 숫자 문자열을 정수로, None 제거."""
    out = {k: v for k, v in args.items() if v is not None}
    props = REGISTRY[name].schema.get("properties", {})
    for k, v in list(out.items()):
        p = props.get(k, {})
        if p.get("type") == "string" and "pattern" in p and isinstance(v, str):
            m = _LOOSE_YM.match(v)
            if m and 1 <= int(m.group(2)) <= 12:
                out[k] = f"{m.group(1)}-{int(m.group(2)):02d}"
        elif p.get("type") == "array" and isinstance(v, str):
            out[k] = [v.strip()]
        elif p.get("type") == "array" and isinstance(v, list):
            out[k] = [x.strip() for x in v if isinstance(x, str) and x.strip()][:MAX_KEYWORDS]
        elif p.get("type") == "integer" and isinstance(v, str) and v.strip().isdigit():
            out[k] = int(v)
        if p.get("type") == "integer" and isinstance(out.get(k), int) and "maximum" in p:
            out[k] = max(p["minimum"], min(out[k], p["maximum"]))
    for a, b in (("start", "end"), ("start_month", "end_month")):
        if isinstance(out.get(a), str) and isinstance(out.get(b), str) and out[a] > out[b]:
            out[a], out[b] = out[b], out[a]
    return out


def run_tool(conn, name: str, args: dict) -> ToolResult:
    """도구 1회 실행 (걸린 시간 기록). 알 수 없는 도구, 잘못된 인자는 error 로 돌려주고 예외를 던지지 않는다.
    인자가 틀리면 코드가 한 번 고쳐 보고(repair_args), 그래도 틀리면 invalid=True 로 돌려준다 (실행하지 않음)."""
    t0 = time.perf_counter()
    args = dict(args or {})
    if name not in REGISTRY:
        return ToolResult(name, args, [], 0.0, error=f"알 수 없는 도구: {name} (쓸 수 있는 도구: {', '.join(REGISTRY)})", invalid=True)
    repaired = False
    errs = validate_args(name, args)
    if errs:
        fixed = repair_args(name, args)
        errs2 = validate_args(name, fixed)
        if errs2:
            return ToolResult(name, args, [], 0.0, error=f"{name} 인자 오류: " + "; ".join(errs2), invalid=True)
        args, repaired = fixed, True
    try:
        items = REGISTRY[name].fn(conn, **args)
        return ToolResult(name, args, items, time.perf_counter() - t0, repaired=repaired)
    except (ValueError, TypeError, KeyError) as e:
        try:
            conn.rollback()
        except Exception:                                                          # noqa: BLE001
            pass
        return ToolResult(name, args, [], time.perf_counter() - t0, error=f"{name} 실행 오류: {e}", repaired=repaired)
