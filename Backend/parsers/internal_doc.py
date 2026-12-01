"""창업지원단 내부 문서 파서 — 운영계획서·결과보고서·사업계획서 (PDF/HWP/HWPX/DOCX)

동아리 활동보고서와 달리 양식이 해마다·작성자마다 다르다. 그래서 칸 위치가 아니라
  1) 번호 체계(1. / 가. / □)로 섹션 계층을 만들고          → 검색용 청크 (document_chunks)
  2) 표의 '라벨 | 값' 짝과 본문 패턴으로 사업 정보를 뽑는다 → programs 후보 (담당자 확인 화면)
규칙으로 못 뽑은 칸은 비워 두고 missing 에 남긴다. LLM 보완과 담당자 확인은 그 다음 단계다.

반환 형식은 다른 파서와 같다: { doc_type, records[ 문서 1건 ], failures[] }
"""
import re

from .loaders import load_blocks, LoadError

DOC_TYPES = ("result_report", "operation_plan", "business_plan")

TITLE_KINDS = [  # 제목 키워드 → 문서 종류 (앞에 있는 것이 우선)
    (r"결과\s*보고", "result_report"),
    (r"사업\s*계획서", "business_plan"),
    (r"(운영|추진|실행|세부)\s*(계획|안)|계획서|운영안", "operation_plan"),
]

# ── 개인정보 ──
PII_HEADER = re.compile(r"성\s*명|이\s*름|학\s*번|연락처|전화|휴대폰|핸드폰|e-?mail|이메일|주\s*소|생년월일", re.I)
PII_PATTERNS = [
    (re.compile(r"01[016789][-.\s]?\d{3,4}[-.\s]?\d{4}"), "[전화번호]"),
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"), "[이메일]"),
    (re.compile(r"(?<!\d)20\d{6}(?!\d)"), "[학번]"),
]


def mask(text: str) -> str:
    for pat, rep in PII_PATTERNS:
        text = pat.sub(rep, text)
    return text


# ── 섹션 제목 판별 ──
H1_NUM = re.compile(r"^(\d{1,2})\.\s*(?!\d)(\S.*)$")            # 1. 사업 개요   (1.5 같은 소수 제외)
H1_ROMAN = re.compile(r"^([IVX]{1,4}|[\u2160-\u216b])\.?\s+(\S.*)$")      # Ⅰ. 추진 배경
H1_BOX = re.compile(r"^[\u25a1\u25a0]\s*(\S.*)$")                           # □ 사업 개요
H2_KOR = re.compile(r"^([가-하])\.\s*(\S.*)$")                     # 가. 목적
SENTENCE_END = re.compile(r"(다|음|함|임|것|됨|니다)[.)]?$")   # "개요"의 요는 제외
KOR_ORDER = "가나다라마바사아자차카타파하"


def heading_level(line: str, state: dict):
    """섹션 제목이면 (레벨, 제목), 아니면 None.
    번호 목록(개선사항 1. 2. 3.)이 제목으로 잡히지 않게 길이·문장 끝·번호 연속성을 본다."""
    s = line.strip()
    if len(s) > 40 or SENTENCE_END.search(s):
        return None
    m = H1_NUM.match(s)
    if m:
        n = int(m.group(1))
        if n == state["h1"] + 1 or (state["h1"] == 0 and n == 1):
            state["h1"], state["h2"] = n, 0
            return 1, s
        return None
    if H1_ROMAN.match(s) or H1_BOX.match(s):
        state["h2"] = 0
        return 1, s
    m = H2_KOR.match(s)
    if m:
        i = KOR_ORDER.find(m.group(1))
        if i == state["h2"] or i == 0:
            state["h2"] = i + 1
            return 2, s
    return None


# ── 값 해석 ──
def norm_label(s: str) -> str:
    return re.sub(r"\(.*?\)|\s+|[:：\u00b7]", "", s or "")


LABELS = {  # 정규화한 표 라벨 → 칸
    "name": {"사업명", "프로그램명", "행사명", "과제명", "사업명칭"},
    "period": {"사업기간", "운영기간", "추진기간", "행사기간", "기간", "일시", "행사일시", "운영일시"},
    "target": {"대상", "참여대상", "지원대상", "모집대상", "신청대상"},
    "budget": {"예산", "총예산", "사업비", "소요예산", "총사업비", "예산액"},
    "spent": {"집행액", "집행금액", "집행", "실집행액", "집행예산"},
    "participants": {"참여인원", "참가인원", "참여자수", "참가자수", "인원", "참여규모", "참여현황"},
    "satisfaction": {"만족도", "전체만족도", "만족도결과", "만족도평균"},
}
LABEL_OF = {lab: field for field, labs in LABELS.items() for lab in labs}

