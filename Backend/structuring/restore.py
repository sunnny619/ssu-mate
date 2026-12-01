"""llm_runs 에 남은 출력으로 auto 결과를 되돌린다 (API 호출 없음).

    python -m structuring restore --prompt-version v1 --run-label v1-v1-20261201T1917-r3 [--dry-run]

대상마다 (prompt_version, run_label) 의 status=ok 기록 중 마지막 출력을 골라, 같은 쓰기 코드(targets.*.write)로
DB 에 다시 넣는다. 검수된 행이 걸린 대상은 건드리지 않는다. 되돌린 대상마다 llm_runs 에
run_label='restore:<원래 run_label>' 기록을 남겨서 (같은 입력 해시, 모델, 출력), 같은 버전으로 run 을 다시 하면
건너뛰게 한다 (토큰은 NULL 이라 비용 합계에 들어가지 않는다).
해당 회차에 ok 기록이 없는 대상은 건드리지 않고 목록으로 알린다.
"""
import uuid
from collections import Counter

from psycopg.types.json import Jsonb

from . import prompts
from .runner import input_hash
from .targets import TARGETS
from .vocab import load_taxonomy

TARGET_ORDER = ["activities", "meetings", "surveys", "notes"]


def restore(conn, version, run_label, names=None, dry_run=False, printer=print):
    """→ {대상 이름: {"restored": n, "missing": [target_id], "protected": n, "changed_input": n}}"""
    taxonomy = load_taxonomy(conn)
    result = {}
    for name in names or TARGET_ORDER:
        t = TARGETS[name](taxonomy)
        rows = conn.execute(
            """SELECT DISTINCT ON (target_id) target_id, output, model, input_hash, attempts
               FROM llm_runs WHERE target_table = %s AND prompt_version = %s AND run_label = %s AND status = 'ok'
               ORDER BY target_id, id DESC""", (t.table, version, run_label)).fetchall()
        runs = {r[0]: r for r in rows}
        system = prompts.render(version, t.prompt, taxonomy)
        res = {"restored": 0, "missing": [], "protected": 0, "changed_input": 0}
        for it in t.load(conn):
            run = runs.get(it.target_id)
            if run is None:
                res["missing"].append(it.target_id)
                continue
            _, out, model, ihash, attempts = run
            if t.protected(conn, it):
                res["protected"] += 1
                continue
            if input_hash(model, system, it.payload) != ihash:
                res["changed_input"] += 1               # 그 실행 뒤 입력(본문, 프롬프트, 분류 목록)이 바뀜. 출력은 그대로 되돌린다
            if dry_run:
                res["restored"] += 1
                continue
            with conn.transaction():
                t.clear(conn, it)
                t.write(conn, it, out, model, version)
                conn.execute(
                    """INSERT INTO llm_runs (call_id, target_table, target_id, prompt_version, model, input_hash,
                                             status, output, attempts, run_label)
                       VALUES (%s, %s, %s, %s, %s, %s, 'ok', %s, %s, %s)""",
                    (uuid.uuid4(), t.table, it.target_id, version, model, ihash, Jsonb(out), attempts,
                     f"restore:{run_label}"))
            res["restored"] += 1
        result[name] = res
        printer(f"[{name}] 되돌림 {res['restored']}건, 그 회차 기록 없음 {len(res['missing'])}건, "
                f"검수됨 {res['protected']}건, 입력이 달라짐 {res['changed_input']}건"
                + (" (dry-run)" if dry_run else ""))
    return result


def version_distribution(conn) -> dict:
    """대상별 prompt_version 분포: llm_runs 의 대상별 마지막 기록, 그리고 결과 행(prompt_version 칸)."""
    last = Counter()
    for table, version, n in conn.execute("""
            SELECT target_table, prompt_version, count(*) FROM (
                SELECT DISTINCT ON (target_table, target_id) target_table, target_id, prompt_version
                FROM llm_runs WHERE status = 'ok' ORDER BY target_table, target_id, id DESC) x
            GROUP BY 1, 2"""):
        last[(table, version)] = n
    rows = {}
    q = {
        "활동 (activities)": "SELECT prompt_version, count(*) FROM activities WHERE structured_at IS NOT NULL GROUP BY 1",
        "회의 애로사항": "SELECT prompt_version, count(*) FROM pain_points WHERE meeting_id IS NOT NULL GROUP BY 1",
        "만족도 애로사항": "SELECT prompt_version, count(*) FROM pain_points WHERE survey_response_id IS NOT NULL GROUP BY 1",
        "메모 애로사항": "SELECT prompt_version, count(*) FROM pain_points WHERE staff_note_id IS NOT NULL GROUP BY 1",
        "창업 신호 (활동)": "SELECT prompt_version, count(*) FROM startup_signals WHERE activity_id IS NOT NULL GROUP BY 1",
        "창업 신호 (회의)": "SELECT prompt_version, count(*) FROM startup_signals WHERE meeting_id IS NOT NULL GROUP BY 1",
    }
    for label, sql in q.items():
        rows[label] = dict(conn.execute(sql).fetchall())
    return {"last_run": {f"{t}/{v}": n for (t, v), n in sorted(last.items())}, "rows": rows}


def render_distribution(d) -> str:
    lines = ["llm_runs 마지막 ok 기록의 prompt_version (대상 수):"]
    by_table = {}
    for key, n in d["last_run"].items():
        t, v = key.split("/")
        by_table.setdefault(t, {})[v] = n
    for t, vs in by_table.items():
        lines.append(f"  {t}: " + ", ".join(f"{v} {n}건" for v, n in sorted(vs.items())))
    lines.append("결과 행의 prompt_version (행 수):")
    for label, vs in d["rows"].items():
        lines.append(f"  {label}: " + (", ".join(f"{v} {n}건" for v, n in sorted(vs.items())) or "행 없음"))
    return "\n".join(lines)
