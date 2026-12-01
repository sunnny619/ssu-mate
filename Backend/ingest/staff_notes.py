"""담당자 메모 CSV → staff_notes.

열: note_id, noted_on, source_type, content (org_name 열이 있으면 동아리도 연결)
staff_notes 에는 유일 키가 없어서 (날짜, 출처 유형, 마스킹된 내용)이 같은 행이 있으면 건너뛴다.
note_id 는 저장하지 않는다 (메모마다 담는 칸이 없음, 출력에만 씀).
마스킹: 패턴(전화, 이메일, 학번)만. 메모 속 이름은 이름 목록이 없어 가리지 못한다 (masking.py 한계).
"""
import csv
from pathlib import Path

from .masking import mask_text


def ingest_staff_notes(conn, path, orgs=None, dry_run=False) -> dict:
    out = {"done": 0, "skipped": 0, "failed": 0, "lines": []}
    with open(Path(path), encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    for i, row in enumerate(rows, 2):                      # 2 = 머리글 다음 행
        ref = row.get("note_id") or f"row{i}"
        noted_on, source_type = (row.get("noted_on") or "").strip(), (row.get("source_type") or "").strip()
        content = mask_text((row.get("content") or "").strip())
        if not (noted_on and source_type and content):
            out["failed"] += 1
            out["lines"].append(f"[실패] {ref}: 날짜, 출처 유형, 내용 중 빈 칸이 있음")
            continue
        org_id = None
        if row.get("org_name") and orgs is not None:
            org_id = orgs.find(row["org_name"])
            if org_id is None:
                out["failed"] += 1
                out["lines"].append(f"[실패] {ref}: 동아리 '{row['org_name']}' 를 찾지 못함")
                continue
        try:
            with conn.transaction():
                dup = conn.execute(
                    "SELECT id FROM staff_notes WHERE noted_on = %s AND source_type = %s AND content = %s",
                    (noted_on, source_type, content)).fetchone()
                if dup:
                    out["skipped"] += 1
                    out["lines"].append(f"[건너뜀] {ref}: 중복 (staff_notes.id={dup[0]})")
                    continue
                nid = conn.execute(
                    "INSERT INTO staff_notes (noted_on, source_type, content, org_id, pii_masked) "
                    "VALUES (%s, %s, %s, %s, true) RETURNING id",
                    (noted_on, source_type, content, org_id)).fetchone()[0]
                out["done"] += 1
                out["lines"].append(f"[처리] {ref} #{nid}")
                if dry_run:
                    import psycopg
                    raise psycopg.Rollback()
        except Exception as e:  # 날짜 형식 오류 등: 그 행만 실패
            out["failed"] += 1
            out["lines"].append(f"[실패] {ref}: {type(e).__name__}: {e}")
    return out