MONEY = re.compile(r"([\d,]+(?:\.\d+)?)\s*(억|천만|백만|만|천)?\s*원")
UNIT = {None: 1, "천": 1_000, "만": 10_000, "백만": 1_000_000, "천만": 10_000_000, "억": 100_000_000}
PEOPLE = re.compile(r"([\d,]+)\s*명")
TEAMS = re.compile(r"([\d,]+)\s*팀")
DATE = re.compile(r"(\d{4})\s*[.\-/년]\s*(\d{1,2})\s*[.\-/월]\s*(\d{1,2})\s*일?")
DATE_SHORT = re.compile(r"(?<![\d.])(\d{1,2})\s*[.\-/월]\s*(\d{1,2})\s*일?")
SATIS = re.compile(r"(\d+(?:\.\d+)?)\s*점?\s*(?:/\s*(\d+(?:\.\d+)?)|\(?\s*(\d+)\s*점\s*(?:만점|척도|기준))")


def parse_money(s):
    m = MONEY.search(s or "")
    if not m:
        return None
    return round(float(m.group(1).replace(",", "")) * UNIT[m.group(2)])


def parse_int(pat, s):
    m = pat.search(s or "")
    return int(m.group(1).replace(",", "")) if m else None


def parse_period(s):
    """'2025. 09. 01. ~ 2025. 11. 28.' / '2025.9.1.~11.28.' / '2026. 05. 21.' → (시작, 끝)"""
    if not s:
        return None, None
    m = DATE.search(s)
    if not m:
        return None, None
    y, mo, d = (int(x) for x in m.groups())
    start = f"{y}-{mo:02d}-{d:02d}"
    rest = s[m.end():]
    m2 = DATE.search(rest)
    if m2:
        y2, mo2, d2 = (int(x) for x in m2.groups())
    else:
        m2 = DATE_SHORT.search(rest)
        if not m2:
            return start, start
        mo2, d2 = (int(x) for x in m2.groups())
        y2 = y + 1 if mo2 < mo else y
    return start, f"{y2}-{mo2:02d}-{d2:02d}"


def parse_satisfaction(s):
    m = SATIS.search(s or "")
    if not m:
        return None, None
    score = float(m.group(1))
    scale = float(m.group(2) or m.group(3))
    return (score, scale) if 0 < scale and score <= scale else (None, None)


# ── 문서 → 섹션 ──
def build_sections(blocks):
    """블록을 섹션 트리(평면 목록)로 묶는다. 첫 제목 앞은 path=[] (표지·제목 부분)."""
    state = {"h1": 0, "h2": 0}
    sections = [{"path": [], "lines": [], "tables": []}]
    h1 = None
    for b in blocks:
        if b["kind"] == "table":
            sections[-1]["tables"].append(b["rows"])
            continue
        lvl = b.get("heading_level")
        found = (min(lvl, 2), b["text"]) if lvl else heading_level(b["text"], state)
        if found:
            level, title = found
            if level == 1:
                h1 = title
                path = [title]
            else:
                path = [h1, title] if h1 else [title]
            sections.append({"path": path, "lines": [], "tables": []})
        else:
            sections[-1]["lines"].append(b["text"])
    return [s for s in sections if s["path"] or s["lines"] or s["tables"]]


def find_title(sections):
    head = sections[0]["lines"] if sections and not sections[0]["path"] else []
    for ln in head:
        if re.search(r"보고서|계획서|운영안|계획\(안\)|추진안", ln):
            return ln
    return head[0] if head else None


def drop_pii_tables(sections):
    dropped = 0
    for s in sections:
        keep = []
        for rows in s["tables"]:
            header = " ".join(rows[0]) if rows else ""
            if PII_HEADER.search(header):
                dropped += 1          # 명단 표는 저장하지 않는다 (인원 수는 다른 곳에서)
                continue
            keep.append([[mask(c) for c in r] for r in rows])
        s["tables"] = keep
        s["lines"] = [mask(ln) for ln in s["lines"]]
    return dropped


