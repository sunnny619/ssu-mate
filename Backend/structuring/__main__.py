"""python -m structuring run | eval"""
import argparse
import logging
import sys

import psycopg

from ingest import config

from . import PROMPT_VERSION, safety

TARGET_ORDER = ["activities", "meetings", "surveys", "notes"]
DEFAULT_LABELS = str(config.REPO_DIR / "data" / "fake" / "eval" / "labels.json")


def projects_defaults():
    from .projects import MERGE_THRESHOLD, REVIEW_THRESHOLD
    return MERGE_THRESHOLD, REVIEW_THRESHOLD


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
    from .repeat import parse_labels, run_repeat, write_repeat

    label_sets = parse_labels(args.labels, DEFAULT_LABELS)
    if not args.repeat:
        with connect() as conn:
            path, summary = write_report(conn, label_sets[0][1], version=args.version, tag=args.tag, model=args.model)
        print(summary)
        print(f"\n리포트: {path}")
        return 0

    # --repeat N: 같은 설정으로 N번 처리(--redo)하고 회차마다 채점
    from .llm import GeminiClient
    from .runner import StopRun

    for w in safety.check_data_dir():
        print("경고:", w)
    client = GeminiClient(seed=args.seed,
                          on_retry=lambda code, d: print(f"  ({code}, {d:.1f}초 후 다시 시도)", flush=True))
    print(f"모델 {client.model}, 프롬프트 {args.version}, {args.repeat}회, seed {args.seed}", flush=True)
    with connect() as conn:
        try:
            res = run_repeat(conn, client, args.version, args.repeat, label_sets, tag=args.tag,
                             printer=lambda x: print(x, flush=True))
        except StopRun as e:
            print(f"\n[중단] {e}. 끝난 회차까지는 llm_runs 에 남아 있음")
            return 1
    path = write_repeat(res)
    for name in res["labels"]:
        agg = res["aggregate"][name]
        t, h = agg["분야 집합 일치율"], agg["hard negative 오탐"]
        print(f"[{name}] 분야 일치율 평균 {t['mean'] * 100:.1f}% ({t['min'] * 100:.1f}~{t['max'] * 100:.1f}), "
              f"hard negative {h['values']}")
    print(f"회차마다 답이 달라진 사례 {len(res['unstable'])}건")
    print(f"\n리포트: {path}")
    return 0


def cmd_table(args) -> int:
    from .repeat import scope_line, write_table

    cols = []
    for c in args.col:
        title, _, rest = c.partition("=")
        path, _, label = rest.rpartition(":")
        cols.append((title, path, label))
    scope = scope_line(args.scope_json, args.scope_labels) if args.scope_json else None
    path, text = write_table(cols, scope, out=args.out)
    print(text)
    print(f"리포트: {path}")
    return 0


def cmd_compare(args) -> int:
    from .compare import write_compare

    path, head = write_compare(args.a, args.b, args.labels, out=args.out)
    print(head)
    print()
    print(f"리포트: {path}")
    return 0


def cmd_group_projects(args) -> int:
    from . import projects

    with connect() as conn:
        res = projects.group_projects(conn, dry_run=args.dry_run, labels_path=args.labels,
                                      merge=args.merge, review=args.review)
    print(projects.render(res, dry_run=args.dry_run))
    return 0


def cmd_restore(args) -> int:
    from . import restore

    with connect() as conn:
        res = restore.restore(conn, args.prompt_version, args.run_label, dry_run=args.dry_run,
                              printer=lambda x: print(x, flush=True))
        print()
        print(restore.render_distribution(restore.version_distribution(conn)))
    bad = sum(len(r["missing"]) for r in res.values())
    if bad:
        print(f"\n경고: 그 회차에 ok 기록이 없어 되돌리지 못한 대상 {bad}건 (그대로 둠)")
    return 0


def cmd_rescore(args) -> int:
    from .repeat import parse_labels, rescore_runs, write_repeat

    label_sets = parse_labels(args.labels, DEFAULT_LABELS)
    with connect() as conn:
        res = rescore_runs(conn, args.prompt_version, args.run_label, label_sets, tag=args.tag,
                           printer=lambda x: print(x, flush=True))
    path = write_repeat(res)
    for name in res["labels"]:
        agg = res["aggregate"][name]
        t, h = agg["분야 집합 일치율"], agg["hard negative 오탐"]
        print(f"[{name}] 분야 일치율 평균 {t['mean'] * 100:.1f}% ({t['min'] * 100:.1f}~{t['max'] * 100:.1f}), "
              f"hard negative {h['values']}")
    print(f"마지막 회차({args.run_label[-1]})의 결과가 DB 에 남아 있음")
    print(f"리포트: {path}")
    return 0


