"""에이전트 루프: 질문마다 LLM 호출 "계획 1회 + 답변 1회" (추가 호출은 질문당 최대 1회, 아래 EXTRA_CALLS).

1. 계획 호출 (LLM 1회, 캐시): 질문 다시 쓰기, 유형(내부, 통계, 외부, 추천, 일반), 검색 키워드, 도구 계획(인자 포함)을 JSON 으로 받는다.
2. 도구는 코드가 실행한다. 내부, 통계, 외부 질문이면 search_evidence 를 먼저 반드시 실행하고 (모델이 계획에 넣지 않아도),
   이어서 계획의 도구를 순서대로 실행한다. 질문당 실행은 강제 검색을 포함해 최대 MAX_TOOL_CALLS 번.
   인자 검증에 실패한 호출은 실행하지 않고 한도에 세지 않는다 (tools.run_tool 이 코드로 한 번 고쳐 본다). 같은 도구는 두 번까지만 시도.
3. 근거 항목이 하나도 없으면 (강제 검색과 SQL 도구 결과가 모두 비었을 때) LLM 을 부르지 않고 "자료에 없습니다"와 필요한 자료 안내로 답한다.
4. 답변 호출 (LLM 1회): 근거만 주고 답변 JSON 을 받아 check.py 로 검사한다. 실패하면 이유를 붙여 다시 생성하고 (추가 호출),
   추가 호출을 이미 썼으면 실패한 문장을 바로 뺀다. 그래도 실패한 문장은 뺀다.
외부 질문: 외부 검색은 아직 없다. "외부 검색은 아직 지원하지 않습니다."를 먼저 말하고 내부 근거만 쓴다.
같은 (다시 쓴 질문, 도구 결과, 데이터 지문) 은 전체 결과를 캐시에서 돌려준다 (답변 호출 없음).
호출 수: 보통 2회, 최대 3회 (계획 형식 오류 재요청 또는 답변 재생성 중 하나만, 합쳐서 1회).
"""
import json
import re
from dataclasses import dataclass, field

from . import PROMPT_VERSION, answer as ans
from . import check, prompts
from .cache import Cache, key_of
from .llm import Message
from .sanitize import sanitize
from .tools import PLANNABLE, run_tool

MAX_TOOL_CALLS = 3
EXTRA_CALLS = 1                  # 계획 형식 오류 재요청 + 답변 재생성을 합쳐 질문당 추가 호출 한도
MAX_ATTEMPTS_PER_TOOL = 2        # 같은 도구는 첫 시도 + 재시도 1번까지만
EXTERNAL_NOTICE = "외부 검색은 아직 지원하지 않습니다."
ABSTAIN_HEAD = "자료에 없습니다."
TYPES = ("내부", "통계", "외부", "추천", "일반")
RECOMMEND_TOOLS = ("trend_overview", "pain_point_stats", "startup_watchlist")      # 추천 유형: 코드가 정한 고정 계획 (모델이 고르지 않음)
_WORD = re.compile(r"[0-9A-Za-z가-힣]{2,}")


