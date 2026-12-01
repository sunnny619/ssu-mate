"""회의록 파서 — meetings 테이블 스키마에 대응

동아리 자체 정기회의 회의록 (활동보고서에 '*회의록 첨부'로 함께 제출됨).
활동보고서와 구조가 다르다.
  - 제목: "'동아리명' 제7차 회의록" — 양식의 '동아리명'을 바꾸지 않고 내는 경우가 많다.
    그래서 동아리는 문서가 아니라 업로드 맥락(어느 동아리 게시글·폴더인지)으로 정한다.
  - 헤더(회의일시/장소/작성자)는 점선 표라 표로 잡히지 않는다. 텍스트에서 정규식으로 뽑는다.
    '회의 일시' 라벨이 두 줄로 쪼개져 값 앞뒤에 놓인다: "회의\n2026년 7월 27 일 장소 ... 작성자 ...\n일시"
  - 성원확인(참석자 이름 격자)만 표로 잡힌다. 첫 행부터 이름이다.
  - 회의 안건 본문은 '1. 보고안건 / 2. 단위보고 / 3. 논의안건 / 4. 기타안건' 섹션, 그 뒤 '일정공유'.
  - 파일 1개 = 회의 1건
"""
import re
import pdfplumber

from .base import parse_date, clean_text, norm_label

DOC_TYPE = "meeting_minutes"

SECTIONS = ["보고안건", "단위보고", "논의안건", "기타안건"]
SECTION_HEAD = re.compile(r"^\s*\d+\.\s*(보고안건|단위보고|논의안건|기타안건)\s*(.*)$")
INLINE_LABEL = re.compile(r"회의\s*안건\s*")
SCHEDULE_HEAD = re.compile(r"^\s*일정\s*공유\s*[:：]?\s*")
DATE_RE = re.compile(r"(\d{4})\s*년\s*(\d{1,2})\s*월\s*(\d{1,2})\s*일")
QUOTES = "\u2018\u2019'\"\u201c\u201d\u02bb\u02bc`\u00b4"   # ' ' ' " " " ʻ ʼ ` ´ (글꼴에 따라 ' 가 ʻ로 추출되기도 한다)
TITLE_RE = re.compile(rf"[{QUOTES}]\s*(.+?)\s*[{QUOTES}]\s*제\s*(\d+)\s*차\s*회\s*의\s*록")
PLACEHOLDER = {"동아리명", "동아리이름", "OO", "\u25cb\u25cb"}

HEADER_LABELS = {"회의일시", "회의", "일시", "장소", "작성자", "성원확인", "회의안건", "일정공유"}
NAME_RE = re.compile(r"[가-힣]{2,4}")


def parse_header(page) -> dict:
    head = {"date_raw": None, "location": None, "author": None, "attendees": [],
            "club_name_raw": None, "session_no": None}
    text = (page.extract_text() or "").replace("\u00a0", " ")

    m = TITLE_RE.search(text)
    if m:
        name = m.group(1).strip()
        head["club_name_raw"] = None if norm_label(name) in PLACEHOLDER else name
        head["session_no"] = int(m.group(2))
    else:
        m = re.search(r"제\s*(\d+)\s*차", text)
        head["session_no"] = int(m.group(1)) if m else None

    # 회의 일시: 라벨 위치와 무관하게 첫 '0000년 0월 0일'
    m = DATE_RE.search(text)
    if m:
        head["date_raw"] = m.group(0)

    m = re.search(r"장\s*소\s+(.+?)\s+작\s*성\s*자", text)
    if m:
        head["location"] = m.group(1).strip()

    m = re.search(r"작\s*성\s*자\s+([가-힣]{2,4})", text)
    if m:
        head["author"] = m.group(1)

    # 성원확인 격자: 모든 행에서 이름만 모은다 (첫 행부터 이름일 수 있다)
    seen = set()
    for table in page.extract_tables():
        for row in table:
            for c in row or []:
                v = (c or "").strip()
                if not v or v in seen or norm_label(v) in HEADER_LABELS:
                    continue
                if head["location"] and norm_label(v) == norm_label(head["location"]):
                    continue                    # 헤더가 표로 잡힐 때 '디스코드' 같은 장소가 이름으로 섞이는 것 방지
                if NAME_RE.fullmatch(v):
                    seen.add(v)
                    head["attendees"].append(v)
    return head


def parse_body(pdf):
    """표 밖 텍스트를 섹션별 안건과 일정 공유로 나눈다"""
    lines = []
    for page in pdf.pages:
        for ln in (page.extract_text() or "").split("\n"):
            ln = INLINE_LABEL.sub("", ln).strip()
            if not ln or ln.isdigit():          # 쪽번호 제거
                continue
            lines.append(ln)

    sections = {k: [] for k in SECTIONS}
    schedule, current = [], None
    for ln in lines:
        m = SECTION_HEAD.match(ln)
        if m:
            current = m.group(1)
            if m.group(2).strip():
                sections[current].append(m.group(2).strip())
            continue
        if SCHEDULE_HEAD.match(ln):
            current = "_schedule"
            rest = SCHEDULE_HEAD.sub("", ln).strip()
            if rest:
                schedule.append(rest)
            continue
        if current == "_schedule":
            schedule.append(ln)
        elif current:
            sections[current].append(ln)

    sections = {k: "\n".join(v).strip() or None for k, v in sections.items()}
    agenda = "\n".join(f"{i}. {k}\n{v}" for i, (k, v) in enumerate(sections.items(), 1) if v)
    return agenda.strip(), sections, "\n".join(schedule).strip()


def extract(pdf_path: str) -> dict:
    records, failures = [], []

    with pdfplumber.open(pdf_path) as pdf:
        if not pdf.pages:
            return {"doc_type": DOC_TYPE, "records": [],
                    "failures": [{"page_no": None, "reason": "빈 PDF"}]}

        head = parse_header(pdf.pages[0])
        agenda, sections, schedule = parse_body(pdf)
        start, _end, ym = parse_date(head.get("date_raw"))

        rec = {
            # --- meetings 컬럼 ---
            "page_no": 1,                       # 파일 1개 = 회의 1건
            "meeting_date": start,
            "meeting_ym": ym,
            "session_no": head["session_no"],
            "location": clean_text(head.get("location")),
            "attendee_count": len(head["attendees"]),
            "agenda_body": clean_text(agenda),
            "agenda_sections": sections,        # {'보고안건': ..., '단위보고': ..., ...}
            "schedule_body": clean_text(schedule),

            # --- 컬럼 아님 ---
            "_meta": {
                "date_raw": head.get("date_raw"),
                "club_name_raw": head["club_name_raw"],   # None 이면 업로드 맥락으로 동아리 결정
                "page_count": len(pdf.pages),
            },
            # 개인정보: DB에 저장하지 않는다. 본문 마스킹용 이름 목록으로만 쓴다.
            "_pii": {"names": sorted(set(head["attendees"] + ([head["author"]] if head["author"] else [])))},
        }

    if not rec["agenda_body"]:
        failures.append({"page_no": 1, "reason": "회의 안건 본문을 찾지 못함"})
    elif not rec["meeting_date"]:
        failures.append({"page_no": 1, "reason": "회의 일시를 찾지 못함"})
    else:
        records.append(rec)

    return {"doc_type": DOC_TYPE, "records": records, "failures": failures}
