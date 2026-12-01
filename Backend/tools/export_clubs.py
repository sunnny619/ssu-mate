"""python -m tools.export_clubs --out ../Frontend/src/data/clubs.generated.json

DB -> Frontend 정적 JSON (1단계: 백엔드 배포 없이 Vercel 에 반영). {meta, clubs} 모양이고 clubs 의 각 항목은
Frontend/src/types/ssu-mate.ts 의 Club 타입과 같다. 선택 칸의 값이 없으면 키를 뺀다 (intro, head 는 필수 칸이라 null).
aiSummary 는 club_summaries 에 있고 입력이 지금 데이터와 같을 때만 넣는다 (없으면 화면이 요약 영역을 숨김).
"""
import argparse
import json
import sys
from datetime import date
from pathlib import Path

import psycopg

from ingest import config
from structuring import club_summaries, safety

from .club_profiles import club_profiles, data_end_month
from .report import interpretation

REQUIRED_NULLABLE = ("intro", "head")


def build(conn) -> dict:
    profiles = club_profiles(conn)
    sums = club_summaries.current_summaries(conn, profiles)
    clubs = []
    for p in profiles:
        if p["id"] in sums:
            p["aiSummary"], p["aiSummarySources"] = sums[p["id"]]
        clubs.append({k: v for k, v in p.items() if v is not None or k in REQUIRED_NULLABLE})
    d = config.data_dir()
    end = data_end_month(conn)
    meta = {"fake": d is not None and Path(d).resolve() == safety.FAKE_DIR,
            "generatedAt": f"{date.today():%Y-%m-%d}",
            "dataEnd": f"{end:%Y-%m}" if end else None,
            "interpretation": interpretation(conn)}
    return {"meta": meta, "clubs": clubs}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m tools.export_clubs", description="동아리 프로필 정적 JSON 내보내기")
    ap.add_argument("--out", default="../Frontend/src/data/clubs.generated.json")
    args = ap.parse_args(argv)
    with psycopg.connect(config.database_url()) as conn:
        data = build(conn)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    withsum = sum(1 for c in data["clubs"] if "aiSummary" in c)
    print(f"{out.resolve()}\n동아리 {len(data['clubs'])}곳, aiSummary {withsum}곳, 가상 데이터 {data['meta']['fake']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
