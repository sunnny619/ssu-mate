"""창업지원단 문서 적재.

내부 문서(결과보고서, 운영계획서, 사업계획서) → programs 후보 + program_documents + participant_stats
만족도 응답 → survey_responses

사업 연결 규칙 (같은 사업명, 연도, 기수 = 같은 사업)
  1. 계획서(operation_plan, business_plan)의 참여 인원은 planned_participants 로 넣는다.
     internal_doc 파서는 문서 종류와 무관하게 actual_participants 로 주므로 여기서 칸을 고른다.
  2. 비어 있는 칸은 채운다.
  3. 이미 값이 있는 칸: 새 문서가 그 사업에 연결된 현재 버전 문서들보다 순위가 높으면 덮어쓴다
     (결과보고서 > 계획서). 순위가 같거나 낮으면 그대로 두고 값이 다르면 경고.
  4. programs.review_status 가 verified, corrected 면 어떤 값도 바꾸지 않고 경고만 남긴다
     (participant_stats 도 건드리지 않는다). 문서 연결(program_documents)은 한다.
"""
from decimal import Decimal

from psycopg.types.json import Jsonb

from .masking import mask_dict, mask_text

RANK = {"result_report": 2, "operation_plan": 1, "business_plan": 1}
PLAN_TYPES = {"operation_plan", "business_plan"}
PROGRAM_COLS = ["cohort_label", "purpose", "target_audience", "started_on", "ended_on", "budget_krw", "spent_krw",
                "planned_participants", "actual_participants", "team_count", "satisfaction_score",
                "satisfaction_scale", "satisfaction_respondents", "improvements"]
PROTECTED = {"verified", "corrected"}


class ProgramNotFound(Exception):
    pass


def program_values(doc_type, record) -> dict:
    """파서의 program_fields 에서 programs 칸 값만 꺼낸다 (근거 문장 등은 문서 raw_text 에 있다)."""
    v = {k: f["value"] for k, f in (record.get("program_fields") or {}).items() if f.get("value") is not None}
    if doc_type in PLAN_TYPES and "actual_participants" in v:
        v["planned_participants"] = v.pop("actual_participants")      # 규칙 1
    if record.get("improvements"):
        v["improvements"] = mask_text("\n".join(i["text"] for i in record["improvements"]))
    for k in ("purpose", "target_audience", "cohort_label"):
        if k in v:
            v[k] = mask_text(v[k])
    return v


def _same(old, new) -> bool:
    if isinstance(old, Decimal):
        return old == Decimal(str(new))
    return str(old) == str(new)


def raw_text(record) -> str | None:
    parts = []
    for s in record.get("sections") or []:
        if s["path"]:
            parts.append(" > ".join(s["path"]))
        parts += s["lines"]
        for rows in s["tables"]:
            parts += [" | ".join(c or "" for c in r) for r in rows]
    text = "\n".join(p for p in parts if p and p.strip())
    return mask_text(text) if text else None


