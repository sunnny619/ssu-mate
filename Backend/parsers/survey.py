"""만족도 조사 응답 파서 — CSV / XLSX (구글 설문·네이버 폼 내보내기 등)

열 이름이 설문마다 달라서, 열을 내용으로 판별한다.
  - 점수 열: 값 대부분이 1~10 사이 숫자 (머리글에 '만족', '점수', '평가'가 있으면 우선)
  - 서술형 열: 평균 글자 수가 긴 글 (머리글에 '의견', '건의', '개선', '좋았', '아쉬' 등)
  - 개인정보 열: 이름·학번·연락처·이메일 → 읽지 않는다
  - 응답 ID 열이 없으면 행 번호로 만든다
점수 평균은 여기서 코드로 계산한다 (LLM이 숫자를 만들지 않게).
서술형은 개인정보 패턴을 가린 뒤 레코드로 넘기고, 애로사항 분류는 다음 단계(LLM)에서 한다.
"""
import csv
import io
import re
from pathlib import Path

from .internal_doc import mask

DOC_TYPE = "survey_result"

PII_COL = re.compile(r"성\s*명|이\s*름|학\s*번|연락처|전화|휴대폰|e-?mail|이메일|주\s*소|계좌", re.I)
SKIP_COL = re.compile(r"타임스탬프|timestamp|제출\s*시각|응답\s*일시|일시$", re.I)
ID_COL = re.compile(r"^(응답\s*)?(id|번호|no\.?|response_id)$", re.I)
SCORE_HINT = re.compile(r"만족|점수|평가|score|추천")
NOT_SCORE = re.compile(r"기수|cohort|학년|year|연도|회차|횟수|번호|^\s*(척도|만점|scale)\s*$", re.I)
GROUP_COL = re.compile(r"program_key|사업\s*명|프로그램\s*명|사업\s*코드", re.I)
TEXT_HINT = re.compile(r"의견|건의|개선|좋았|아쉬|바라|자유|서술|기타|comment|free", re.I)
# 사업을 가리키는 열: 값이 길어도 서술형이 아니다 (응답을 사업에 연결하는 근거로 extra 에 남긴다)
META_COL = re.compile(r"program_?(name|year)|(사업|프로그램)\s*(명|연도)|연\s*도|기\s*수|cohort", re.I)
NUM = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(?:점)?\s*$")


def _read_rows(path):
    ext = Path(path).suffix.lower()
    if ext == ".csv":
        raw = Path(path).read_bytes()
        for enc in ("utf-8-sig", "cp949"):           # 엑셀에서 저장한 CSV는 cp949인 경우가 많다
            try:
                text = raw.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        else:
            raise ValueError("CSV 인코딩을 알 수 없음 (UTF-8 또는 CP949로 저장해 주세요)")
        return [r for r in csv.reader(io.StringIO(text))]
    if ext in (".xlsx", ".xlsm"):
        import openpyxl
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        ws = wb.worksheets[0]
        rows = [["" if v is None else str(v) for v in r] for r in ws.iter_rows(values_only=True)]
        wb.close()
        return rows
    raise ValueError(f"지원하지 않는 형식: {ext} (CSV 또는 XLSX)")


def classify_columns(header, rows):
    cols = {"id": None, "group": None, "scores": [], "texts": [], "pii": [], "other": []}
    for i, name in enumerate(header):
        if cols["group"] is None and GROUP_COL.search(name):
            cols["group"] = i
            continue
        vals = [r[i].strip() for r in rows if i < len(r) and r[i] and r[i].strip()]
        if PII_COL.search(name):
            cols["pii"].append(i)
            continue
        if SKIP_COL.search(name) or META_COL.search(name):
            cols["other"].append(i)
            continue
        if cols["id"] is None and ID_COL.match(name.strip()):
            cols["id"] = i
            continue
        nums = [float(NUM.match(v).group(1)) for v in vals if NUM.match(v)]
        numeric = vals and len(nums) >= 0.9 * len(vals)
        in_range = numeric and nums and max(nums) <= 10 and min(nums) >= 0
        if in_range and not NOT_SCORE.search(name) and (SCORE_HINT.search(name) or len(set(nums)) >= 3):
            cols["scores"].append(i)
            continue
        avg_len = sum(len(v) for v in vals) / len(vals) if vals else 0
        if not numeric and (TEXT_HINT.search(name) or avg_len >= 15):
            cols["texts"].append(i)
            continue
        cols["other"].append(i)
    return cols


