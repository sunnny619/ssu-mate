# -*- coding: utf-8 -*-
"""SSU MATE 가상 데이터 생성기 (실제 연합회 양식 기준)

    python build.py                 # 전부 새로 생성 (out/ssu_mate_fake_data, PDF 렌더링에 google-chrome, pdftoppm 필요)
    python build.py --labels-only   # data/fake 의 PDF, CSV, manifest 는 그대로 두고
                                    # eval/labels.json, eval/expected_stats.json 만 다시 생성 (정답 수정용)

--labels-only 는 같은 순서로 같은 계산을 하고 파일 쓰기만 건너뛴다. 난수는 name(), next_url() 에서만 쓰므로
(seed 고정) 정답 수정이 없으면 기존 labels.json, expected_stats.json 과 바이트까지 같게 나와야 한다.

활동보고서: PDF 1개 = 동아리·월 1개, 1페이지 = 활동 1건 (일시/소속/활동장소/참여인원/활동내용/자료첨부)
회의록:     동아리 정기회의 "'동아리명' 제N차 회의록" (보고안건/단위보고/논의안건/기타안건 + 일정공유)
"""
import csv, datetime as dt, hashlib, html, json, random, re, shutil, subprocess, sys
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
from data_clubs import CLUBS, PROJECTS, REPORTS, REPORTS_V2, ROOMS, A
from data_minutes import CLUB_MEETINGS
from data_center import SURVEY, PROGRAMS, STAFF_NOTES, ABSTAIN_QUESTIONS, PLANNING_IDEAS

LABELS_ONLY = "--labels-only" in sys.argv
# --labels-only: 저장소의 data/fake (generator 의 부모 폴더) 에 있는 기존 파일을 읽기만 한다
ROOT = HERE.parent if LABELS_ONLY else HERE / "out" / "ssu_mate_fake_data"
TMP = HERE / "tmp_html"
random.seed(20261201)

UNION = "OO대학교 동아리연합회"
DISCLAIMER = "SSU MATE 개발·시연용 가상 데이터 — 실제 기관·인물·동아리와 무관"

TAXONOMY = {
    "topics": ["ai", "web_app", "design", "startup", "hardware", "security", "academic_etc", "non_tech"],
    "activity_types": ["project", "study", "event", "competition", "meeting", "other"],
    "roles": ["기획", "디자인", "개발", "데이터", "마케팅", "운영"],
    "startup_signals": {
        "launch": "서비스 출시·배포 (동아리 밖 사용자 대상)",
        "real_users": "실사용자 확보 (동아리 밖 사용자 수치)",
        "revenue_model": "수익 모델 논의",
        "startup_competition": "창업 대회 참가·수상 (실제 참가 시점)",
        "business_entity": "사업자·법인 언급",
    },
    "pain_points": {"people": "인력", "space": "공간", "funding": "자금", "mentoring": "멘토링",
                    "tech": "기술", "promotion": "홍보", "admin": "행정", "other": "기타"},
}

# ── 가짜 개인정보 ──
SUR = list("김이박최정강조윤장임한오서신권황안송류홍")
GIV = ["민준", "서연", "도윤", "하은", "지호", "수아", "예준", "지우", "시우", "서윤", "주원", "하린",
       "지훈", "채원", "건우", "다은", "현우", "유나", "우진", "소율", "태윤", "윤서", "준서", "가은"]


def name():
    return random.choice(SUR) + random.choice(GIV)


REPS = {k: {"h1": name(), "h2": name()} for k in CLUBS}
URL_SEQ = [1000]


def next_url():
    URL_SEQ[0] += random.randint(3, 17)
    return f"https://club-union.example.com/board/{URL_SEQ[0]}"


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def esc(s):
    return html.escape(str(s))


# ── 날짜 ──
def parse_period(period, atype):
    """'2026.03.06 ~ 2026.03.27 (매주 금 18:00)' → 회차별 [(시작, 끝)]"""
    ds = [dt.date(int(y), int(m), int(d)) for y, m, d in re.findall(r"(\d{4})\.(\d{2})\.(\d{2})", period)]
    if len(ds) >= 2 and "매주" in period and atype == "study":
        out, d = [], ds[0]
        while d <= ds[1]:
            out.append((d, d))
            d += dt.timedelta(days=7)
        return out
    if len(ds) >= 2:
        return [(ds[0], ds[1])]
    return [(ds[0], ds[0])]


def fmt_date(s, e):
    if s == e:
        return f"{s.year}년 {s.month}월 {s.day}일"
    return f"{s.year}년 {s.month}월 {s.day}일 ~ {e.month}월 {e.day}일"


def location_for(club, a, n_roles):
    if a.get("location"):
        return a["location"]
    t = a["activity_type"]
    if t == "competition":
        return "외부 대회장" if "경진대회" in a["title"] else "온라인"
    if t == "event":
        return "학생회관 대강당"
    if t == "project" and n_roles >= 3:
        rooms = [ROOMS[club], "미래관 205호", "디스코드(비대면)"]
        return "\n".join(f"{r} {rooms[i % 3]}" for i, r in enumerate(a["roles"]))
    if t == "project":
        return f"{ROOMS[club]}, 디스코드(비대면) 병행"
    if t == "other":
        return "동아리방"
    return ROOMS[club]