# ── 사업 정보 추출 ──
def _field(value, evidence, source, path):
    return {"value": value, "evidence": evidence, "source": source, "section": " > ".join(p for p in path if p)}


def kv_pairs(rows):
    """표에서 (라벨, 값) 짝을 모두 꺼낸다. 2열 표와 '라벨|값|라벨|값' 4열 표 모두 대응."""
    for r in rows:
        for i in range(0, len(r) - 1):
            lab = norm_label(r[i])
            if lab in LABEL_OF and r[i + 1] and norm_label(r[i + 1]) not in LABEL_OF:
                yield LABEL_OF[lab], r[i], r[i + 1]


TOTAL_LABEL = re.compile(r"^(구\s*분|합\s*계|총\s*계|소\s*계|계|인\s*원|비\s*고)$")


def distribution(rows):
    """학년별·단과대학별 인원 표 → (종류, {라벨: 인원}). 가로형·세로형, '구분'·'합계' 칸이 섞여도 된다."""
    def kind_of(labels):
        if len(labels) >= 2 and all(re.search(r"학년", l) for l in labels):
            return "grade"
        if len(labels) >= 2 and sum(bool(re.search(r"대학|학부|학과|계열", l)) for l in labels) >= len(labels) - 1:
            return "college"
        return None

    def pairs_of(labels, values):
        return [(l, v) for l, v in zip(labels, values)
                if l and not TOTAL_LABEL.match(l) and PEOPLE.search(v or "")]

    # 가로형: 머리글 행 + 'N명' 행
    if len(rows) >= 2:
        for vr in rows[1:]:
            ps = pairs_of(rows[0], vr)
            k = kind_of([l for l, _ in ps])
            if k:
                return k, {l: parse_int(PEOPLE, v) for l, v in ps}
    # 세로형: '라벨 | N명' 행들
    ps = [(r[0], r[1]) for r in rows if len(r) >= 2]
    ps = pairs_of([a for a, _ in ps], [b for _, b in ps])
    k = kind_of([l for l, _ in ps])
    if k:
        return k, {l: parse_int(PEOPLE, v) for l, v in ps}
    return None, None


IMPROVE_HEAD = re.compile(r"개선|보완|향후|건의|제언|시사점")
SATIS_HEAD = re.compile(r"만족")
PART_HEAD = re.compile(r"참여|참가|현황|실적")
# 한글 번호는 가.~하. 14자만 ([가-하] 범위는 한글 음절 전체라 '음. ...' 같은 이어지는 줄까지 잡았다).
# ※(\u203b)는 공문서의 주석 표시라 글머리표가 아니다 (아래 NOTE_LINE).
# \u2460-\u2473: 원문자 1~20, 글머리표: 가운뎃점, 점, ㅇ, 원, 작은 원, 네모, 세모
ITEM_START = re.compile(r"^\s*(?:\d{1,2}[.)]|[가나다라마바사아자차카타파하][.)]|\(\d+\)|[\u2460-\u2473]|[-\u00b7\u2022\u3147\u25cb\u25e6\u25aa\u25b6]|\*)\s*")
NOTE_LINE = re.compile(r"^\s*\u203b")      # \u203b 주석 줄: 항목도 아니고 앞 항목에 붙이지도 않는다
END_MARK = re.compile(r"^\s*끝\s*\.\s*$")              # 공문서 끝 표시


NOT_ITEM = re.compile(r"^(문의|담당|연락처|붙임|첨부|작성자?)\s*[:：]")


def list_items(lines):
    """번호·글머리표로 시작하는 줄을 항목으로, 나머지 줄은 앞 항목에 이어 붙인다.
    '문의:', '붙임:' 같은 꼬리 줄, ※ 주석 줄, '끝.' 은 항목이 아니므로 버린다
    (섹션 lines 에는 그대로 남아 검색용 본문에 들어간다)."""
    items = []
    for ln in lines:
        if NOT_ITEM.match(ln.strip()) or NOTE_LINE.match(ln) or END_MARK.match(ln):
            continue
        if ITEM_START.match(ln) or not items:
            items.append(ITEM_START.sub("", ln).strip())
        else:
            items[-1] += " " + ln.strip()
    return [i for i in items if i]


