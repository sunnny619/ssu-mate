"""업로드 맥락: 파일마다 동아리, 게시글 URL, 출처, 종류, 보고 월을 정한다.

우선순위: CLI 옵션 > manifest 행 > 파서의 종류 추정.
manifest.csv 열: file, source, doc_type, org_name_upload, report_month, original_url, sha256, note
  file 은 manifest 파일이 있는 폴더 기준 상대경로.
"""
import csv
from dataclasses import dataclass
from pathlib import Path

SUPPORTED = {".pdf", ".hwp", ".hwpx", ".docx", ".csv", ".xlsx", ".xlsm"}
CLUB_TYPES = {"activity_report", "meeting_minutes"}


@dataclass
class Job:
    path: Path
    source: str | None = None
    doc_type: str | None = None
    org_name: str | None = None
    report_month: str | None = None       # 'YYYY-MM-01'
    original_url: str | None = None
    sha256: str | None = None             # manifest 에 적힌 값 (실제 해시와 대조만 한다)
    program: tuple | None = None          # (사업명, 연도, 기수) --program


def parse_program(s: str) -> tuple:
    """'사업명:연도:기수' 또는 '사업명:연도' (기수 1). 사업명 안의 ':' 는 허용 (오른쪽부터 자른다)."""
    parts = s.rsplit(":", 2)
    try:
        if len(parts) == 3 and parts[2].strip().isdigit() and parts[1].strip().isdigit():
            return parts[0].strip(), int(parts[1]), int(parts[2])
        name, year = s.rsplit(":", 1)
        return name.strip(), int(year), 1
    except ValueError:
        raise SystemExit(f"--program 형식은 '사업명:연도:기수' 입니다: {s!r}")


def read_manifest(path) -> dict:
    path = Path(path).resolve()
    rows = {}
    with open(path, encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            rows[(path.parent / row["file"]).resolve()] = row
    return rows


def _files_under(target: Path) -> list:
    if target.is_file():
        return [target.resolve()]
    return sorted(p.resolve() for p in target.rglob("*")
                  if p.is_file() and p.suffix.lower() in SUPPORTED and p.name != "manifest.csv")


def collect_jobs(target, manifest_path=None, org=None, source=None, doc_type=None, url=None, program=None):
    """반환 (jobs, skipped). skipped 는 [(경로, 이유)] — manifest 를 줬는데 거기 없는 파일 등."""
    target = Path(target)
    if not target.exists():
        raise SystemExit(f"파일이나 폴더가 없습니다: {target}")
    files = _files_under(target)
    if url and len(files) > 1:
        raise SystemExit("--url 은 파일 하나에만 쓸 수 있습니다 (같은 URL 은 같은 문서의 새 버전으로 처리됨)")
    manifest = read_manifest(manifest_path) if manifest_path else None

    jobs, skipped = [], []
    for p in files:
        row = {}
        if manifest is not None:
            row = manifest.get(p)
            if row is None:
                skipped.append((p, "manifest 에 없는 파일"))
                continue
        jobs.append(Job(
            path=p,
            source=source or row.get("source") or None,
            doc_type=doc_type or row.get("doc_type") or None,
            org_name=org or row.get("org_name_upload") or None,
            report_month=row.get("report_month") or None,
            original_url=url or row.get("original_url") or None,
            sha256=row.get("sha256") or None,
            program=parse_program(program) if program else None,
        ))
    return jobs, skipped