def expand_pages(club, month, acts, meetings):
    """보고서 활동 목록 → 페이지 목록 (스터디는 회차마다 1페이지, 정기회의는 '회의록 첨부' 페이지)"""
    pages = []
    for a in acts:
        sess = parse_period(a["period"], a["activity_type"])
        loc = location_for(club, a, len(a["roles"]))
        for k, (s, e) in enumerate(sess, 1):
            if k == 1:
                lines = a["sentences"]
            else:
                lines = [f"{a['title']} {k}회차"]
            pages.append({
                "date_start": s, "date_end": e, "location": loc,
                "participants_raw": a["participants_raw"], "participant_count": a["participant_count"],
                "lines": lines, "title": a["title"] + (f" {k}회차" if len(sess) > 1 else ""),
                "activity_type": a["activity_type"], "topics": a["topics"], "roles": a["roles"],
                "project": a["project"],
                "signals": [{"type": c, "evidence": a["sentences"][i]} for c, i in a["signals"]] if k == 1 else [],
                "note": a["note"] if k == 1 else None,
            })
    for m in meetings:
        d = dt.date.fromisoformat(m["date"])
        pages.append({
            "date_start": d, "date_end": d, "location": m["place"],
            "participants_raw": f"{m['n_attendees']}명", "participant_count": m["n_attendees"],
            "lines": ["운영진 정기회의", "*회의록 첨부"], "title": f"제{m['session_no']}차 정기회의",
            "activity_type": "meeting", "topics": [], "roles": [], "project": None, "signals": [],
            "note": "회의 내용은 첨부 회의록에서 읽는다",
        })
    pages.sort(key=lambda p: p["date_start"])
    return pages


# ── HTML → PDF ──
REPORT_CSS = """
@page { size: A4; margin: 14mm 15mm 12mm 15mm; }
body { font-family: 'Noto Sans CJK KR', sans-serif; color: #111; margin: 0; }
.sheet { page-break-after: always; }
.sheet:last-child { page-break-after: auto; }
h1 { font-size: 22pt; font-weight: 500; text-align: center; margin: 0 0 6px; letter-spacing: 2px;
     border-bottom: 3px solid #111; padding-bottom: 6px; }
table.f { border-collapse: collapse; width: 100%; font-size: 10.5pt; }
table.f th, table.f td { border: 1px solid #111; padding: 6px 8px; vertical-align: middle; line-height: 1.55; }
table.f th { width: 17%; font-weight: bold; text-align: center; letter-spacing: 3px; }
table.f td.date { text-align: center; letter-spacing: 1px; }
td.body { white-space: pre-line; word-break: break-all; }
.photo { height: 150px; margin: 6px auto; width: 70%; background: #d9d9d9; color: #777;
         display: flex; align-items: center; justify-content: center; font-size: 9pt; }
.footer { font-size: 18pt; text-align: center; border-top: 3px solid #111; margin-top: 6px; padding-top: 4px; }
.note { font-size: 7pt; color: #888; text-align: right; }
"""


def report_html(club, pages, rep, blank_date_page=None, blank_body_page=None, long_body_page=None):
    c = CLUBS[club]
    sheets = []
    for i, p in enumerate(pages):
        date_txt = "" if i == blank_date_page else fmt_date(p["date_start"], p["date_end"])
        body = "" if i == blank_body_page else "\n".join(p["lines"])
        if i == long_body_page:
            body = "\n".join(p["lines"] + LONG_BODY)
        photo_h = "" if i == long_body_page else "<div class='photo'>(활동 사진)</div>"
        body_h = "auto" if i == long_body_page else "190px"
        sheets.append(
            "<div class='sheet'><h1>동아리 활동보고서</h1><table class='f'>"
            f"<tr><th>일 시</th><td class='date'>{esc(date_txt)}</td></tr>"
            f"<tr><th rowspan='2'>소 속</th><td>동아리 명 : {esc(c['name'])}</td></tr>"
            f"<tr><td>대표자 : {esc(rep)}</td></tr>"
            f"<tr><th>활동 장소</th><td class='body'>{esc(p['location'])}</td></tr>"
            f"<tr><th>참여 인원</th><td>{esc(p['participants_raw'])}</td></tr>"
            f"<tr><th>활동 내용</th><td class='body' style='height:{body_h}'>{esc(body)}</td></tr>"
            f"<tr><th>자료 첨부</th><td>{photo_h}</td></tr>"
            f"</table><div class='footer'>{UNION}</div><div class='note'>{DISCLAIMER}</div></div>")
    return f"<html><head><meta charset='utf-8'><style>{REPORT_CSS}</style></head><body>{''.join(sheets)}</body></html>"


