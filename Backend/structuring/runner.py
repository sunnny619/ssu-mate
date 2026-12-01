"""구조화 실행.

순서: 대상 불러오기 → 입력 해시 → 건너뛰기(이미 ok, 검수됨, 안전 검사) → --limit → 호출(묶음)
      → 검증 → 틀린 대상만 오류를 붙여 1번 다시 요청 → 대상별 트랜잭션으로 쓰기 + llm_runs 기록.

- 같은 (대상, prompt_version, input_hash) 가 ok 면 건너뛴다. --redo 면 다시 부른다.
  input_hash 는 요청 모델 ID + 렌더링된 시스템 프롬프트 + 그 대상의 입력이라,
  모델, 프롬프트, 분류 목록 중 하나라도 바뀌면 다시 처리된다.
  (모델은 응답의 model_version 이 아니라 요청한 ID: 호출 전에 건너뛸지 정해야 하므로)
- API 오류가 연속으로 max_errors 번 나면 멈춘다 (무료 한도, 서버 과부하에서 헛호출을 계속하지 않게).
- 다시 요청해도 틀리면 llm_runs 에 invalid 로 남기고 그 대상의 auto 결과는 지운 채 비워 둔다.
- API 오류(재시도 후에도 실패)는 llm_runs 에 error 로 남기고 기존 결과는 건드리지 않는다.
"""
import hashlib
import json
import uuid
from dataclasses import dataclass, field

import psycopg
from psycopg.types.json import Jsonb

from . import PROMPT_VERSION, prompts, safety
from .llm import LLMCallError, parse_json
from .targets import TARGETS
from .vocab import load_taxonomy

RETRY_NOTE = ("\n\n앞선 답에 아래 오류가 있었다. 오류를 고쳐 같은 형식으로 다시 답하라. "
              "인용은 입력 본문의 문장을 한 글자도 바꾸지 말고 그대로 복사한다.\n")


@dataclass
class Stats:
    done: int = 0
    skipped: int = 0          # 같은 입력으로 이미 ok
    protected: int = 0        # 검수된 행이 걸려 있음
    refused: int = 0          # 안전 검사 (마스킹 안 됨, DATA_DIR 밖)
    invalid: int = 0
    error: int = 0
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    lines: list = field(default_factory=list)


class StopRun(Exception):
    """연속 API 오류로 실행을 멈춤."""


