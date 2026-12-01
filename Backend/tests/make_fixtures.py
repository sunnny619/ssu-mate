"""테스트용 가상 문서 만들기 (실제 기관·인물과 무관한 가상 데이터)

    pip install python-hwpx python-docx openpyxl
    python tests/make_fixtures.py

같은 내용의 결과보고서를 HWPX·DOCX로, 구글 설문 내보내기 형태의 만족도 응답을 XLSX로 만든다.
PDF 픽스처(활동보고서·회의록·결과보고서)는 SSU MATE 가상 데이터 생성기에서 가져온 것이다.
"""
from pathlib import Path

OUT = Path(__file__).parent / "fixtures"

TITLE = "2026 캠퍼스 창업 부트캠프 결과보고서"
BLOCKS = [
    ("p", TITLE),
    ("p", "창업지원단 창업교육팀"),
    ("h", "Ⅰ. 사업 개요"),
    ("t", [["사업명", "캠퍼스 창업 부트캠프", "담당", "창업교육팀"],
           ["운영 기간", "2026. 3. 2. ~ 6. 19.", "대상", "재학생 예비창업팀"],
           ["예 산", "12,000천원", "집행액", "11,450천원"]]),
    ("h", "Ⅱ. 추진 내용"),
    ("h", "가. 교육 운영"),
    ("p", "○ 주 1회 창업 교육 12회 운영"),
    ("p", "- 비즈니스 모델, 고객 검증, 피칭"),
    ("h", "나. 팀 빌딩"),
    ("p", "○ 직군별 매칭 데이 2회 운영"),
    ("h", "Ⅲ. 참여 현황"),
    ("p", "○ 총 48명(14팀) 참여"),
    ("t", [["구분", "1학년", "2학년", "3학년", "4학년", "합계"],
           ["인원", "8명", "15명", "14명", "11명", "48명"]]),
    ("t", [["연번", "성명", "학번", "학과", "팀명"],
           ["1", "홍길동", "20231234", "경영학부", "가상팀"],
           ["2", "김가상", "20245678", "컴퓨터학부", "가상팀"]]),
    ("h", "Ⅳ. 만족도 조사 결과"),
    ("p", "○ 응답자 41명, 전체 만족도 4.3/5"),
    ("h", "Ⅴ. 향후 개선 방안"),
    ("p", "- 팀 빌딩 단계에서 개발자 매칭 지원 강화"),
    ("p", "- 교육 시간대를 저녁으로 조정 검토"),
    ("p", "(재학생 수업 시간과 겹친다는 의견 다수)"),
    ("p", "문의: 창업교육팀 담당자 bootcamp@example.ac.kr, 010-1234-5678"),
]


def make_hwpx(path):
    from hwpx import HwpxDocument
    doc = HwpxDocument.new()
    for kind, v in BLOCKS:
        if kind == "t":
            t = doc.add_table(len(v), len(v[0]))
            for i, row in enumerate(v):
                for j, cell in enumerate(row):
                    t.cell(i, j).set_text(cell)
        else:
            doc.add_paragraph(v)
    doc.save(str(path))


def make_docx(path):
    import docx
    d = docx.Document()
    for kind, v in BLOCKS:
        if kind == "t":
            t = d.add_table(rows=len(v), cols=len(v[0]))
            for i, row in enumerate(v):
                for j, cell in enumerate(row):
                    t.cell(i, j).text = cell
        elif kind == "h" and not v.startswith("가.") and not v.startswith("나."):
            d.add_heading(v, level=1)            # 워드 '제목 1' 스타일로도 섹션을 읽는지 확인
        else:
            d.add_paragraph(v)
    d.save(str(path))


def make_xlsx(path):
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["타임스탬프", "이름", "학번", "전반적으로 만족하셨나요? (5점 만점)", "교육 내용 만족도",
               "가장 좋았던 점", "아쉬웠던 점이나 개선 의견을 적어 주세요"])
    rows = [
        ("2026-06-20 10:01", "가상일", "20230001", 5, 4, "피칭 연습이 실전에 도움이 됐어요", ""),
        ("2026-06-20 10:05", "가상이", "20230002", 4, 4, "다른 학과 사람들과 팀을 만들 수 있었음",
         "개발자가 부족해서 시제품을 못 만들었습니다"),
        ("2026-06-20 10:09", "가상삼", "20230003", 4, 5, "", "수업 시간과 겹쳐서 빠진 회차가 많았어요"),
        ("2026-06-20 10:12", "가상사", "20230004", 5, 4, "멘토 피드백이 구체적이었다",
         "연락처 010-9999-0000 으로 후속 멘토링 받고 싶어요"),
        ("2026-06-20 10:20", "가상오", "20230005", 3, 3, "", ""),
        ("2026-06-20 10:25", "", "", None, None, "", ""),
    ]
    for r in rows:
        ws.append(list(r))
    wb.save(str(path))


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    make_hwpx(OUT / "bootcamp_result.hwpx")
    make_docx(OUT / "bootcamp_result.docx")
    make_xlsx(OUT / "bootcamp_survey.xlsx")
    print("written to", OUT)