LONG_BODY = [f"{w}주차: 신규 가입자 {n}명, 거래 등록 {t}건, 문의 {q}건 처리" for w, n, t, q in
             [(1, 85, 140, 12), (2, 77, 132, 9), (3, 81, 139, 15), (4, 69, 129, 11)]] + [
    "주요 문의 유형: 거래 장소 안내, 판매 글 수정 방법, 가격 책정 기준",
    "운영 이슈: 같은 책을 여러 번 올리는 중복 게시글 정리 필요",
] + [f"학과별 가입 현황 {i}: {d} {n}명" for i, (d, n) in enumerate(
    [("경영학부", 64), ("컴퓨터학부", 51), ("전자정보공학부", 38), ("경제학과", 33), ("기계공학부", 29),
     ("화학공학과", 22), ("국어국문학과", 18), ("사회복지학부", 17), ("수학과", 15), ("법학과", 14),
     ("영어영문학과", 12), ("행정학부", 10)], 1)] + [
    "다음 달 계획: 판매자 후기 기능 추가, 학과별 교재 목록 연동, 오프라인 거래 장소 3곳 지정",
    "참고: 9월 출시 이후 주간 지표는 매주 월요일 팀 회의에서 공유함",
] + [f"9월 {d}일: 신규 가입 {8 + d % 7}명, 거래 등록 {15 + (d * 3) % 11}건" for d in range(1, 31)]

MIN_CSS = """
@page { size: A4; margin: 16mm 14mm 14mm 14mm; }
body { font-family: 'Noto Sans CJK KR', sans-serif; color: #111; font-size: 9.5pt; }
.head { display: flex; align-items: center; gap: 18px; margin: 0 0 16px 20px; }
.logo { width: 96px; height: 62px; border: 1px solid #999; color: #888; font-size: 8pt;
        display: flex; align-items: center; justify-content: center; }
.title { font-size: 19pt; font-weight: bold; letter-spacing: 1px; }
table.m { border-collapse: collapse; width: 100%; }
table.m > tbody > tr > th, table.m > tbody > tr > td { border-top: 1px dotted #333; border-bottom: 1px dotted #333;
        padding: 3px 6px; vertical-align: middle; }
table.m > tbody > tr > th { width: 12%; text-align: center; border-right: 1px dotted #333; font-weight: bold; }
.lbl { font-weight: bold; text-align: center; }
table.grid { border-collapse: collapse; width: 100%; }
table.grid td { border: 1px solid #555; text-align: center; padding: 1px 2px; height: 15px; width: 11%; }
.agenda { height: 210px; line-height: 1.7; }
.sched { height: 150px; }
.sec { font-weight: bold; margin-top: 8px; }
.pno { text-align: center; margin-top: 60px; }
.note { font-size: 7pt; color: #888; text-align: right; margin-top: 8px; }
"""


def minutes_html(m, club_display, writer, attendees):
    y, mo, d = (int(x) for x in m["date"].split("-"))
    cells = attendees + [""] * ((9 - len(attendees) % 9) % 9 + 9)
    grid = "".join("<tr>" + "".join(f"<td>{esc(c)}</td>" for c in cells[i:i + 9]) + "</tr>"
                   for i in range(0, min(len(cells), 27), 9))
    agenda = []
    for i, sec in enumerate(["보고안건", "단위보고", "논의안건", "기타안건"], 1):
        lines = m["sections"].get(sec) or []
        agenda.append(f"<div class='sec'>{i}. {sec}</div>" + "".join(f"<div>{esc(l)}</div>" for l in lines))
    sched = "".join(f"<div>{esc(s)}</div>" for s in m["schedule"])
    return (f"<html><head><meta charset='utf-8'><style>{MIN_CSS}</style></head><body>"
            f"<div class='note'>{DISCLAIMER}</div><div class='head'><div class='logo'>(학교 로고)</div>"
            f"<div class='title'>‘{esc(club_display)}’ 제{m['session_no']}차 회의록</div></div>"
            "<table class='m'><tbody>"
            f"<tr><th>회의<br>일시</th><td>{y}년 {mo}월 {d} 일</td><td class='lbl'>장소</td>"
            f"<td>{esc(m['place'])}</td><td class='lbl'>작성자</td><td>{esc(writer)}</td></tr>"
            f"<tr><th>성원확인</th><td colspan='5'><table class='grid'>{grid}</table></td></tr>"
            f"<tr><th>회의안건</th><td colspan='5' class='agenda'>{''.join(agenda)}</td></tr>"
            f"<tr><th>일정공유</th><td colspan='5' class='sched'>{sched}</td></tr>"
            f"</tbody></table><div class='pno'>1</div></body></html>")


DOC_CSS = """
@page { size: A4; margin: 18mm 16mm 16mm 16mm; }
body { font-family: 'Noto Sans CJK KR', sans-serif; font-size: 10pt; color: #111; }
h1 { font-size: 17pt; text-align: center; margin: 0 0 4px; }
.sub { text-align: center; font-size: 9.5pt; color: #444; margin: 0 0 14px; }
h2 { font-size: 12pt; margin: 16px 0 6px; }
table { border-collapse: collapse; width: 100%; margin: 0 0 10px; }
th, td { border: 1px solid #222; padding: 5px 7px; vertical-align: top; line-height: 1.5; }
th { background: #eee; font-weight: bold; text-align: center; white-space: nowrap; }
.label { width: 17%; }
p { line-height: 1.6; margin: 4px 0; }
ul, ol { margin: 4px 0 8px; padding-left: 20px; line-height: 1.6; }
.foot { margin-top: 18px; font-size: 8pt; color: #666; }
"""


