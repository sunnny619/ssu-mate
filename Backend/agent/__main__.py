"""python -m agent ask "질문" [--json] [--no-cache]  -> 답변 + 출처 + 도구 호출 기록(이름, 인자, 걸린 시간) + 토큰 사용량"""
import argparse
import json
import sys

import psycopg

from ingest import config
from structuring import safety

from .cache import Cache
from .llm import ChatClient
from .loop import Agent, Turn
from .runs import DEFAULT_QUESTIONS, run_questions, save


def render(turn: Turn) -> str:
    t = turn.to_dict()
    lines = [f"질문: {turn.question}", f"다시 쓴 질문: {turn.rewritten} (유형: {turn.qtype})"
             + (" [캐시]" if turn.cached else ""), "", "답변" + (" (자료 부족으로 답하지 않음)" if turn.answer.abstained else "") + ":"]
    for s in turn.answer.sentences:
        src = f"  (출처: {', '.join(s.source_ids)})" if s.source_ids else ""
        lines.append(f"  [{s.tag}] {s.text}{src}")
    if turn.dropped:
        lines += ["", f"검사에서 뺀 문장 {len(turn.dropped)}건:"] + [f"  - {d['text']}  <- {d['reason']}" for d in turn.dropped]
    if turn.sources:
        lines += ["", "출처:"]
        for s in turn.sources:
            ref = s["refs"][0] if s["refs"] else {}
            where = " / ".join(x for x in (ref.get("doc"), f"p.{ref['page']}" if ref.get("page") else None, ref.get("where")) if x)
            lines.append(f"  {s['id']}  {s['org'] or '-'}  {where}")
    lines += ["", "도구 호출:"]
    for n, c in enumerate(turn.tool_log, 1):
        lines.append(f"  {n}. {c['name']} {json.dumps(c['args'], ensure_ascii=False)}  {c['seconds']:.2f}초, 항목 {c['items']}개"
                     + (", 인자 보정" if c.get("repaired") else "") + ("" if c.get("counted", True) else ", 한도에 세지 않음")
                     + (f"  오류: {c['error']}" if c["error"] else ""))
    tk = t["tokens"]
    lines.append(f"토큰: LLM 호출 {tk['calls']}회, 입력 {tk['input']:,} / 출력 {tk['output']:,}")
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m agent", description="챗봇 에이전트 코어")
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("ask", help="질문 하나에 답하기")
    a.add_argument("question")
    a.add_argument("--json", action="store_true", help="JSON 으로 출력")
    a.add_argument("--no-cache", action="store_true", help="캐시를 읽지도 쓰지도 않음")
    r = sub.add_parser("run-questions", help="기본 질문 5개를 순서대로 실제 API 로 돌려 저장 (429 가 나면 남은 질문은 건너뜀)")
    r.add_argument("--out", help="저장할 .json (기본: agent/runs/run_<시각>.json)")
    args = ap.parse_args(argv)
    for w in safety.check_data_dir():                       # 실제 데이터면 여기서 멈춘다 (허용 시 경고만)
        print("경고:", w, file=sys.stderr)
    if args.cmd == "run-questions":
        client = ChatClient(on_retry=lambda code, d: print(f"  ({code}, {d:.1f}초 후 다시 시도)", flush=True))
        with psycopg.connect(config.database_url(), autocommit=True) as conn:
            result = run_questions(conn, client, DEFAULT_QUESTIONS, printer=lambda x: print(x, flush=True))
        path = save(result, args.out)
        t = result["totals"]
        print(f"\n저장: {path}\n답한 질문 {t['questions_answered']}개, 건너뜀 {t['questions_skipped']}개, LLM 호출 {t['llm_calls']}회, "
              f"입력 {t['input']:,} / 출력 {t['output']:,} 토큰")
        return 0
    client = ChatClient(on_retry=lambda code, d: print(f"  ({code}, {d:.1f}초 후 다시 시도)", file=sys.stderr, flush=True))
    printer = None if args.json else (lambda x: print(x, flush=True))
    with psycopg.connect(config.database_url(), autocommit=True) as conn:
        agent = Agent(conn, client, cache=Cache(enabled=not args.no_cache), printer=printer)
        turn = agent.ask(args.question)
    print(json.dumps(turn.to_dict(), ensure_ascii=False, indent=1) if args.json else "\n" + render(turn))
    return 0


if __name__ == "__main__":
    sys.exit(main())
