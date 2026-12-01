"""에이전트 루프.

1. 질문을 앞 대화 없이도 뜻이 통하게 다시 쓰고 유형(내부, 통계, 외부, 일반)을 정한다 (LLM 1회, 캐시).
2. 내부, 통계, 외부 질문이면 search_evidence 를 코드가 반드시 먼저 부른다 (LLM 이 안 불러도). 이 호출도 도구 호출 한도에 든다.
3. LLM 이 더 필요한 도구를 고른다 (function calling). 질문당 도구 호출은 강제 호출을 포함해 최대 MAX_TOOL_CALLS 번.
4. 근거 항목이 하나도 없으면 LLM 을 부르지 않고 "자료에 없습니다"와 필요한 자료 안내로 답한다 (abstain).
5. 근거만 주고 답변 JSON 을 받아 check.py 로 검사한다. 실패하면 이유를 붙여 1번 다시 받고, 그래도 실패한 문장은 뺀다.
외부 질문: 외부 검색은 아직 없다. "외부 검색은 아직 지원하지 않습니다."를 먼저 말하고 내부 근거만 쓴다.
같은 (다시 쓴 질문, 강제 검색 결과, 데이터 지문) 은 전체 결과를 캐시에서 돌려준다 (LLM 호출 없음).
"""
import json
import re
from dataclasses import dataclass, field

from . import PROMPT_VERSION, answer as ans
from . import check, prompts
from .cache import Cache, key_of
from .llm import Message
from .tools import REGISTRY, run_tool

MAX_TOOL_CALLS = 3
EXTERNAL_NOTICE = "외부 검색은 아직 지원하지 않습니다."
ABSTAIN_HEAD = "자료에 없습니다."
TYPES = ("내부", "통계", "외부", "일반")
_WORD = re.compile(r"[0-9A-Za-z가-힣]{2,}")


@dataclass
class Turn:
    question: str
    rewritten: str = ""
    qtype: str = ""
    answer: ans.Answer = field(default_factory=lambda: ans.Answer([], False))
    sources: list = field(default_factory=list)       # [{id, org, when, text, refs}]
    tool_log: list = field(default_factory=list)      # [{name, args, seconds, items, error}]
    usage: list = field(default_factory=list)         # [{purpose, model, input, output}]
    dropped: list = field(default_factory=list)       # [{text, reason}] 검사에서 뺀 문장
    cached: bool = False

    def to_dict(self) -> dict:
        return {"question": self.question, "rewritten": self.rewritten, "type": self.qtype,
                "answer": self.answer.to_dict(), "sources": self.sources, "tool_calls": self.tool_log,
                "usage": self.usage, "dropped": self.dropped, "cached": self.cached,
                "tokens": {"calls": len(self.usage), "input": sum(u["input"] for u in self.usage),
                           "output": sum(u["output"] for u in self.usage)}}

    @classmethod
    def from_dict(cls, d: dict) -> "Turn":
        a = ans.Answer([ans.Sentence(s["text"], s["tag"], s["source_ids"]) for s in d["answer"]["sentences"]],
                       d["answer"]["abstained"])
        return cls(d["question"], d["rewritten"], d["type"], a, d["sources"], d["tool_calls"], d["usage"], d["dropped"],
                   d.get("cached", False))