def doc_page(title, body):
    return (f"<html><head><meta charset='utf-8'><title>{esc(title)}</title><style>{DOC_CSS}</style>"
            f"</head><body>{body}<p class='foot'>※ {DISCLAIMER}</p></body></html>")


def render(html_text, out_pdf):
    if LABELS_ONLY:              # PDF 는 이미 있다
        return
    TMP.mkdir(exist_ok=True)
    src = TMP / (out_pdf.stem + ".html")
    src.write_text(html_text, encoding="utf-8")
    out_pdf.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["google-chrome", "--headless", "--no-sandbox", "--disable-gpu",
                    "--no-pdf-header-footer", f"--print-to-pdf={out_pdf}", str(src)],
                   check=True, capture_output=True, timeout=120)


# ── 창업지원단 문서 ──
PROGRAM_TEXT = {
    "IDEA2025": {
        "target": "재학생 (개인 또는 3인 이내 팀)",
        "steps": ["9월: 참가 공고 및 신청 접수 (31팀 86명)",
                  "10월: 예선 서류 심사로 본선 12팀 선정, 본선 진출팀 대상 발표 코칭 2회",
                  "11월: 본선 발표 및 시상 (대상 1팀, 최우수 2팀, 우수 3팀)"],
        "results": ["수상 6팀에 총 상금 700만 원 지급",
                    "수상팀 중 3팀이 2026년 창업동아리로 등록",
                    "참가 아이템 분야: AI 11팀, 플랫폼·커머스 9팀, 사회문제 해결 6팀, 기타 5팀"],
    },
    "CLUB2025": {
        "target": "교내 등록 창업동아리 (선정 8개)",
        "steps": ["4월: 공고 및 선정 심사 (신청 13개 중 8개 선정)",
                  "5~11월: 동아리별 활동비 지원, 학기별 멘토링 2회",
                  "12월: 창업동아리 데모데이 및 성과 공유"],
        "results": ["시제품 제작 5건", "외부 창업 대회 수상 4건", "사업자등록 1건"],
    },
    "MENTOR2026H1": {
        "target": "예비 창업 재학생 및 창업동아리",
        "steps": ["5월 초: 참가 신청 접수 (17팀 42명)",
                  "5월 21일: 분야별 멘토 8명과 팀별 1:1 상담 (팀당 15분, 최대 2회)",
                  "6월: 상담 내용 기반 후속 자료(창업 준비 체크리스트) 배포"],
        "results": ["상담 총 31건 진행",
                    "멘토 분야: 비즈니스 모델 3명, 투자 2명, 마케팅 2명, AI 1명",
                    "후속 개별 멘토링 연결 6팀"],
    },
}


def won(n):
    return f"{n:,}원"


def result_html(key, sat_avg, n_resp):
    p, t = PROGRAMS[key], PROGRAM_TEXT[key]
    title = f"{p['year']} {p['name']}" + (f" ({p['cohort_label']})" if p.get("cohort_label") else "") + " 결과보고서"
    s, e = p["period"]
    period = s.replace("-", ". ") + "." if s == e else s.replace("-", ". ") + ". ~ " + e.replace("-", ". ") + "."
    rate = p["spent"] / p["budget"] * 100
    ov = ("<table>"
          f"<tr><th class='label'>사업명</th><td>{esc(p['name'])}</td></tr>"
          f"<tr><th>사업 기간</th><td>{period}</td></tr>"
          f"<tr><th>대상</th><td>{esc(t['target'])}</td></tr>"
          f"<tr><th>예산</th><td>{won(p['budget'])}</td></tr>"
          f"<tr><th>집행액</th><td>{won(p['spent'])} (집행률 {rate:.1f}%)</td></tr>"
          "</table>")
    g = "".join(f"<td>{v}명</td>" for v in p["grade"].values())
    gh = "".join(f"<th>{k}</th>" for k in p["grade"])
    c = "".join(f"<td>{v}명</td>" for v in p["college"].values())
    ch = "".join(f"<th>{k}</th>" for k in p["college"])
    body = (f"<h1>{esc(title)}</h1><p class='sub'>창업지원단 (가상)</p>"
            f"<h2>1. 사업 개요</h2>{ov}"
            f"<h2>2. 추진 내용</h2><ul>{''.join(f'<li>{esc(x)}</li>' for x in t['steps'])}</ul>"
            f"<h2>3. 참여 현황</h2><p>총 {p['participants']}명 ({p['teams']}팀)이 참여했다.</p>"
            f"<p>학년별 참여 인원</p><table><tr>{gh}</tr><tr>{g}</tr></table>"
            f"<p>단과대학별 참여 인원</p><table><tr>{ch}</tr><tr>{c}</tr></table>"
            f"<h2>4. 주요 성과</h2><ul>{''.join(f'<li>{esc(x)}</li>' for x in t['results'])}</ul>"
            f"<h2>5. 만족도 조사 결과</h2><p>응답자 {n_resp}명, 전체 만족도 평균 {sat_avg:.1f}점 (5점 만점). "
            f"서술형 응답은 별도 파일로 관리한다.</p>"
            f"<h2>6. 개선 사항</h2><ol>{''.join(f'<li>{esc(x)}</li>' for x in p['improvements'])}</ol>")
    return title, doc_page(title, body)


