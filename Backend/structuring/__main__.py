"""python -m structuring run | eval"""
import argparse
import logging
import sys

import psycopg

from ingest import config

from . import PROMPT_VERSION, safety

TARGET_ORDER = ["activities", "meetings", "surveys", "notes"]


def connect():
    return psycopg.connect(config.database_url(), autocommit=True)


def cmd_run(args) -> int:
    from .llm import GeminiClient
    from .runner import Runner, StopRun

    for w in safety.check_data_dir():                 # 실제 데이터면 여기서 멈춘다 (허용 시 경고만)
        print("경고:", w)
    names = TARGET_ORDER if args.target == "all" else [args.target]
    client = None
    if not args.dry_run:
        client = GeminiClient(on_retry=lambda code, d: print(f"  ({code}, {d:.1f}초 후 다시 시도)", flush=True))
        rate = f", 분당 {60 / client.limiter.interval:.0f}회 이하" if client.limiter.interval else ""
        print(f"모델 {client.model}, 프롬프트 {PROMPT_VERSION}{rate}, 요청 제한 시간 {client.timeout_s}초", flush=True)
    with connect() as conn:
        runner = Runner(conn, client, redo=args.redo, dry_run=args.dry_run, show_first=args.show_first,
                        printer=lambda x: print(x, flush=True), live=True)
        stopped = None
        try:
            runner.run(names, limit=args.limit)
        except StopRun as e:
            stopped = str(e)
        s = runner.stats
    if stopped:
        print(f"\n[중단] {stopped}. 처리된 것은 저장됨, 다시 실행하면 이어서 처리함")
    print(f"\n처리 {s.done}건, 건너뜀 {s.skipped}건 (이미 처리), 검수됨 {s.protected}건, 거부 {s.refused}건, "
          f"invalid {s.invalid}건, error {s.error}건")
    print(f"호출 {s.calls}회, 토큰 입력 {s.input_tokens:,} / 출력 {s.output_tokens:,} (출력은 생각 토큰 포함)"
          + (" (dry-run: 호출하지 않음)" if args.dry_run else ""))
    return 0


def cmd_eval(args) -> int:
    from .evaluate import write_report

    with connect() as conn:
        path, summary = write_report(conn, args.labels, version=args.version)
    print(summary)
    print(f"\n리포트: {path}")
    return 0


def build_parser():
    p = argparse.ArgumentParser(prog="python -m structuring", description="LLM 구조화 (사실 -> 해석)")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="LLM 으로 해석 칸 채우기")
    r.add_argument("--target", choices=TARGET_ORDER + ["all"], default="all")
    r.add_argument("--limit", type=int, help="대상 종류마다 처리할 최대 건수 (이미 처리한 것은 세지 않음)")
    r.add_argument("--dry-run", action="store_true", help="호출하지 않고 보낼 건수와 입력만 확인")
    r.add_argument("--redo", action="store_true", help="같은 입력으로 이미 처리한 대상도 다시 (검수된 대상은 여전히 건너뜀)")
    r.add_argument("--show-first", action="store_true", help="첫 호출의 시스템 프롬프트, 입력, 출력 원문을 출력")
    r.set_defaults(func=cmd_run)
    e = sub.add_parser("eval", help="DB 결과를 labels.json 과 비교한 리포트")
    e.add_argument("--labels", default=str(config.REPO_DIR / "data" / "fake" / "eval" / "labels.json"))
    e.add_argument("--version", default=PROMPT_VERSION)
    e.set_defaults(func=cmd_eval)
    return p


def main(argv=None) -> int:
    logging.getLogger("httpx").setLevel(logging.WARNING)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