class Agent:
    def __init__(self, conn, client, cache: Cache | None = None, printer=None, max_tool_calls=MAX_TOOL_CALLS):
        self.conn, self.client = conn, client
        self.cache = cache or Cache(enabled=False)
        self.print = printer or (lambda x: None)
        self.max_tool_calls = max_tool_calls

    # ── LLM 호출 1회 (사용량 기록, 출력) ──
    def _llm(self, turn, purpose, system, messages, tools=None, schema=None):
        res = self.client.generate(purpose, system, messages, tools=tools, schema=schema)
        turn.usage.append({"purpose": purpose, "model": res.model, "input": res.input_tokens, "output": res.output_tokens})
        self.print(f"[LLM] {purpose}: 모델 {res.model}, 입력 {res.input_tokens:,} / 출력 {res.output_tokens:,} 토큰")
        return res

    def _fingerprint(self) -> str:
        row = self.conn.execute("""
            SELECT (SELECT count(*) FROM activities), (SELECT count(*) FROM meetings), (SELECT count(*) FROM staff_notes),
                   (SELECT count(*) FROM pain_points), (SELECT count(*) FROM startup_signals),
                   (SELECT coalesce(max(id), 0) FROM llm_runs), (SELECT count(*) FROM club_projects),
                   (SELECT count(*) FROM documents WHERE is_current)""").fetchone()
        return "-".join(str(x) for x in row)

    def _data_range(self):
        lo, hi = self.conn.execute("""SELECT min(activity_month), max(activity_month) FROM current_activities
                                      WHERE structured_at IS NOT NULL""").fetchone()
        return {"first": f"{lo:%Y-%m}" if lo else None, "last": f"{hi:%Y-%m}" if hi else None}

    # ── 1단계: 다시 쓰기 + 유형 ──
    def _rewrite(self, turn, question, history):
        key = key_of("rewrite", self.client.model, PROMPT_VERSION, history, question)
        hit = self.cache.get(key)
        if hit:
            return hit
        payload = json.dumps({"history": history, "question": question}, ensure_ascii=False)
        err, out = None, None
        for _ in range(2):
            text = payload if err is None else payload + prompts.RETRY_NOTE + err
            res = self._llm(turn, "rewrite", prompts.REWRITE_SYSTEM, [Message("user", text)], schema=prompts.REWRITE_SCHEMA)
            try:
                out = json.loads(res.text)
                if out.get("type") not in TYPES or not isinstance(out.get("rewritten"), str) or not out["rewritten"].strip():
                    raise ValueError("rewritten 이 비었거나 type 이 내부, 통계, 외부, 일반 중 하나가 아님")
                break
            except (ValueError, AttributeError) as e:
                err, out = str(e), None
        if out is None:                                        # 끝내 못 읽으면 원래 질문을 내부로 본다
            out = {"rewritten": question, "type": "내부", "keywords": []}
        kws = [k.strip() for k in out.get("keywords") or [] if isinstance(k, str) and k.strip()]
        if not kws and out["type"] != "일반":                    # 키워드가 없으면 질문의 단어로 대신한다
            kws = _WORD.findall(out["rewritten"])[:4]
        out = {"rewritten": out["rewritten"].strip(), "type": out["type"], "keywords": kws[:5],
               "start_month": out.get("start_month") or None, "end_month": out.get("end_month") or None}
        self.cache.put(key, out)
        return out

    # ── 도구 실행 (한도, 기록) ──
    def _call(self, turn, results, name, args):
        if len(turn.tool_log) >= self.max_tool_calls:
            turn.tool_log.append({"name": name, "args": args, "seconds": 0.0, "items": 0,
                                  "error": f"도구 호출 한도({self.max_tool_calls}회) 초과로 실행하지 않음"})
            return {"error": turn.tool_log[-1]["error"]}
        r = run_tool(self.conn, name, args)
        turn.tool_log.append({"name": name, "args": r.args, "seconds": round(r.seconds, 3), "items": len(r.items),
                              "error": r.error})
        self.print(f"[도구] {name} {json.dumps(r.args, ensure_ascii=False)} -> 항목 {len(r.items)}개, {r.seconds:.2f}초"
                   + (f", 오류: {r.error}" if r.error else ""))
        results.append(r)
        return r.for_llm()

    def ask(self, question: str, history: list | None = None) -> Turn:
        history = history or []
        turn = Turn(question=question)
        rw = self._rewrite(turn, question, history)
        turn.rewritten, turn.qtype = rw["rewritten"], rw["type"]
        results = []

        if turn.qtype != "일반":
            forced = {"keywords": rw["keywords"] or [turn.rewritten]}
            for k in ("start_month", "end_month"):
                if rw[k]:
                    forced[k] = rw[k]
            first = self._call(turn, results, "search_evidence", forced)
            ckey = key_of("turn", self.client.model, PROMPT_VERSION, turn.rewritten, turn.qtype, first, self._fingerprint())
            hit = self.cache.get(ckey)
            if hit:
                cached = Turn.from_dict(hit)
                cached.question, cached.cached, cached.usage = question, True, list(turn.usage)   # 이번 호출의 사용량만
                self.print("[캐시] 같은 질문, 같은 도구 결과: 저장된 답을 돌려줌")
                return cached
            self._tool_phase(turn, results, rw)
        else:
            ckey = None

        items = {i.id: i for r in results if not r.error for i in r.items}
        if turn.qtype != "일반" and not items:
            self._abstain(turn, rw["keywords"])
        else:
            self._answer(turn, items)
        turn.sources = _sources(turn.answer, items)
        if ckey:
            self.cache.put(ckey, turn.to_dict())
        return turn

    # ── 3단계: 필요한 도구를 LLM 이 고른다 ──
    def _tool_phase(self, turn, results, rw):
        defs = [{"name": t.name, "description": t.description, "schema": t.schema} for t in REGISTRY.values()]
        evidence = [i.for_llm() for r in results if not r.error for i in r.items]
        msgs = [Message("user", json.dumps({
            "question": turn.rewritten, "type": turn.qtype, "data_range": self._data_range(),
            "search_evidence": evidence, "tool_budget": self.max_tool_calls - len(turn.tool_log)}, ensure_ascii=False))]
        while len(turn.tool_log) < self.max_tool_calls:
            res = self._llm(turn, "tools", prompts.TOOLS_SYSTEM, msgs, tools=defs)
            if not res.calls:
                return
            msgs.append(Message("model", text=res.text, calls=res.calls, raw=res.raw))
            outs = [(c.name, self._call(turn, results, c.name, c.args)) for c in res.calls]
            msgs.append(Message("tool", results=outs))

    # ── abstain ──
    def _abstain(self, turn, keywords):
        s = []
        if turn.qtype == "외부":
            s.append(ans.Sentence(EXTERNAL_NOTICE, "일반", []))
        hint = ", ".join(keywords) if keywords else "이 질문"
        s.append(ans.Sentence(ABSTAIN_HEAD, "일반", []))
        s.append(ans.Sentence(f"{hint} 관련 동아리 활동보고서, 회의록, 담당자 메모가 등록되면 답할 수 있습니다.", "일반", []))
        turn.answer = ans.Answer(s, True)

    # ── 5단계: 답변 생성과 검사 ──
    def _answer(self, turn, items):
        payload = json.dumps({"question": turn.rewritten, "type": turn.qtype,
                              "evidence": [i.for_llm() for i in items.values()]}, ensure_ascii=False)
        err, answer = None, None
        for attempt in (1, 2):
            text = payload if err is None else payload + prompts.RETRY_NOTE + err
            res = self._llm(turn, "answer", prompts.ANSWER_SYSTEM, [Message("user", text)], schema=ans.SCHEMA)
            try:
                parsed = ans.parse(json.loads(res.text))
            except ValueError as e:
                err = f"- 형식 오류: {e}"
                continue
            answer = parsed                                    # 마지막으로 읽힌 답을 가진다 (두 번째가 깨져도 첫 답의 통과 문장은 살림)
            fails = check.check_sentences(answer.sentences, items, turn.rewritten)
            if not fails:
                err = None
                break
            err = "\n".join(f"- {i + 1}번 문장: {why}" for i, why in fails)
        if answer is None:
            self._abstain(turn, [])
            turn.dropped.append({"text": "(답변 전체)", "reason": err or "답변 형식 오류"})
            return
        fails = dict(check.check_sentences(answer.sentences, items, turn.rewritten))      # 최종 답을 다시 검사해 실패한 문장만 뺀다
        kept = []
        for i, s in enumerate(answer.sentences):
            if i in fails:
                turn.dropped.append({"text": s.text, "reason": fails[i]})
            else:
                kept.append(s)
        if turn.qtype == "외부":
            kept.insert(0, ans.Sentence(EXTERNAL_NOTICE, "일반", []))
        if not [s for s in kept if s.text != EXTERNAL_NOTICE]:
            self._abstain(turn, [])
            return
        turn.answer = ans.Answer(kept, answer.abstained)


def _sources(answer, items) -> list:
    seen, out = set(), []
    for s in answer.sentences:
        for sid in s.source_ids:
            if sid in items and sid not in seen:
                seen.add(sid)
                i = items[sid]
                out.append({"id": sid, "org": i.org, "when": i.when, "text": i.text, "refs": i.refs[:3]})
    return out
