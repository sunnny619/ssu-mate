"""문서 종류에 맞는 파서로 넘겨주는 진입점

사용:
    from parsers import parse
    result = parse("5월_활동보고서.pdf", doc_type="activity_report")
    result = parse("2025_결과보고서.hwp")              # 종류를 주지 않으면 추정
    result = parse("만족도_응답.xlsx")

모든 파서는 { doc_type, records[], failures[] } 를 돌려준다.
  - activity_report : 동아리 활동보고서 (PDF, 1페이지 = 1레코드)
  - meeting_minutes : 동아리 정기회의 회의록 (PDF, 1파일 = 1레코드)
  - result_report / operation_plan / business_plan : 창업지원단 내부 문서 (PDF·HWP·HWPX·DOCX, 1파일 = 1레코드)
  - survey_result   : 만족도 응답 (CSV·XLSX, 1응답 = 1레코드, summary 에 점수 평균)
"""
from pathlib import Path

import pdfplumber

from . import activity_report, meeting_minutes, internal_doc, survey

CLUB_PARSERS = {
    activity_report.DOC_TYPE: activity_report,
    meeting_minutes.DOC_TYPE: meeting_minutes,
}
INTERNAL_TYPES = set(internal_doc.DOC_TYPES)
ALL_TYPES = set(CLUB_PARSERS) | INTERNAL_TYPES | {survey.DOC_TYPE}


def detect_doc_type(path: str):
    """파일 형식과 첫머리(제목)로 문서 종류를 추정한다.
    업로드 시 지정된 doc_type 과 다르면 검수 대상으로 넘기기 위해 사용."""
    ext = Path(path).suffix.lower()
    if ext in (".csv", ".xlsx", ".xlsm"):
        return survey.DOC_TYPE
    if ext == ".pdf":
        with pdfplumber.open(path) as pdf:
            head = (pdf.pages[0].extract_text() or "")[:300] if pdf.pages else ""
        compact = head.replace(" ", "")
        if "활동보고서" in compact:
            return activity_report.DOC_TYPE
        if "회의록" in compact:
            return meeting_minutes.DOC_TYPE
        return internal_doc.detect_kind(head)
    if ext in (".hwp", ".hwpx", ".docx"):
        try:
            blocks, _ = internal_doc.load_blocks(path)
        except internal_doc.LoadError:
            return None
        return internal_doc.detect_kind(" ".join(b.get("text", "") for b in blocks[:8]))
    return None


def parse(path: str, doc_type: str = None) -> dict:
    """doc_type 을 주지 않으면 문서에서 추정한다."""
    detected = detect_doc_type(path)
    if doc_type is None:
        doc_type = detected

    if doc_type in CLUB_PARSERS:
        result = CLUB_PARSERS[doc_type].extract(path)
    elif doc_type in INTERNAL_TYPES:
        result = internal_doc.extract(path, doc_type)
    elif doc_type == survey.DOC_TYPE:
        result = survey.extract(path)
    else:
        return {
            "doc_type": doc_type,
            "records": [],
            "failures": [{"page_no": None, "reason": f"지원하지 않는 문서 종류: {doc_type}"}],
        }

    # 지정된 종류와 문서 내용이 다르면 표시 (잘못 분류된 업로드 감지)
    if detected and detected != doc_type:
        result["type_mismatch"] = {"declared": doc_type, "detected": detected}

    return result


if __name__ == "__main__":
    import json, sys
    print(json.dumps(parse(sys.argv[1]), ensure_ascii=False, indent=2, default=str))