def plan_html():
    title = "2025 창업동아리 육성 지원사업 운영계획서"
    budget = [("동아리 활동비 지원", "8개 동아리 × 240만 원", 19_200_000),
              ("멘토링 운영", "멘토 수당 (학기 2회 × 8개 동아리)", 3_000_000),
              ("데모데이 운영", "장소·홍보·시상", 1_800_000)]
    rows = "".join(f"<tr><td>{a}</td><td>{b}</td><td>{won(c)}</td></tr>" for a, b, c in budget)
    rows += f"<tr><th colspan='2'>합계</th><th>{won(sum(x[2] for x in budget))}</th></tr>"
    sched = [("3월", "사업 공고"), ("4월", "신청 접수 및 선정 심사"), ("5~11월", "동아리 활동 및 멘토링"),
             ("12월", "데모데이 및 결과 보고")]
    srows = "".join(f"<tr><td>{a}</td><td>{b}</td></tr>" for a, b in sched)
    body = (f"<h1>{title}</h1><p class='sub'>창업지원단 (가상)</p>"
            "<h2>1. 목적</h2><p>교내 창업동아리의 아이템 검증과 시제품 제작을 지원해 실제 창업으로 이어지는 팀을 늘린다.</p>"
            "<h2>2. 지원 대상</h2><p>교내 등록 창업동아리 8개 내외 (사업 기간 2025년 4월 ~ 12월)</p>"
            "<h2>3. 지원 내용</h2><ul><li>동아리당 활동비 최대 240만 원</li><li>분야별 외부 멘토링 학기 2회</li>"
            "<li>연말 데모데이 발표 기회</li></ul>"
            f"<h2>4. 예산</h2><table><tr><th>항목</th><th>내역</th><th>금액</th></tr>{rows}</table>"
            f"<h2>5. 추진 일정</h2><table><tr><th class='label'>시기</th><th>내용</th></tr>{srows}</table>"
            "<h2>6. 성과 목표</h2><ul><li>시제품 제작 4건 이상</li><li>외부 창업 대회 수상 2건 이상</li>"
            "<li>참여자 만족도 4.0점 이상 (5점 만점)</li></ul>")
    return title, doc_page(title, body)


