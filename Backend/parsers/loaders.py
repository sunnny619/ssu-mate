"""파일 형식(PDF·HWP·HWPX·DOCX)과 무관하게 문서를 '블록' 목록으로 읽는다.

블록은 문서에 나오는 순서대로
    {"kind": "text",  "text": "1. 사업 개요", "page": 1}
    {"kind": "table", "rows": [["사업명", "OO 경진대회"], ...], "page": 1}
이다. 섹션 나누기·값 추출은 이 블록만 보고 하므로 형식이 늘어도 뒤쪽 코드는 그대로다.
"""
import re
from collections import Counter
from pathlib import Path

SUPPORTED = {".pdf", ".hwp", ".hwpx", ".docx"}


class LoadError(Exception):
    """읽을 수 없는 문서 (암호화, 스캔본, 지원하지 않는 형식 등). 메시지가 failures 사유가 된다."""


def _clean_cell(v) -> str:
    return re.sub(r"[ \t]+", " ", (v or "").replace("\u00a0", " ")).strip()


def _clean_rows(rows):
    out = []
    for r in rows or []:
        cells = [_clean_cell(c) for c in (r or [])]
        if any(cells):
            out.append(cells)
    return out


# ── PDF ──────────────────────────────────────────────────────────────
def _load_pdf(path):
    import pdfplumber

    blocks, n_chars = [], 0
    with pdfplumber.open(path) as pdf:
        n_pages = len(pdf.pages)
        for page_no, page in enumerate(pdf.pages, 1):
            items = []
            tables = page.find_tables()
            boxes = [t.bbox for t in tables]
            for t in tables:
                rows = _clean_rows(t.extract())
                if rows:
                    items.append((t.bbox[1], {"kind": "table", "rows": rows, "page": page_no}))

            def outside(obj, boxes=boxes):
                cx = (obj["x0"] + obj["x1"]) / 2
                cy = (obj["top"] + obj["bottom"]) / 2
                return not any(x0 <= cx <= x1 and y0 <= cy <= y1 for x0, y0, x1, y1 in boxes)

            body = page.filter(lambda o: o.get("object_type") != "char" or outside(o)) if boxes else page
            for line in body.extract_text_lines():
                text = _clean_cell(line["text"])
                if text:
                    items.append((line["top"], {"kind": "text", "text": text, "page": page_no}))
            n_chars += len(page.chars)
            items.sort(key=lambda x: x[0])
            blocks.extend(b for _, b in items)
    if n_chars == 0:
        raise LoadError("추출할 텍스트 없음 (스캔본으로 보임, OCR 필요)")
    return _drop_page_noise(blocks, n_pages), {"format": "pdf", "page_count": n_pages}


def _drop_page_noise(blocks, n_pages):
    """쪽번호, 여러 페이지에 반복되는 머리말·꼬리말 제거"""
    if n_pages < 2:
        return [b for b in blocks if not (b["kind"] == "text" and re.fullmatch(r"[-–\s]*\d+[-–\s]*", b["text"]))]
    pages_with = Counter()
    for t in {(b["text"], b["page"]) for b in blocks if b["kind"] == "text"}:
        pages_with[t[0]] += 1
    repeated = {t for t, n in pages_with.items() if n >= max(2, n_pages // 2) and len(t) < 60}
    return [b for b in blocks
            if not (b["kind"] == "text"
                    and (b["text"] in repeated or re.fullmatch(r"[-–\s]*\d+[-–\s]*", b["text"])))]


# ── HWP / HWPX ───────────────────────────────────────────────────────
def _load_hwp(path):
    try:
        from hwp_hwpx_parser import Reader, ExtractOptions, TableStyle
    except ImportError as e:  # pragma: no cover
        raise LoadError("hwp-hwpx-parser 패키지가 필요함 (pip install hwp-hwpx-parser)") from e

    try:
        with Reader(str(path)) as r:
            if not r.is_valid:
                raise LoadError("한글 파일을 열 수 없음 (손상되었거나 HWP 5.0 이전 형식)")
            if r.is_encrypted:
                raise LoadError("암호가 걸린 한글 파일")
            text = r.extract_text(ExtractOptions(table_style=TableStyle.MARKDOWN))
            fmt = "hwpx" if str(r.file_type).endswith("HWPX") else "hwp"
    except LoadError:
        raise
    except Exception as e:                       # 라이브러리는 손상 파일에 ValueError 등을 던진다
        raise LoadError(f"한글 파일을 열 수 없음 ({type(e).__name__}: {e})") from e

    # 마크다운 표 줄('| a | b |')은 표 블록으로, 나머지는 문단 블록으로
    blocks, table = [], []
    for line in text.split("\n"):
        s = line.strip()
        if s.startswith("|") and s.endswith("|"):
            if not re.fullmatch(r"\|(\s*:?-{3,}:?\s*\|)+", s):     # 구분선 '| --- |' 제외
                table.append([c for c in s[1:-1].split("|")])
            continue
        if table:
            blocks.append({"kind": "table", "rows": _clean_rows(table), "page": None})
            table = []
        if s:
            blocks.append({"kind": "text", "text": _clean_cell(s), "page": None})
    if table:
        blocks.append({"kind": "table", "rows": _clean_rows(table), "page": None})
    if not blocks:
        raise LoadError("한글 파일에서 읽은 내용이 없음")
    return blocks, {"format": fmt, "page_count": None}


# ── DOCX ─────────────────────────────────────────────────────────────
def _load_docx(path):
    import docx
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    d = docx.Document(str(path))
    blocks = []
    for el in d.element.body.iterchildren():
        tag = el.tag.rsplit("}", 1)[-1]
        if tag == "p":
            p = Paragraph(el, d)
            t = _clean_cell(p.text)
            if t:
                style = (p.style.name or "") if p.style is not None else ""
                b = {"kind": "text", "text": t, "page": None}
                m = re.match(r"(?:Heading|제목)\s*(\d)", style)
                if m:
                    b["heading_level"] = int(m.group(1))
                blocks.append(b)
        elif tag == "tbl":
            rows = []
            for row in Table(el, d).rows:
                cells, prev = [], None
                for c in row.cells:                       # 가로 병합 셀은 같은 셀이 반복된다
                    if c._tc is prev:
                        continue
                    prev = c._tc
                    cells.append(c.text)
                rows.append(cells)
            rows = _clean_rows(rows)
            if rows:
                blocks.append({"kind": "table", "rows": rows, "page": None})
    if not blocks:
        raise LoadError("워드 파일에서 읽은 내용이 없음")
    return blocks, {"format": "docx", "page_count": None}


def load_blocks(path):
    """(blocks, meta) 를 돌려준다. 읽을 수 없으면 LoadError."""
    ext = Path(path).suffix.lower()
    if ext == ".pdf":
        return _load_pdf(path)
    if ext in (".hwp", ".hwpx"):
        return _load_hwp(path)
    if ext == ".docx":
        return _load_docx(path)
    if ext == ".doc":
        raise LoadError("구형 워드(.doc)는 지원하지 않음 — .docx 또는 PDF로 저장해서 올려 주세요")
    raise LoadError(f"지원하지 않는 파일 형식: {ext}")