def cmd_summarize_clubs(args) -> int:
    from tools.club_profiles import club_profiles

    from . import club_summaries

    for w in club_summaries.check_safety():
        print("경고:", w)
    client = None
    if not args.dry_run:
        from .llm import GeminiClient
        client = GeminiClient(on_retry=lambda code, d: print(f"  ({code}, {d:.1f}초 후 다시 시도)", flush=True))
    with connect() as conn:
        profiles = club_profiles(conn)
        s = club_summaries.summarize_clubs(conn, client, profiles, redo=args.redo, dry_run=args.dry_run,
                                           printer=lambda x: print(x, flush=True))
    print(f"\n요약 {s['done']}곳, 건너뜀 {s['skipped']} (같은 입력), 검수됨 {s['protected']}, 거부 {s['refused']}, "
          f"invalid {s['invalid']}, error {s['error']}; 호출 {s['calls']}회, 토큰 {s['input_tokens']:,}/{s['output_tokens']:,}")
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
    e.add_argument("--labels", action="append",
                   help="정답 파일. 여러 번 줄 수 있음: --labels new=<경로> --labels old=<경로> (기본: data/fake 정답)")
    e.add_argument("--repeat", type=int, default=0, help="같은 설정으로 N번 처리(--redo)하고 지표의 평균, 최소, 최대")
    e.add_argument("--seed", type=int, help="--repeat 때 seed 고정 (문서상 best effort, 기본은 무작위)")
    e.add_argument("--version", default=PROMPT_VERSION)
    e.add_argument("--tag", help="리포트 이름에 붙일 이름 (예: lite -> v1_lite_<날짜>.md)")
    e.add_argument("--model", help="토큰, 상태 집계를 이 모델의 llm_runs 기록으로 한정 (앞부분 일치)")
    e.set_defaults(func=cmd_eval)
    c = sub.add_parser("compare", help="eval 이 저장한 두 .json 을 비교한 리포트")
    c.add_argument("a")
    c.add_argument("b")
    c.add_argument("--labels", default=str(config.REPO_DIR / "data" / "fake" / "eval" / "labels.json"))
    c.add_argument("--out", help="저장할 .md (기본: reports/<버전>_compare_<날짜>.md)")
    c.set_defaults(func=cmd_compare)
    tb = sub.add_parser("table", help="반복 실행 결과(.json) 여러 개를 비교표 하나로")
    tb.add_argument("--col", action="append", required=True, help="'열 이름=<repeat json>:<정답 세트 이름>'")
    tb.add_argument("--scope-json", help="대조 범위 변경 영향을 볼 예전 eval 예측 json")
    tb.add_argument("--scope-labels", help="그 예측을 채점할 정답 파일")
    tb.add_argument("--out")
    tb.set_defaults(func=cmd_table)
    g = sub.add_parser("group-projects", help="같은 프로젝트, 스터디의 여러 페이지를 club_projects 로 묶기 (LLM 없이)")
    g.add_argument("--dry-run", action="store_true", help="DB 를 바꾸지 않고 결과만 출력")
    g.add_argument("--labels", default=DEFAULT_LABELS, help="정답 파일 (있으면 지표 출력)")
    g.add_argument("--merge", type=float, default=projects_defaults()[0], help="같은 묶음으로 보는 유사도 기준값")
    g.add_argument("--review", type=float, default=projects_defaults()[1], help="이 이상 기준값 미만이면 검수 필요")
    g.set_defaults(func=cmd_group_projects)
    rs = sub.add_parser("restore", help="llm_runs 에 남은 출력으로 auto 결과를 되돌리기 (API 호출 없음)")
    rs.add_argument("--prompt-version", required=True, help="되돌릴 프롬프트 버전 (예: v1)")
    rs.add_argument("--run-label", required=True, help="llm_runs.run_label (예: v1-v1-20261201T1917-r3)")
    rs.add_argument("--dry-run", action="store_true", help="DB 를 바꾸지 않고 건수만 출력")
    rs.set_defaults(func=cmd_restore)
    rc = sub.add_parser("rescore", help="이미 한 반복 실행을 API 호출 없이 (새 정답으로) 다시 채점")
    rc.add_argument("--prompt-version", required=True)
    rc.add_argument("--run-label", action="append", required=True, help="회차의 run_label. 여러 번 줄 수 있음 (마지막이 DB 에 남음)")
    rc.add_argument("--labels", action="append", help="정답 파일 (이름=경로). 기본: data/fake 정답")
    rc.add_argument("--tag")
    rc.set_defaults(func=cmd_rescore)
    sc = sub.add_parser("summarize-clubs", help="동아리별 AI 활동 요약 3문장 (구조화된 데이터만 입력, club_summaries 에 저장)")
    sc.add_argument("--dry-run", action="store_true", help="호출하지 않고 대상만 출력")
    sc.add_argument("--redo", action="store_true", help="같은 입력이어도 다시 요약 (검수된 요약은 건드리지 않음)")
    sc.set_defaults(func=cmd_summarize_clubs)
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