# ── 메인 ──
def main():
    if ROOT.exists() and not LABELS_ONLY:
        shutil.rmtree(ROOT)
    manifest, labels_docs, labels_acts, labels_meet = [], [], [], []

    def add_doc(path, source, doc_type, org, month, url, note="", org_in_doc=True, extra=None):
        rel = path.relative_to(ROOT).as_posix()
        row = {"file": rel, "source": source, "doc_type": doc_type,
               "org_name_upload": CLUBS[org]["name"] if org else "",
               "report_month": f"{month[0]}-{month[1]:02d}-01" if month else "",
               "original_url": url, "sha256": sha(path), "note": note}
        manifest.append(row)
        d = {"file": rel, "source": source, "doc_type": doc_type, "org": org,
             "org_name_in_document": (CLUBS[org]["name"] if org_in_doc else None) if org else None,
             "report_month": row["report_month"] or None, "original_url": url or None, "note": note or None}
        if extra:
            d.update(extra)
        labels_docs.append(d)
        return rel

    def page_labels(rel, org, pages, version=1, skip=()):
        for i, p in enumerate(pages):
            if i in skip:
                continue
            body = "\n".join(p["lines"])
            labels_acts.append({
                "doc": rel, "version": version, "org": org, "page_no": i + 1,
                "activity_date": p["date_start"].isoformat(), "activity_end_date": p["date_end"].isoformat(),
                "activity_month": p["date_start"].replace(day=1).isoformat(),
                "location": p["location"], "participant_raw": p["participants_raw"],
                "participant_count": p["participant_count"], "body": body,
                "llm": {"title_reference": p["title"], "activity_type": p["activity_type"],
                        "topics": p["topics"], "roles": p["roles"], "evidence_quote": p["lines"][0],
                        "startup_signals": p["signals"]},
                "project": p["project"], "note": p["note"]})

    meetings_by = defaultdict(list)
    for m in CLUB_MEETINGS:
        meetings_by[(m["club"], int(m["date"][5:7]))].append(m)

    # 1) 활동보고서
    report_urls, all_pages = {}, {}
    for (club, month), acts in sorted(REPORTS.items()):
        pages = expand_pages(club, month, acts, meetings_by.get((club, month), []))
        all_pages[(club, month)] = pages
        out = ROOT / "club_union" / "activity_reports" / f"{club}_2026-{month:02d}.pdf"
        rep = REPS[club]["h1" if month <= 8 else "h2"]
        render(report_html(club, pages, rep), out)
        url = next_url()
        report_urls[(club, month)] = url
        rel = add_doc(out, "club_union", "activity_report", club, (2026, month), url)
        page_labels(rel, club, pages)

    # 2) 회의록 (동아리 정기회의, 보고서의 '회의록 첨부' 페이지와 짝)
    for m in CLUB_MEETINGS:
        club, mo = m["club"], int(m["date"][5:7])
        attendees = []
        while len(attendees) < m["n_attendees"]:          # 같은 이름이 두 번 나오지 않게 (파서가 이름 중복을 합침)
            n = name()
            if n not in attendees:
                attendees.append(n)
        writer = attendees[0]
        disp = "동아리명" if m["title_placeholder"] else CLUBS[club]["name"]
        out = ROOT / "club_union" / "meeting_minutes" / f"{club}_{m['date']}.pdf"
        render(minutes_html(m, disp, writer, attendees), out)
        note = "제목의 동아리명이 양식 그대로 → 업로드 맥락으로 동아리 결정" if m["title_placeholder"] else ""
        rel = add_doc(out, "club_union", "meeting_minutes", club, (2026, mo), next_url(), note,
                      org_in_doc=not m["title_placeholder"],
                      extra={"attached_to_report": f"club_union/activity_reports/{club}_2026-{mo:02d}.pdf"})
        labels_meet.append({
            "doc": rel, "org": club, "org_resolved_by": "upload_context" if m["title_placeholder"] else "document",
            "meeting_date": m["date"], "session_no": m["session_no"], "location": m["place"],
            "attendee_count": m["n_attendees"],
            "sections": {k: "\n".join(v) for k, v in m["sections"].items()},
            "schedule": "\n".join(m["schedule"]),
            "pain_points": [{"org": club, "section": s, "category": v, "quote": m["sections"][s][i]}
                            for s, i, kind, v in m["labels"] if kind == "pain"],
            "startup_signals": [{"org": club, "section": s, "type": v, "evidence": m["sections"][s][i]}
                                for s, i, kind, v in m["labels"] if kind == "signal"],
        })

    # 3) 창업지원단
    center = ROOT / "startup_center"
    prog_labels = []
    for key, p in PROGRAMS.items():
        scores = [r[1] for r in SURVEY[key]]
        avg = round(sum(scores) / len(scores), 1)
        title, h = result_html(key, avg, len(scores))
        out = center / "programs" / f"{key}_result_report.pdf"
        render(h, out)
        rel = add_doc(out, "startup_center", "result_report", None, None, "", title, extra={"program": key})
        prog_labels.append({"key": key, "name": p["name"], "program_year": p["year"], "cohort": p["cohort"],
                            "cohort_label": p.get("cohort_label"),
                            "started_on": p["period"][0], "ended_on": p["period"][1],
                            "budget_krw": p["budget"], "spent_krw": p["spent"],
                            "actual_participants": p["participants"], "team_count": p["teams"],
                            "satisfaction_score": avg, "satisfaction_scale": 5,
                            "participant_stats": {"grade": p["grade"], "college": p["college"]},
                            "improvements": p["improvements"], "documents": [rel]})
    title, h = plan_html()
    out = center / "programs" / "CLUB2025_operation_plan.pdf"
    render(h, out)
    rel = add_doc(out, "startup_center", "operation_plan", None, None, "", title, extra={"program": "CLUB2025"})
    next(p for p in prog_labels if p["key"] == "CLUB2025")["documents"].insert(0, rel)

    if not LABELS_ONLY:
        with open(center / "survey_responses.csv", "w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(["response_id", "program_key", "program_name", "program_year", "cohort", "score", "scale",
                        "free_text"])
            for key, rows in SURVEY.items():
                p = PROGRAMS[key]
                for rid, sc, txt, _ in rows:
                    w.writerow([rid, key, p["name"], p["year"], p["cohort"], sc, 5, txt])
    add_doc(center / "survey_responses.csv", "startup_center", "survey_result", None, None, "", "만족도 서술형 응답 45건")
    if not LABELS_ONLY:
        with open(center / "staff_notes.csv", "w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(["note_id", "noted_on", "source_type", "content"])
            w.writerows([r[:4] for r in STAFF_NOTES])

    # 4) 경계 사례
    edge = ROOT / "edge_cases"
    edge_notes = []
    # 4-1 수정 제출본 (같은 게시글 URL, 내용 변경 → 새 버전)
    pages = expand_pages("codeitda", 5, REPORTS_V2[("codeitda", 5)], meetings_by[("codeitda", 5)])
    out = edge / "codeitda_2026-05_v2.pdf"
    render(report_html("codeitda", pages, REPS["codeitda"]["h1"]), out)
    rel = add_doc(out, "club_union", "activity_report", "codeitda", (2026, 5), report_urls[("codeitda", 5)],
                  "수정 제출본: 같은 original_url → 새 버전 저장, 이전 버전 is_current=false")
    page_labels(rel, "codeitda", pages, version=2)
    edge_notes.append((rel, "새 버전으로 저장. 스터디 인원 '10여 명'→'10명', 대동제 부스 페이지 추가"))
    # 4-2 바이트까지 같은 중복
    out = edge / "growup_2026-03_duplicate.pdf"
    if not LABELS_ONLY:
        shutil.copy(ROOT / "club_union/activity_reports/growup_2026-03.pdf", out)
    add_doc(out, "club_union", "activity_report", "growup", (2026, 3), report_urls[("growup", 3)],
            "원본과 바이트까지 같음 → 해시가 같으니 건너뜀")
    edge_notes.append((out.relative_to(ROOT).as_posix(), "건너뜀 (content_hash 중복)"))
    # 4-3 스캔본
    src = ROOT / "club_union/activity_reports/lockpick_2026-08.pdf"
    out = edge / "lockpick_2026-08_scanned.pdf"
    if not LABELS_ONLY:
        png = TMP / "scan"
        subprocess.run(["pdftoppm", "-r", "110", "-png", "-singlefile", str(src), str(png)], check=True)
        from PIL import Image
        img = Image.open(str(png) + ".png").convert("L").rotate(0.7, expand=True, fillcolor=255)
        img.save(out, "PDF", resolution=110)
    add_doc(out, "club_union", "activity_report", "lockpick", (2026, 8), next_url(), "이미지만 있는 스캔본")
    edge_notes.append((out.relative_to(ROOT).as_posix(), "실패 1건: 일시 항목을 찾지 못함 (텍스트 없음 → OCR 대상)"))
    # 4-4 빈 칸
    pages = all_pages[("pixel", 4)]
    out = edge / "pixel_2026-04_blank_fields.pdf"
    render(report_html("pixel", pages, REPS["pixel"]["h1"], blank_date_page=0, blank_body_page=1), out)
    rel = add_doc(out, "club_union", "activity_report", "pixel", (2026, 4), next_url(),
                  "1페이지 일시 빈 칸, 2페이지 활동 내용 빈 칸")
    edge_notes.append((rel, "실패 2건: 1페이지 일시 빈 칸, 2페이지 활동 내용 빈 칸 → 레코드 0건, 문서는 failed"))
    # 4-5 두 페이지에 걸친 활동 내용
    pages = all_pages[("growup", 9)]
    idx = next(i for i, p in enumerate(pages) if p["signals"])
    out = edge / "growup_2026-09_long_body.pdf"
    render(report_html("growup", pages, REPS["growup"]["h2"], long_body_page=idx), out)
    rel = add_doc(out, "club_union", "activity_report", "growup", (2026, 9), next_url(),
                  "출시 보고 페이지의 활동 내용이 길어 다음 페이지로 넘어감")
    edge_notes.append((rel, f"넘어간 페이지는 실패가 아니라 {idx + 1}페이지 레코드 본문에 이어 붙임 (레코드 수는 원본과 같음)"))
    # 4-6 해를 넘기는 기간
    winter = [A("동계 합숙 스터디", "스터디", "study", ["security"], ["개발"], "9명", 9,
                "2025.12.29 ~ 2026.01.03",
                ["겨울방학 리버싱 합숙 스터디 진행함.", "6일간 실습 문제 30개 풀이함."], "", None)]
    pages = expand_pages("lockpick", 12, winter, [])
    out = edge / "lockpick_2025-12_cross_year.pdf"
    render(report_html("lockpick", pages, REPS["lockpick"]["h2"]), out)
    rel = add_doc(out, "club_union", "activity_report", "lockpick", (2025, 12), next_url(),
                  "일시 '2025년 12월 29일 ~ 1월 3일'")
    edge_notes.append((rel, "activity_date 2025-12-29, activity_end_date 2026-01-03 (해 넘김)"))

    # manifest
    if not LABELS_ONLY:
        with open(ROOT / "manifest.csv", "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(manifest[0].keys()))
            w.writeheader()
            w.writerows(manifest)

    # 5) 정답 라벨
    survey_labels = [{"response_id": rid, "program": key, "mentioned_month": None,
                      "pain_points": [{"category": c, "quote": txt} for c in cats]}
                     for key, rows in SURVEY.items() for rid, _, txt, cats in rows]
    note_labels = [{"note_id": a, "noted_on": b, "source_type": c, "content": d,
                    "pain_points": [{"category": x, "quote": d} for x in e]} for a, b, c, d, e in STAFF_NOTES]
    # 정의(DEFINITIONS.md)에 맞춘 정답 수정: data_label_fixes.py (PDF 와 어긋나지 않게 정답을 쓸 때만 덮어씀)
    import data_label_fixes
    fix_rows = data_label_fixes.apply(labels_acts, labels_meet, survey_labels, note_labels)
    labels = {
        "_readme": ("가상 데이터의 정답. 파서 칸(page_no~body)은 파서 출력과 그대로 비교하고, "
                    "llm 아래 칸은 LLM 구조화 결과와 비교한다. 인용문은 마스킹 전 원문 기준."),
        "taxonomy": TAXONOMY,
        "organizations": [{"key": k, "name": v["name"], "aliases": v["aliases"], "org_type": "club",
                           "division": v["division"]} for k, v in CLUBS.items()],
        "documents": labels_docs,
        "projects": [{"key": k, "org": o, "title": t, "activity_type": at, "topics": tp}
                     for k, (o, t, at, tp) in PROJECTS.items()],
        "activities": labels_acts,
        "meetings": labels_meet,
        "programs": prog_labels,
        "survey_responses": survey_labels,
        "staff_notes": note_labels,
        "edge_cases": [{"file": a, "expected": b} for a, b in edge_notes],
    }
    ev = ROOT / "eval"
    ev.mkdir(exist_ok=True)
    (ev / "labels.json").write_text(json.dumps(labels, ensure_ascii=False, indent=2), encoding="utf-8")
    (ev / "LABEL_CHANGES.md").write_text(data_label_fixes.changes_markdown(fix_rows), encoding="utf-8")
    if not LABELS_ONLY:
        (ev / "abstain_questions.json").write_text(json.dumps(
            [{"id": a, "question": b, "why_no_answer": c} for a, b, c in ABSTAIN_QUESTIONS],
            ensure_ascii=False, indent=2), encoding="utf-8")
        (ev / "planning_ideas.json").write_text(json.dumps(PLANNING_IDEAS, ensure_ascii=False, indent=2),
                                                encoding="utf-8")

    # 6) 기대 집계 (기본 세트 = club_union 폴더, version 1)
    base = [a for a in labels_acts if a["version"] == 1 and a["doc"].startswith("club_union/")]
    mon = lambda a: int(a["activity_month"][5:7])
    unit = lambda a: (a["org"], a["project"] or re.sub(r"\s\d+회차$", "", a["llm"]["title_reference"]) + a["activity_month"])

    def topic_stats(months):
        acts = [a for a in base if mon(a) in months]
        pages, units, orgs = Counter(), defaultdict(set), defaultdict(set)
        for a in acts:
            for t in a["llm"]["topics"]:
                pages[t] += 1
                units[t].add(unit(a))
                orgs[t].add(a["org"])
        return {t: {"pages": pages[t], "distinct_activities": len(units[t]), "orgs": len(orgs[t])}
                for t in sorted(pages, key=lambda t: (-len(orgs[t]), -len(units[t])))}

    pain_all, pain_src, pain_org = Counter(), defaultdict(Counter), defaultdict(Counter)
    for m in labels_meet:
        for p in m["pain_points"]:
            pain_all[p["category"]] += 1; pain_src["meeting_minutes"][p["category"]] += 1
            pain_org[CLUBS[p["org"]]["name"]][p["category"]] += 1
    for s in survey_labels:
        for p in s["pain_points"]:
            pain_all[p["category"]] += 1; pain_src["survey"][p["category"]] += 1
    for n in note_labels:
        for p in n["pain_points"]:
            pain_all[p["category"]] += 1; pain_src["staff_notes"][p["category"]] += 1
    watch = defaultdict(list)
    for a in base:
        for s in a["llm"]["startup_signals"]:
            watch[a["org"]].append({"type": s["type"], "month": a["activity_month"][:7], "doc": a["doc"],
                                    "page_no": a["page_no"], "evidence": s["evidence"]})
    for m in labels_meet:
        for s in m["startup_signals"]:
            watch[s["org"]].append({"type": s["type"], "month": m["meeting_date"][:7], "doc": m["doc"],
                                    "section": s["section"], "evidence": s["evidence"]})
    ai_units = {f"2026-{m:02d}": len({unit(a) for a in base if mon(a) == m and "ai" in a["llm"]["topics"]})
                for m in range(3, 12)}
    expected = {
        "_readme": ("기본 세트(club_union 폴더, 수정본 제외)에서 계산한 기대값. "
                    "pages는 페이지 수, distinct_activities는 같은 프로젝트·스터디를 하나로 센 수. 수요 집계는 후자로 한다."),
        "reports_submitted": {CLUBS[c]["name"]: [f"2026-{m:02d}" for (cc, m) in sorted(REPORTS) if cc == c] for c in CLUBS},
        "activity_pages": len(base),
        "meetings": len(labels_meet),
        "topic_stats_h1_2026-03_to_06": topic_stats(range(3, 7)),
        "topic_stats_h2_2026-09_to_11": topic_stats(range(9, 12)),
        "ai_distinct_activities_by_month": ai_units,
        "pain_points_total": dict(pain_all.most_common()),
        "pain_points_by_source": {k: dict(v.most_common()) for k, v in pain_src.items()},
        "pain_points_by_org": {k: dict(v.most_common()) for k, v in pain_org.items()},
        "startup_watchlist": {CLUBS[k]["name"]: {"signal_types": sorted({x["type"] for x in v}), "signals": v}
                              for k, v in watch.items()},
        "startup_hard_negatives": [{"org": a["org"], "doc": a["doc"], "page_no": a["page_no"],
                                    "title": a["llm"]["title_reference"], "why": a["note"]}
                                   for a in base if a["note"] and "hard negative" in a["note"]],
        "program_satisfaction": {p["key"]: p["satisfaction_score"] for p in prog_labels},
    }
    (ev / "expected_stats.json").write_text(json.dumps(expected, ensure_ascii=False, indent=2), encoding="utf-8")
    print("docs:", len(manifest), "activity pages:", len(labels_acts), "(base", len(base), ") meetings:", len(labels_meet))
    print("AI distinct by month:", ai_units)
    print("H1:", json.dumps(expected["topic_stats_h1_2026-03_to_06"], ensure_ascii=False))
    print("H2:", json.dumps(expected["topic_stats_h2_2026-09_to_11"], ensure_ascii=False))
    print("pain:", dict(pain_all.most_common()))
    print({k: v["signal_types"] for k, v in expected["startup_watchlist"].items()})


if __name__ == "__main__":
    main()
