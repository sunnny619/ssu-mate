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


def build_parser():
    p = argparse.ArgumentParser(prog="python -m ingest", description="문서 적재 (LLM 없이, LLM 칸은 NULL)")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("seed-orgs", help="개발용: labels.json 의 가상 동아리, 별칭 등록")
    s.add_argument("labels")
    s.set_defaults(func=cmd_seed_orgs)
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