def input_hash(model: str, system: str, payload: dict) -> str:
    h = hashlib.sha256()
    h.update(model.encode("utf-8") + b"\n")
    h.update(system.encode("utf-8"))
    h.update(json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8"))
    return h.hexdigest()


class Runner:
    def __init__(self, conn, client, version=PROMPT_VERSION, redo=False, dry_run=False, show_first=False,
                 printer=print, live=False, max_errors=3, run_label=None):
        self.conn, self.client, self.version = conn, client, version
        self.redo, self.dry_run, self.show_first = redo, dry_run, show_first
        self.print = printer
        self.live = live                                  # True 면 진행 줄을 바로 출력 (긴 실행에서 멈췄는지 보이게)
        self.taxonomy = load_taxonomy(conn)
        self.model_id = getattr(client, "model", None) or "dry-run"     # 해시에 넣는 요청 모델 ID
        self.max_errors, self._errors_in_row = max_errors, 0
        self.run_label = run_label                        # 반복 실행의 회차 (llm_runs.run_label)
        self.stats = Stats()
        self._shown = False

    # ── 진입점 ──
    def run(self, target_names, limit=None) -> Stats:
        for name in target_names:
            self.run_target(TARGETS[name](self.taxonomy), limit)
        return self.stats

    def run_target(self, t, limit):
        system = prompts.render(self.version, t.prompt, self.taxonomy)
        todo = []
        for it in t.load(self.conn):
            it.extra["hash"] = input_hash(self.model_id, system, it.payload)
            reason = safety.refuse_reason(it.pii_masked, it.file_path)
            if reason:
                self.stats.refused += 1
                self._log(f"[거부] {t.table}#{it.target_id}: {reason}")
                continue
            if not self.redo and self._already_ok(t, it):
                self.stats.skipped += 1
                continue
            reason = t.protected(self.conn, it)
            if reason:
                self.stats.protected += 1
                self._log(f"[검수됨, 건너뜀] {t.table}#{it.target_id}: {reason}")
                continue
            todo.append(it)
        if limit is not None:
            todo = todo[:limit]
        for unit in t.units(todo):
            self.run_unit(t, system, unit)

    def _already_ok(self, t, it) -> bool:
        """그 대상의 **마지막** 기록이 같은 버전, 같은 입력 해시로 ok 일 때만 건너뛴다.
        (예전 ok 기록만 보면, 다른 모델이 결과를 덮어쓴 뒤 원래 모델로 돌아왔을 때 덮어쓴 결과가 남는다)"""
        last = self.conn.execute(
            """SELECT prompt_version, input_hash, status FROM llm_runs WHERE target_table = %s AND target_id = %s
               ORDER BY id DESC LIMIT 1""", (t.table, it.target_id)).fetchone()
        return last == (self.version, it.extra["hash"], "ok")

    # ── 호출 1번 (+ 다시 요청 1번) ──
    def run_unit(self, t, system, items):
        user = json.dumps(t.build_input(items), ensure_ascii=False, indent=1, default=str)
        if self.dry_run:
            self._log(f"[dry-run] {t.label} {len(items)}건 (입력 {len(user)}자)")
            self._show(system, user, None)
            return
        call_id = uuid.uuid4()
        tokens = [0, 0]
        model = getattr(self.client, "model", None) or "unknown"

        def call(text, schema_items):
            nonlocal model
            res = self.client.generate(system, text, t.schema(schema_items))
            self.stats.calls += 1
            tokens[0] += res.input_tokens
            tokens[1] += res.output_tokens
            self.stats.input_tokens += res.input_tokens       # 합계는 호출한 곳에서 바로 센다
            self.stats.output_tokens += res.output_tokens
            model = res.model or model
            return res.text

        try:
            raw = call(user, items)
        except LLMCallError as e:
            self._record_all(t, items, call_id, "error", str(e), None, 1, model, tokens)
            self._errors_in_row += 1
            if self.max_errors and self._errors_in_row >= self.max_errors:
                raise StopRun(f"API 오류가 {self._errors_in_row}번 연속으로 나서 멈춤 (마지막: {e})")
            return
        self._errors_in_row = 0
        self._show(system, user, raw)
        outs, errors = self._check(t, items, raw)

        bad = [it for it in items if errors[it.target_id]]
        attempts = {it.target_id: 1 for it in items}
        if bad:
            msg = "\n".join(f"- {x}" for it in bad for x in errors[it.target_id])
            retry_user = json.dumps(t.build_input(bad), ensure_ascii=False, indent=1, default=str) + RETRY_NOTE + msg
            try:
                raw2 = call(retry_user, bad)
                outs2, errors2 = self._check(t, bad, raw2)
                for it in bad:
                    # 다시 요청한 답이 JSON 이 아니거나 형식이 틀리면 outs2 에 대상이 없다 (errors2 에는 있다)
                    outs[it.target_id], errors[it.target_id] = outs2.get(it.target_id), errors2[it.target_id]
                    attempts[it.target_id] = 2
            except LLMCallError as e:
                for it in bad:
                    errors[it.target_id] = [f"다시 요청 중 API 오류: {e}"]
                    attempts[it.target_id] = 2

        for n, it in enumerate(items):
            tok = tokens if n == 0 else [None, None]     # 묶음 호출의 토큰은 첫 행에만
            self._save(t, it, outs.get(it.target_id), errors[it.target_id], attempts[it.target_id],
                       call_id, model, tok)

    def _check(self, t, items, raw):
        """→ (대상별 출력, 대상별 오류 목록). 호출 전체에 걸린 오류는 모든 대상의 오류로 본다."""
        try:
            output = parse_json(raw)
        except ValueError as e:
            return {}, {it.target_id: [str(e)] for it in items}
        outs, unit_errors = t.split(output, items)
        errors = {}
        for it in items:
            out = outs.get(it.target_id)
            errors[it.target_id] = list(unit_errors) + (t.validate(it, out) if out is not None or
                                                         t.table == "activities" else [])
        return outs, errors

    # ── 쓰기 (대상 1건 = 트랜잭션 1개) ──
    def _save(self, t, it, out, errors, attempts, call_id, model, tokens):
        status = "invalid" if errors else "ok"
        try:
            with self.conn.transaction():
                if t.protected(self.conn, it):          # 호출하는 동안 사람이 검수했을 수도 있다
                    self.stats.protected += 1
                    return
                t.clear(self.conn, it)
                summary = t.write(self.conn, it, out, model, self.version) if status == "ok" else ""
                self._insert_run(t, it, call_id, status, "\n".join(errors) or None, out, attempts, model, tokens)
        except psycopg.Error as e:                      # DB CHECK 가 막은 경우 (예: 인용 비교 규칙 차이)
            msg = f"DB 거부 {type(e).__name__}: {(e.diag.message_primary if e.diag else None) or e}"
            with self.conn.transaction():
                t.clear(self.conn, it)
                self._insert_run(t, it, call_id, "invalid", msg, out, attempts, model, tokens)
            status, errors, summary = "invalid", [msg], ""
        if status == "ok":
            self.stats.done += 1
            self._log(f"[처리] {t.table}#{it.target_id}: {summary}"
                                    + (" (다시 요청 후 통과)" if attempts > 1 else ""))
        else:
            self.stats.invalid += 1
            self._log(f"[invalid] {t.table}#{it.target_id}: " + "; ".join(errors)[:300])

    def _record_all(self, t, items, call_id, status, error, out, attempts, model, tokens):
        for n, it in enumerate(items):
            with self.conn.transaction():
                self._insert_run(t, it, call_id, status, error, out, attempts, model,
                                 tokens if n == 0 else [None, None])
            self.stats.error += 1
            self._log(f"[error] {t.table}#{it.target_id}: {error[:200]}")

    def _insert_run(self, t, it, call_id, status, error, out, attempts, model, tokens):
        self.conn.execute(
            """INSERT INTO llm_runs (call_id, target_table, target_id, prompt_version, model, input_hash, status, error,
                                     output, attempts, input_tokens, output_tokens, run_label)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
            (call_id, t.table, it.target_id, self.version, model, it.extra["hash"], status, error,
             Jsonb(out) if out is not None else None, attempts, tokens[0], tokens[1], self.run_label))

    def _log(self, line):
        self.stats.lines.append(line)
        if self.live:
            self.print(line)

    def _show(self, system, user, raw):
        if self.show_first and not self._shown:
            self._shown = True
            self.print("=" * 30 + " 시스템 프롬프트 " + "=" * 30)
            self.print(system)
            self.print("=" * 30 + " 입력 (user) " + "=" * 30)
            self.print(user)
            if raw is not None:
                self.print("=" * 30 + " 출력 (원본 JSON) " + "=" * 30)
                self.print(raw)
            self.print("=" * 76)