def guess_scale(header_name, values):
    m = re.search(r"(\d+)\s*점\s*(?:만점|척도)|/\s*(\d+)", header_name or "")
    if m:
        return float(m.group(1) or m.group(2))
    top = max(values) if values else 0
    return 5.0 if top <= 5 else 7.0 if top <= 7 else 10.0


def extract(path: str, doc_type: str = DOC_TYPE) -> dict:
    try:
        rows = [r for r in _read_rows(path) if any((c or "").strip() for c in r)]
    except Exception as e:
        return {"doc_type": DOC_TYPE, "records": [], "failures": [{"page_no": None, "reason": str(e)}]}
    if len(rows) < 2:
        return {"doc_type": DOC_TYPE, "records": [], "failures": [{"page_no": None, "reason": "응답 행이 없음"}]}

    header, body = [h.strip() for h in rows[0]], rows[1:]
    cols = classify_columns(header, body)
    if not cols["scores"] and not cols["texts"]:
        return {"doc_type": DOC_TYPE, "records": [],
                "failures": [{"page_no": None, "reason": f"점수\u00b7서술형 열을 찾지 못함: {header}"}]}

    # 척도 '5' 같은 열이 따로 있으면 그것을 쓴다
    scale_col = next((i for i, h in enumerate(header) if re.fullmatch(r"(scale|척도|만점)", h, re.I)), None)

    records, failures = [], []
    for n, r in enumerate(body, 2):                       # 2 = 엑셀 기준 행 번호 (1행은 머리글)
        get = lambda i: (r[i].strip() if i is not None and i < len(r) and r[i] else "")
        scores = {}
        for i in cols["scores"]:
            m = NUM.match(get(i))
            if m:
                scores[header[i]] = float(m.group(1))
        texts = {header[i]: mask(get(i)) for i in cols["texts"] if get(i)}
        # 점수·서술형·ID·그룹이 아닌 열(사업명·연도·기수·제출 시각 등). 개인정보 열은 cols["pii"] 라 들어오지 않는다.
        extra = {header[i]: mask(get(i)) for i in cols["other"] if get(i)}
        if not scores and not texts:
            failures.append({"page_no": n, "reason": "빈 응답"})
            continue
        records.append({
            "page_no": n,                                  # 원본 행 번호 (출처 표시)
            "response_id": get(cols["id"]) or f"row{n}",
            "group": get(cols["group"]) or None,            # 한 파일에 여러 사업 응답이 섞인 경우
            "scores": scores,
            "free_texts": texts,
            "extra": extra,                                # {열 이름: 값} 사업에 연결할 근거 등
            "_meta": {"scale_raw": get(scale_col) if scale_col is not None else None},
        })

    summary = {}
    for g in sorted({rec["group"] for rec in records}, key=lambda x: x or ""):
        part = [rec for rec in records if rec["group"] == g]
        for i in cols["scores"]:
            vals = [rec["scores"][header[i]] for rec in part if header[i] in rec["scores"]]
            if not vals:
                continue
            raw = part[0]["_meta"]["scale_raw"]
            scale = float(raw) if scale_col is not None and NUM.match(raw or "") else guess_scale(header[i], vals)
            summary.setdefault(g or "_all", {})[header[i]] = {
                "n": len(vals), "mean": round(sum(vals) / len(vals), 2), "scale": scale}

    return {
        "doc_type": DOC_TYPE,
        "records": records,
        "failures": failures,
        "summary": summary,                                # {그룹: {점수 열: 응답 수·평균·척도}}, 그룹 열이 없으면 "_all"
        "columns": {"group": header[cols["group"]] if cols["group"] is not None else None,
                    "scores": [header[i] for i in cols["scores"]],
                    "texts": [header[i] for i in cols["texts"]],
                    "dropped_pii": [header[i] for i in cols["pii"]],
                    "ignored": [header[i] for i in cols["other"]]},
    }