def extract_program_info(title, sections):
    f, stats = {}, {}
    if title:
        f["name"] = _field(re.sub(r"^\s*(20\d{2})\s*(년도?)?\s*", "", re.sub(
            r"\s*(결과\s*보고서|운영\s*계획서|사업\s*계획서|계획서|운영안|계획\(안\))\s*$", "", title)).strip(),
            title, "title", [])
        y = re.search(r"(20\d{2})", title)
        if y:
            f["program_year"] = _field(int(y.group(1)), title, "title", [])
        c = re.search(r"(\d+)\s*기|(상반기|하반기|\d학기)", title)
        if c:
            f["cohort"] = _field(int(c.group(1)) if c.group(1) else None, title, "title", [])
            f["cohort_label"] = _field(c.group(0), title, "title", [])

    # 1) 표의 라벨|값
    for s in sections:
        for rows in s["tables"]:
            k, dist = distribution(rows)
            if k:                                   # 분포표의 '인원' 행을 참여 인원으로 읽지 않게 따로 처리
                if k not in stats:
                    stats[k] = {"value": dist, "section": " > ".join(s["path"])}
                continue
            for field, lab, val in kv_pairs(rows):
                ev = f"{lab}: {val}"
                if field == "name" and "name" not in f:
                    f["name"] = _field(val, ev, "table", s["path"])
                elif field == "name" and f["name"]["source"] == "title":
                    f["name"] = _field(val, ev, "table", s["path"])    # 표의 사업명이 제목보다 정확
                elif field == "period" and "started_on" not in f:
                    a, b = parse_period(val)
                    if a:
                        f["started_on"] = _field(a, ev, "table", s["path"])
                        f["ended_on"] = _field(b, ev, "table", s["path"])
                elif field == "target" and "target_audience" not in f:
                    f["target_audience"] = _field(val, ev, "table", s["path"])
                elif field in ("budget", "spent") and f"{field}_krw" not in f:
                    v = parse_money(val)
                    if v is not None:
                        f[f"{field}_krw"] = _field(v, ev, "table", s["path"])
                elif field == "participants" and "actual_participants" not in f:
                    v = parse_int(PEOPLE, val)
                    if v is not None:
                        f["actual_participants"] = _field(v, ev, "table", s["path"])
                    t = parse_int(TEAMS, val)
                    if t is not None:
                        f["team_count"] = _field(t, ev, "table", s["path"])
                elif field == "satisfaction" and "satisfaction_score" not in f:
                    sc, scale = parse_satisfaction(val)
                    if sc is not None:
                        f["satisfaction_score"] = _field(sc, ev, "table", s["path"])
                        f["satisfaction_scale"] = _field(scale, ev, "table", s["path"])
            # 예산표의 합계 행 (계획서)
            if "budget_krw" not in f and rows and any(re.search(r"금액|예산|소요", c) for c in rows[0]):
                for r in rows[1:]:
                    if r and re.search(r"합\s*계|총\s*계|^계$", r[0]):
                        v = next((parse_money(c) for c in reversed(r) if parse_money(c)), None)
                        if v:
                            f["budget_krw"] = _field(v, " | ".join(r), "table", s["path"])

    # 2) 본문 패턴 (표에 없을 때)
    for s in sections:
        head = " ".join(s["path"])
        for ln in s["lines"]:
            if "actual_participants" not in f and PART_HEAD.search(head):
                v = parse_int(PEOPLE, ln)
                if v is not None and re.search(r"총|참여|참가", ln):
                    f["actual_participants"] = _field(v, ln, "text", s["path"])
                    t = parse_int(TEAMS, ln)
                    if t is not None and "team_count" not in f:
                        f["team_count"] = _field(t, ln, "text", s["path"])
            if "satisfaction_score" not in f and (SATIS_HEAD.search(head) or "만족도" in ln):
                sc, scale = parse_satisfaction(ln)
                if sc is not None:
                    f["satisfaction_score"] = _field(sc, ln, "text", s["path"])
                    f["satisfaction_scale"] = _field(scale, ln, "text", s["path"])
                    n = re.search(r"응답(?:자)?\s*([\d,]+)\s*명", ln)
                    if n:
                        f["satisfaction_respondents"] = _field(int(n.group(1).replace(",", "")), ln, "text", s["path"])
            if "started_on" not in f and re.search(r"기간|일시", ln):
                a, b = parse_period(ln)
                if a:
                    f["started_on"] = _field(a, ln, "text", s["path"])
                    f["ended_on"] = _field(b, ln, "text", s["path"])

    # 3) 개선사항: 해당 섹션의 항목들
    improvements = []
    for s in sections:
        if s["path"] and IMPROVE_HEAD.search(s["path"][-1]):
            for item in list_items(s["lines"]):
                improvements.append({"text": item, "section": " > ".join(s["path"])})
    return f, stats, improvements


