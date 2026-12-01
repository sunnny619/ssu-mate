"""질문 여러 개를 순서대로 돌려 결과를 저장한다 (실제 API 실행용).

429 (하루 한도, 요청 한도)가 나면 남은 질문은 건너뛰고 거기까지의 결과를 저장한다 (재시도하지 않는다).
    python -m agent run-questions [--out 경로.json]
"""
import json
from datetime import datetime
from pathlib import Path

from structuring.llm import LLMCallError

from .cache import Cache
from .llm import QuotaExceeded
from .loop import Agent

DEFAULT_QUESTIONS = ["요즘 관심이 늘어난 분야는?", "반복되는 애로사항 TOP 3", "창업 가능성 있는 동아리는?",
                     "AI 창업 프로그램 기획 근거가 있어?", "학교 근처 맛집 알려줘"]
RUN_DIR = Path(__file__).resolve().parent / "runs"


def is_rate_limit(e: Exception) -> bool:
    return isinstance(e, QuotaExceeded) or (isinstance(e, LLMCallError) and "429" in str(e))


def run_questions(conn, client, questions=None, printer=print, cache=None) -> dict:
    questions = questions or DEFAULT_QUESTIONS
    agent = Agent(conn, client, cache=cache or Cache(enabled=False), printer=printer)
    out = {"model": getattr(client, "model", None), "started": datetime.now().isoformat(timespec="seconds"),
           "results": [], "skipped": [], "stopped": None}
    for n, q in enumerate(questions):
        try:
            turn = agent.ask(q)
        except LLMCallError as e:
            if not is_rate_limit(e):
                raise
            out["stopped"] = {"at": q, "reason": str(e)[:300]}
            out["skipped"] = questions[n:]                          # 지금 질문부터 모두 (답을 못 받았다)
            printer(f"[중단] 429: '{q}' 부터 {len(out['skipped'])}개 질문을 건너뜀 (거기까지의 결과는 저장)")
            break
        out["results"].append(turn.to_dict())
    tin = sum(r["tokens"]["input"] for r in out["results"])
    tout = sum(r["tokens"]["output"] for r in out["results"])
    out["totals"] = {"questions_answered": len(out["results"]), "questions_skipped": len(out["skipped"]),
                     "llm_calls": sum(r["tokens"]["calls"] for r in out["results"]), "input": tin, "output": tout}
    return out


def save(result: dict, path=None) -> Path:
    p = Path(path) if path else RUN_DIR / f"run_{datetime.now():%Y%m%dT%H%M%S}.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    return p