def write_internal(conn, doc_id, doc_type, record, warnings) -> str:
    vals = program_values(doc_type, record)
    name, year = vals.get("name"), vals.get("program_year")
    if not name or not year:
        warnings.append("사업명 또는 연도를 찾지 못해 사업 후보를 만들지 않음 (담당자 입력 필요)")
        return "사업 연결 없음"
    cohort = vals.get("cohort") or 1          # 기수가 없으면 DB 기본값과 같은 1기로 본다

    row = conn.execute(
        f"SELECT id, review_status, {', '.join(PROGRAM_COLS)} FROM programs "
        "WHERE name = %s AND program_year = %s AND cohort = %s FOR UPDATE", (name, year, cohort)).fetchone()

    if row is None:
        cols = [c for c in PROGRAM_COLS if c in vals]
        pid = conn.execute(
            f"INSERT INTO programs (name, program_year, cohort, review_status{''.join(', ' + c for c in cols)}) "
            f"VALUES (%s, %s, %s, 'auto'{', %s' * len(cols)}) RETURNING id",
            [name, year, cohort] + [vals[c] for c in cols]).fetchone()[0]
        how, overwrite, protected = "새 사업 후보", True, False
    else:
        pid, status = row[0], row[1]
        current = dict(zip(PROGRAM_COLS, row[2:]))
        protected = status in PROTECTED
        linked_rank = conn.execute(
            """SELECT coalesce(max(CASE d.doc_type WHEN 'result_report' THEN 2
                                                 WHEN 'operation_plan' THEN 1 WHEN 'business_plan' THEN 1 ELSE 0 END), 0)
               FROM program_documents pd JOIN documents d ON d.id = pd.document_id
               WHERE pd.program_id = %s AND d.is_current AND d.id <> %s""", (pid, doc_id)).fetchone()[0]
        overwrite = RANK.get(doc_type, 0) > linked_rank
        updates = {}
        for c in PROGRAM_COLS:
            new, old = vals.get(c), current[c]
            if new is None or (old is not None and _same(old, new)):
                continue
            if protected:
                warnings.append(f"사업 #{pid} 는 {status} 상태라 바꾸지 않음: {c} {old} (문서 값 {new})")
            elif old is None or overwrite:
                updates[c] = new
            else:
                warnings.append(f"사업 #{pid} {c}: 기존 값 {old} 유지 (이 문서 값 {new}, 순위가 같거나 낮음)")
        if updates:
            conn.execute(f"UPDATE programs SET {', '.join(c + ' = %s' for c in updates)} WHERE id = %s",
                         list(updates.values()) + [pid])
        how = f"기존 사업에 연결 (칸 {len(updates)}개 갱신)" if not protected else f"기존 사업에 연결 ({status}, 값 변경 없음)"

    conn.execute("INSERT INTO program_documents (program_id, document_id) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                 (pid, doc_id))

    n_stats = 0
    stats = record.get("participant_stats") or {}
    if stats and protected:
        warnings.append(f"사업 #{pid} 가 검수 상태라 참여자 분포를 바꾸지 않음")
    elif stats:
        conflict = ("DO UPDATE SET count = EXCLUDED.count, document_id = EXCLUDED.document_id" if overwrite
                    else "DO NOTHING")
        for dim, counts in stats.items():
            if dim not in ("grade", "college"):
                continue
            for label, cnt in counts.items():
                if cnt is None:
                    continue
                conn.execute(
                    f"""INSERT INTO participant_stats (program_id, document_id, dimension, label, count)
                        VALUES (%s, %s, %s, %s, %s) ON CONFLICT (program_id, dimension, label) {conflict}""",
                    (pid, doc_id, dim, label, cnt))
                n_stats += 1
    return f"사업 #{pid} {how}, 참여자 분포 {n_stats}행"


def find_program(conn, program) -> int:
    name, year, cohort = program
    row = conn.execute("SELECT id FROM programs WHERE name = %s AND program_year = %s AND cohort = %s",
                       (name, year, cohort)).fetchone()
    if row is None:
        raise ProgramNotFound(f"--program 의 사업이 없음: {name} {year}년 {cohort}기")
    return row[0]


def write_survey(conn, doc_id, records, program) -> str:
    """program 이 없으면 program_id NULL. group_key, extra(사업명, 연도 등)로 나중에 연결할 수 있다."""
    pid = find_program(conn, program) if program else None
    for r in records:
        conn.execute(
            """INSERT INTO survey_responses (document_id, program_id, row_no, response_id, group_key,
                                             scores, free_texts, extra)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
            (doc_id, pid, r["page_no"], r.get("response_id"), r.get("group"), Jsonb(r.get("scores") or {}),
             Jsonb(mask_dict(r.get("free_texts"))), Jsonb(mask_dict(r.get("extra")))))
    return f"응답 {len(records)}건" + (f", 사업 #{pid} 에 연결" if pid else ", 사업 미연결 (program_id NULL)")