@dataclass
class Turn:
    question: str
    rewritten: str = ""
    qtype: str = ""
    answer: ans.Answer = field(default_factory=lambda: ans.Answer([], False))
    sources: list = field(default_factory=list)       # [{id, org, when, text, refs}]
    tool_log: list = field(default_factory=list)      # [{name, args, seconds, items, error, counted, repaired}]
    usage: list = field(default_factory=list)         # [{purpose, model, input, output, thinking}]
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
        a = ans.Answer([ans.Sentence(s["text"], s["tag"], s["source_ids"], s.get("proposal", False)) for s in d["answer"]["sentences"]],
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
    def _llm(self, turn, purpose, system, text, schema):
        res = self.client.generate(purpose, system, [Message("user", text)], schema=schema)
        turn.usage.append({"purpose": purpose, "model": res.model, "input": res.input_tokens, "output": res.output_tokens,
                           "thinking": getattr(res, "thinking", "")})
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

    # ── 1단계: 계획 (다시 쓰기 + 유형 + 키워드 + 도구 계획) ──
    @staticmethod
    def _read_plan(text):
        out = json.loads(text)
        if not isinstance(out, dict) or out.get("type") not in TYPES or not isinstance(out.get("rewritten"), str) \
                or not out["rewritten"].strip():
            raise ValueError("rewritten 이 비었거나 type 이 내부, 통계, 외부, 추천, 일반 중 하나가 아님")
        tools = out.get("tools") or []
        if not isinstance(tools, list) or not all(isinstance(t, dict) for t in tools):
            raise ValueError("tools 는 {name, start, end} 객체의 목록이어야 함")
        return out

    def _plan(self, turn, question, history, extra):
        key = key_of("plan", self.client.model, PROMPT_VERSION, history, question)
        hit = self.cache.get(key)
        if hit:
            return hit
        payload = json.dumps({"history": history, "question": question, "data_range": self._data_range()},
                             ensure_ascii=False)
        err, out = None, None
        for attempt in (1, 2):
            if attempt == 2:
                if extra[0] <= 0:
                    break
                extra[0] -= 1                                  # 형식 오류 재요청은 추가 호출 한도를 쓴다
            text = payload if err is None else payload + prompts.RETRY_NOTE + err
            res = self._llm(turn, "plan", prompts.PLAN_SYSTEM, text, prompts.PLAN_SCHEMA)
            try:
                out = self._read_plan(res.text)
                break
            except (ValueError, AttributeError) as e:
                err, out = str(e), None
        if out is None:                                        # 끝내 못 읽으면 원래 질문을 내부로 본다 (도구 계획 없음)
            return {"rewritten": question, "type": "내부", "keywords": _WORD.findall(question)[:4], "start_month": None,
                    "end_month": None, "tools": [], "fallback": True}
        kws = [k.strip() for k in out.get("keywords") or [] if isinstance(k, str) and k.strip()]
        if not kws and out["type"] != "일반":                    # 키워드가 없으면 질문의 단어로 대신한다
            kws = _WORD.findall(out["rewritten"])[:4]
        plan = {"rewritten": out["rewritten"].strip(), "type": out["type"], "keywords": kws[:5],
                "start_month": out.get("start_month") or None, "end_month": out.get("end_month") or None,
                "tools": [{"name": t.get("name"), "start": t.get("start") or None, "end": t.get("end") or None}
                          for t in out["tools"]]}
        self.cache.put(key, plan)
        return plan

    # ── 도구 실행 (한도, 검증 실패는 세지 않음, 기록) ──
    def _run(self, turn, results, attempts, name, args):
        executed = sum(1 for e in turn.tool_log if e["counted"])
        if attempts.get(name, 0) >= MAX_ATTEMPTS_PER_TOOL:
            turn.tool_log.append({"name": name, "args": args, "seconds": 0.0, "items": 0, "counted": False, "repaired": False,
                                  "error": f"{name} 는 두 번까지만 시도할 수 있어 실행하지 않음"})
            return
        if executed >= self.max_tool_calls:
            turn.tool_log.append({"name": name, "args": args, "seconds": 0.0, "items": 0, "counted": False, "repaired": False,
                                  "error": f"도구 호출 한도({self.max_tool_calls}회) 초과로 실행하지 않음"})
            return
        attempts[name] = attempts.get(name, 0) + 1
        r = run_tool(self.conn, name, args)
        turn.tool_log.append({"name": name, "args": r.args, "seconds": round(r.seconds, 3), "items": len(r.items),
                              "error": r.error, "counted": not r.invalid, "repaired": r.repaired})
        self.print(f"[도구] {name} {json.dumps(r.args, ensure_ascii=False)} -> 항목 {len(r.items)}개, {r.seconds:.2f}초"
                   + (", 인자 보정" if r.repaired else "") + (f", 오류: {r.error}" if r.error else ""))
        if not r.error:
            results.append(r)

    def ask(self, question: str, history: list | None = None) -> Turn:
        history = history or []
        turn = Turn(question=question)
        extra = [EXTRA_CALLS]
        plan = self._plan(turn, question, history, extra)
        turn.rewritten, turn.qtype = plan["rewritten"], plan["type"]
        results, attempts = [], {}

        if turn.qtype == "추천":                                  # 막연한 요청: 검색 없이 도구 3개를 고정 순서로 (도구 한도 3회 안)
            for name in RECOMMEND_TOOLS:
                self._run(turn, results, attempts, name, {})
        elif turn.qtype != "일반":
            args = {"keywords": plan["keywords"] or [turn.rewritten]}
            for k in ("start_month", "end_month"):
                if plan[k]:
                    args[k] = plan[k]
            self._run(turn, results, attempts, "search_evidence", args)       # 강제: 모델 계획과 상관없이 먼저
            seen = set()
            for t in plan["tools"]:
                name = t.get("name")
                targs = {k: t[k] for k in ("start", "end") if t.get(k)} if name == "pain_point_stats" else {}
                sig = (name, json.dumps(targs, sort_keys=True))
                if name not in PLANNABLE or sig in seen:                        # 검색은 이미 했고, 같은 계획은 한 번만
                    continue
                seen.add(sig)
                self._run(turn, results, attempts, name, targs)

        items = {i.id: i for r in results for i in r.items}
        ckey = None
        if turn.qtype != "일반":
            ckey = key_of("turn", self.client.model, PROMPT_VERSION, turn.rewritten, turn.qtype,
                          [(i.id, i.text) for i in items.values()], self._fingerprint())
            hit = self.cache.get(ckey)
            if hit:
                cached = Turn.from_dict(hit)
                cached.question, cached.cached, cached.usage = question, True, list(turn.usage)   # 이번 호출의 사용량만
                self.print("[캐시] 같은 질문, 같은 도구 결과: 저장된 답을 돌려줌")
                return cached
        if turn.qtype != "일반" and not items:
            self._abstain(turn, plan["keywords"])
        else:
            self._answer(turn, items, extra)
        ans.assign_tags(turn.answer.sentences, items)              # 태그는 코드가: 인용한 출처의 문서 종류
        for s in turn.answer.sentences:                            # 검사가 끝난 최종 문장에만 키보드로 칠 수 있는 문자로 바꾼다
            s.text = sanitize(s.text)
        turn.sources = _sources(turn.answer, items)
        if ckey:
            self.cache.put(ckey, turn.to_dict())
        return turn

    # ── abstain ──
    def _abstain(self, turn, keywords):
        s = []
        if turn.qtype == "외부":
            s.append(ans.Sentence(EXTERNAL_NOTICE, "일반", []))
        hint = ", ".join(keywords) if keywords else "이 질문"
        s.append(ans.Sentence(ABSTAIN_HEAD, "일반", []))
        s.append(ans.Sentence(f"{hint} 관련 동아리 활동보고서, 회의록, 담당자 메모가 등록되면 답할 수 있습니다.", "일반", []))
        turn.answer = ans.Answer(s, True)

    # ── 답변 생성과 검사 ──
    def _answer(self, turn, items, extra):
        payload = json.dumps({"question": turn.rewritten, "type": turn.qtype,
                              "evidence": [i.for_llm() for i in items.values()]}, ensure_ascii=False)
        err, answer = None, None
        for attempt in (1, 2):
            if attempt == 2:
                if extra[0] <= 0:
                    break                                       # 추가 호출을 이미 썼다: 실패한 문장은 아래에서 바로 뺀다
                extra[0] -= 1
            text = payload if err is None else payload + prompts.RETRY_NOTE + err
            res = self._llm(turn, "answer", prompts.ANSWER_SYSTEM, text, ans.SCHEMA)
            try:
                parsed = ans.parse(json.loads(res.text))
            except ValueError as e:
                err = f"- 형식 오류: {e}"
                continue
            for sent in parsed.sentences:
                if turn.qtype != "추천":
                    sent.proposal = False                      # 제안 표시는 추천 유형에서만 인정한다
            answer = parsed                                    # 마지막으로 읽힌 답을 가진다 (두 번째가 깨져도 첫 답의 통과 문장은 살림)
            fails = check.check_sentences(answer.sentences, items, turn.rewritten, need_src(turn, answer))
            if not fails:
                err = None
                break
            err = "\n".join(f"- {i + 1}번 문장: {why}" for i, why in fails)
        if answer is None:
            self._abstain(turn, [])
            turn.dropped.append({"text": "(답변 전체)", "reason": err or "답변 형식 오류"})
            return
        fails = dict(check.check_sentences(answer.sentences, items, turn.rewritten, need_src(turn, answer)))      # 최종 답을 다시 검사해 실패한 문장만 뺀다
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


def need_src(turn, answer) -> bool:
    """출처가 필요한 답인가: 일반 질문과 abstain 답(자료에 없다는 안내)은 출처 없는 문장을 허용한다."""
    return turn.qtype != "일반" and not answer.abstained


def _sources(answer, items) -> list:
    seen, out = set(), []
    for s in answer.sentences:
        for sid in s.source_ids:
            if sid in items and sid not in seen:
                seen.add(sid)
                i = items[sid]
                refs = [{**r, "where": sanitize(r.get("where") or "")} for r in i.refs[:4]]     # 라벨은 바꾸고, 원문 인용(text)은 그대로
                out.append({"id": sid, "org": sanitize(i.org), "when": i.when, "text": i.text, "refs": refs})
    return out