def run_checks(f, stats):
    """사람이 확인해야 할 곳을 표시한다. ok=False 인 항목은 확인 화면에서 경고로 보여 준다."""
    checks = []
    v = lambda k: f.get(k, {}).get("value")
    if v("budget_krw") and v("spent_krw") is not None:
        checks.append({"check": "집행액 ≤ 예산", "ok": v("spent_krw") <= v("budget_krw")})
    if v("started_on") and v("ended_on"):
        checks.append({"check": "시작일 ≤ 종료일", "ok": v("started_on") <= v("ended_on")})
    if v("satisfaction_score") is not None:
        checks.append({"check": "만족도 ≤ 척도", "ok": v("satisfaction_score") <= (v("satisfaction_scale") or 0)})
    for k, name in (("grade", "학년별"), ("college", "단과대학별")):
        if k in stats and v("actual_participants"):
            total = sum(x for x in stats[k]["value"].values() if x)
            checks.append({"check": f"{name} 인원 합 = 참여 인원",
                           "ok": total == v("actual_participants"),
                           "detail": f"{total} vs {v('actual_participants')}"})
    return checks


def to_chunks(record, max_chars=700):
    """검색용 조각. 각 조각 앞에 '문서 제목 > 섹션' 경로를 붙이고, 표는 행 단위로 나누되 머리글 행을 반복한다."""
    chunks = []
    title = record.get("title") or ""
    for s in record["sections"]:
        path = " > ".join([title] + s["path"]) if title else " > ".join(s["path"])
        parts, buf = [], ""
        for ln in s["lines"]:
            if buf and len(buf) + len(ln) + 1 > max_chars:
                parts.append(buf)
                buf = ""
            buf = f"{buf}\n{ln}" if buf else ln
        if buf:
            parts.append(buf)
        for rows in s["tables"]:
            head = "| " + " | ".join(rows[0]) + " |\n| " + " | ".join("---" for _ in rows[0]) + " |"
            cur = head
            for r in rows[1:]:
                line = "\n| " + " | ".join(r) + " |"
                if len(cur) + len(line) > max_chars and cur != head:
                    parts.append(cur)
                    cur = head
                cur += line
            parts.append(cur)
        for p in parts:
            chunks.append({"section_path": path, "content": p})
    return chunks


def detect_kind(title_or_text: str):
    for pat, kind in TITLE_KINDS:
        if re.search(pat, title_or_text or ""):
            return kind
    return None


def extract(path: str, doc_type: str = None) -> dict:
    try:
        blocks, meta = load_blocks(path)
    except LoadError as e:
        return {"doc_type": doc_type, "records": [], "failures": [{"page_no": None, "reason": str(e)}]}

    sections = build_sections(blocks)
    pii_dropped = drop_pii_tables(sections)
    title = find_title(sections)
    kind = doc_type or detect_kind(title or " ".join(b.get("text", "") for b in blocks[:5]))
    fields, stats, improvements = extract_program_info(title, sections)

    wanted = ["name", "program_year", "started_on", "ended_on", "budget_krw", "actual_participants"]
    if kind == "result_report":
        wanted += ["spent_krw", "satisfaction_score"]
    record = {
        "page_no": 1,
        "title": title,
        "sections": [{"path": s["path"], "lines": s["lines"], "tables": s["tables"]} for s in sections],
        "program_fields": fields,            # 칸마다 value / evidence / source / section
        "participant_stats": {k: v["value"] for k, v in stats.items()},
        "improvements": improvements,
        "checks": run_checks(fields, stats),
        "missing": [k for k in wanted if k not in fields],   # 규칙으로 못 뽑은 칸 → LLM 보완·담당자 입력
        "_meta": {**meta, "block_count": len(blocks), "pii_tables_dropped": pii_dropped},
    }
    failures = []
    if not any(s["lines"] or s["tables"] for s in sections):
        failures.append({"page_no": None, "reason": "본문을 찾지 못함"})
    return {"doc_type": kind, "records": [] if failures else [record], "failures": failures}
