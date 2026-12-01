"""만족도 응답 → 사업 연결 (LLM 없이, 코드로).

survey_responses.extra 의 사업명, 연도, 기수를 programs(name, program_year, cohort)와 맞춰 program_id 를 채운다.
  - program_id 가 비어 있는 응답만 채운다 (--program 이나 사람이 정한 연결은 건드리지 않음)
  - 정확히 하나의 사업과 맞을 때만 채운다. 없거나 여럿이면 채우지 않고 목록으로 보고한다
  - 사업명은 공백, 기호, 대소문자 차이를 무시하고 비교한다 (orgs.norm 과 같은 규칙)
  - 기수 열이 없으면 1기로 본다 (programs.cohort 기본값과 같음). '2기' 같은 표기는 숫자만 읽는다
문서 1건 = 트랜잭션 1개.
"""
import re

from .orgs import norm

NAME_KEYS = ("program_name", "사업명", "프로그램명", "사업 명")
YEAR_KEYS = ("program_year", "연도", "사업연도", "사업 연도")
COHORT_KEYS = ("cohort", "기수")


def _first(extra, keys):
    for k in keys:
        if extra.get(k):
            return str(extra[k]).strip()
    return None


def _int(s):
    m = re.search(r"\d+", s or "")
    return int(m.group()) if m else None


def link_surveys(conn, dry_run=False) -> dict:
    programs = conn.execute("SELECT id, name, program_year, cohort FROM programs").fetchall()
    by_key = {}
    for pid, name, year, cohort in programs:
        by_key.setdefault((norm(name), year, cohort), []).append(pid)

    out = {"linked": 0, "already": 0, "unmatched": []}
    out["already"] = conn.execute("SELECT count(*) FROM survey_responses WHERE program_id IS NOT NULL").fetchone()[0]
    docs = [r[0] for r in conn.execute(
        "SELECT DISTINCT document_id FROM survey_responses WHERE program_id IS NULL ORDER BY 1")]
    for doc_id in docs:
        with conn.transaction():
            rows = conn.execute(
                """SELECT id, row_no, response_id, extra FROM survey_responses
                   WHERE document_id = %s AND program_id IS NULL ORDER BY row_no FOR UPDATE""", (doc_id,)).fetchall()
            for rid, row_no, response_id, extra in rows:
                name, year = _first(extra, NAME_KEYS), _int(_first(extra, YEAR_KEYS))
                cohort = _int(_first(extra, COHORT_KEYS)) or 1
                where = f"documents.id={doc_id} {row_no}행({response_id})"
                if not name or not year:
                    out["unmatched"].append(f"{where}: extra 에 사업명 또는 연도가 없음 {extra}")
                    continue
                hits = by_key.get((norm(name), year, cohort), [])
                if len(hits) != 1:
                    why = "맞는 사업이 없음" if not hits else f"사업이 {len(hits)}개와 맞음 {hits}"
                    out["unmatched"].append(f"{where}: {why} ({name}, {year}년, {cohort}기)")
                    continue
                conn.execute("UPDATE survey_responses SET program_id = %s WHERE id = %s", (hits[0], rid))
                out["linked"] += 1
            if dry_run:
                import psycopg
                raise psycopg.Rollback()
    return out
