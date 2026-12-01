"""python -m ingest <명령> ..."""
import argparse
import logging
import sys

import psycopg

from . import config
from .orgs import seed_orgs


def connect():
    return psycopg.connect(config.database_url(), autocommit=True)


def cmd_seed_orgs(args) -> int:
    with connect() as conn:
        out = seed_orgs(conn, args.labels)
    print(f"동아리 새로 등록 {out['orgs_new']}건, 별칭 {out['aliases_new']}건")
    for w in out["warnings"]:
        print("  경고:", w)
    return 0


def cmd_files(args) -> int:
    from .context import collect_jobs
    from .pipeline import Runner

    jobs, skipped = collect_jobs(args.target, args.manifest, org=args.org, source=args.source,
                                 doc_type=args.doc_type, url=args.url, program=args.program)
    counts = {"done": 0, "skipped": len(skipped), "failed": 0}
    label = {"done": "처리", "skipped": "건너뜀", "failed": "실패"}
    for p, reason in skipped:
        print(f"[건너뜀] {p.name}: {reason}")
    with connect() as conn:
        runner = Runner(conn, reprocess=args.reprocess, force=args.force, dry_run=args.dry_run,
                        data_dir=config.data_dir())
        for o in runner.run(jobs):
            counts[o.status] += 1
            doc = f" #{o.document_id}" if o.document_id else ""
            print(f"[{label[o.status]}] {runner.rel_path(o.path)}{doc}: {o.message}")
            for w in o.warnings:
                print(f"    경고: {w}")
    print(f"\n처리 {counts['done']}건, 건너뜀 {counts['skipped']}건, 실패 {counts['failed']}건"
          + (" (dry-run: DB에 저장하지 않음)" if args.dry_run else ""))
    return 0


def cmd_staff_notes(args) -> int:
    from .orgs import OrgIndex
    from .staff_notes import ingest_staff_notes

    with connect() as conn:
        out = ingest_staff_notes(conn, args.csv, orgs=OrgIndex.load(conn), dry_run=args.dry_run)
    for line in out["lines"]:
        print(line)
    print()
    print(f"처리 {out['done']}건, 건너뜀 {out['skipped']}건, 실패 {out['failed']}건"
          + (" (dry-run: DB에 저장하지 않음)" if args.dry_run else ""))
    return 0


def cmd_link_surveys(args) -> int:
    from .link_surveys import link_surveys

    with connect() as conn:
        out = link_surveys(conn, dry_run=args.dry_run)
    for line in out["unmatched"]:
        print("[연결 못 함]", line)
    print()
    print(f"연결 {out['linked']}건, 이미 연결됨 {out['already']}건, 연결 못 함 {len(out['unmatched'])}건"
          + (" (dry-run: DB에 저장하지 않음)" if args.dry_run else ""))
    return 0


def build_parser():
    p = argparse.ArgumentParser(prog="python -m ingest", description="문서 적재 (LLM 없이, LLM 칸은 NULL)")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("seed-orgs", help="개발용: labels.json 의 가상 동아리, 별칭 등록")
    s.add_argument("labels")
    s.set_defaults(func=cmd_seed_orgs)

    f = sub.add_parser("files", help="문서 파일(폴더)을 파싱해 적재")
    f.add_argument("target", help="파일 또는 폴더 (폴더는 하위 폴더까지, 이름순)")
    f.add_argument("--manifest", help="업로드 맥락 CSV. 주면 여기 적힌 파일만 처리한다")
    f.add_argument("--org", help="업로드 맥락의 동아리명 (manifest 보다 우선)")
    f.add_argument("--source", choices=["club_union", "startup_center"])
    f.add_argument("--doc-type", choices=["activity_report", "meeting_minutes", "result_report",
                                          "operation_plan", "business_plan", "survey_result"])
    f.add_argument("--url", help="게시글 원문 URL (파일 하나일 때만)")
    f.add_argument("--program", help="만족도 응답을 연결할 사업 '사업명:연도:기수' (없는 사업이면 실패)")
    f.add_argument("--reprocess", action="store_true", help="이미 넣은 파일(같은 해시)을 지우고 다시 넣기")
    f.add_argument("--force", action="store_true",
                   help="--reprocess 때 LLM 결과, 검수 결과, 창업 신호, 애로사항이 있어도 진행")
    f.add_argument("--dry-run", action="store_true", help="파싱, 결정, 쓰기까지 해 보고 모두 롤백")
    f.set_defaults(func=cmd_files)

    n = sub.add_parser("staff-notes", help="담당자 메모 CSV 적재 (note_id, noted_on, source_type, content)")
    n.add_argument("csv")
    n.add_argument("--dry-run", action="store_true")
    n.set_defaults(func=cmd_staff_notes)

    k = sub.add_parser("link-surveys", help="만족도 응답의 사업명, 연도, 기수(extra)로 program_id 채우기")
    k.add_argument("--dry-run", action="store_true")
    k.set_defaults(func=cmd_link_surveys)
    return p


def main(argv=None) -> int:
    logging.getLogger("pdfminer").setLevel(logging.ERROR)
    # Windows 콘솔(cp949)에서 한글, 기호 출력이 깨지지 않게
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
