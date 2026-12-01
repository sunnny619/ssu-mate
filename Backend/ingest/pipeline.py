"""문서 1건 처리: 해시 확인 → 파싱 → 동아리 결정 → (트랜잭션) 문서·버전·내용 쓰기.

문서 1건 = 트랜잭션 1개. 실패한 문서는 롤백하고 다음 문서로 넘어간다.
"""
import hashlib
import json
import traceback
from dataclasses import dataclass, field
from pathlib import Path

import psycopg

from parsers import parse

from . import center, club
from .context import CLUB_TYPES, Job
from .orgs import OrgIndex, resolve_org

PARSERS_DIR = Path(__file__).resolve().parents[1] / "parsers"


def parser_version() -> str:
    """파서 소스가 바뀌면 값이 바뀐다 (재처리 대상 찾기용)."""
    h = hashlib.sha256()
    for p in sorted(PARSERS_DIR.glob("*.py")):
        h.update(p.name.encode())
        h.update(p.read_bytes())
    return "parsers-" + h.hexdigest()[:10]


@dataclass
class Outcome:
    path: Path
    status: str                 # done | skipped | failed
    message: str = ""
    warnings: list = field(default_factory=list)
    document_id: int | None = None


class IngestError(Exception):
    """문서를 저장할 수 없는 사유 (동아리를 못 정함 등). 문서 행을 남기지 않고 실패로 센다."""


class Runner:
    def __init__(self, conn, reprocess=False, force=False, dry_run=False, data_dir=None):
        self.conn = conn
        self.reprocess, self.force, self.dry_run = reprocess, force, dry_run
        self.data_dir = data_dir
        self.orgs = OrgIndex.load(conn)
        self.parser_version = parser_version()

    # ── 진입점 ──
    def run(self, jobs):
        for job in jobs:
            try:
                yield self.ingest(job)
            except Exception as e:  # 파서·코드 오류도 그 문서만 실패로 두고 계속한다
                yield Outcome(job.path, "failed", f"{type(e).__name__}: {e}",
                              [traceback.format_exc(limit=3).strip().splitlines()[-1]])

    def ingest(self, job: Job) -> Outcome:
        conn, warnings = self.conn, []
        sha = hashlib.sha256(job.path.read_bytes()).hexdigest()
        if job.sha256 and job.sha256.strip().lower() != sha:
            warnings.append("manifest 의 sha256 이 실제 파일 해시와 다름 (실제 해시를 씀)")

        existing = conn.execute("SELECT id FROM documents WHERE content_hash = %s", (sha,)).fetchone()
        if existing and not self.reprocess:
            return Outcome(job.path, "skipped", f"중복 (같은 해시의 documents.id={existing[0]})", warnings)
        if existing and not self.force:
            reasons = self.reprocess_blockers(existing[0])
            if reasons:
                return Outcome(job.path, "skipped",
                               f"재처리 거부 (documents.id={existing[0]}): " + "; ".join(reasons)
                               + " -- 지워도 되면 --force 를 함께 주세요", warnings)

        result = parse(str(job.path), doc_type=job.doc_type)
        doc_type = job.doc_type or result.get("doc_type")
        if not doc_type:
            return Outcome(job.path, "failed", "문서 종류를 정할 수 없음 (--doc-type 또는 manifest 필요)", warnings)
        if result.get("type_mismatch"):
            warnings.append(f"지정한 종류와 문서 내용이 다름: {result['type_mismatch']}")
        source = job.source or ("club_union" if doc_type in CLUB_TYPES else "startup_center")
        records, failures = result["records"], result["failures"]

        try:
            doc = self.document_fields(job, sha, doc_type, source, records, failures, warnings)
        except IngestError as e:
            return Outcome(job.path, "failed", str(e), warnings)

        try:
            with conn.transaction():
                doc_id = self.save_document(existing[0] if existing else None, doc, warnings)
                summary = self.write_content(doc_id, doc, records, warnings) if records else ""
                if self.dry_run:
                    raise psycopg.Rollback()
        except IngestError as e:            # 트랜잭션 안에서 저장할 수 없다고 판단 (롤백됨)
            return Outcome(job.path, "failed", str(e), warnings)
        except psycopg.Error as e:
            # 제약 위반 등. 내용은 모두 롤백하고, 새 문서면 문서 행만 failed 로 남긴다 (다음 실행에서 중복으로 건너뜀)
            msg = f"DB 오류 {type(e).__name__}: {(e.diag.message_primary if e.diag else None) or e}"
            if not existing and not self.dry_run:
                doc.update(status="failed", error=json.dumps({"db_error": msg, "failures": failures}, ensure_ascii=False))
                with conn.transaction():
                    self.save_document(None, doc, warnings)
            return Outcome(job.path, "failed", msg, warnings)

        if doc["status"] == "failed":
            return Outcome(job.path, "failed", f"레코드 0건: {failures}", warnings, None if self.dry_run else doc_id)
        msg = summary + (f", 실패 페이지 {[f['page_no'] for f in failures]}" if failures else "")
        if self.dry_run:
            msg = "[dry-run, 저장 안 함] " + msg
        return Outcome(job.path, "done", msg, warnings, None if self.dry_run else doc_id)

    # ── 문서 행 ──
    def document_fields(self, job, sha, doc_type, source, records, failures, warnings) -> dict:
        org_id = resolved_by = org_name_raw = None
        if source == "club_union":
            raws = [r.get("_meta", {}).get("club_name_raw") for r in records]
            org_id, resolved_by, org_name_raw, w, err = resolve_org(self.orgs, raws, job.org_name)
            warnings += w
            if err:
                raise IngestError(err)
        elif job.org_name:
            org_id = self.orgs.find(job.org_name)
            if org_id is None:
                raise IngestError(f"업로드 맥락의 동아리 '{job.org_name}' 를 organizations 에서 찾지 못함")
            resolved_by = "upload_context"

        report_month = job.report_month or club.report_month_from(doc_type, records)
        if source == "club_union" and not report_month:
            raise IngestError("보고 월을 정할 수 없음 (manifest 의 report_month 필요)")

        names = club.pii_names(doc_type, records)
        title = (records[0].get("title") if records else None) or job.path.name
        return {
            "source": source, "doc_type": doc_type, "org_id": org_id, "org_resolved_by": resolved_by,
            "org_name_raw": org_name_raw, "title": title, "report_month": report_month,
            "original_url": job.original_url, "file_path": self.rel_path(job.path), "sha": sha,
            "raw_text": self.raw_text(doc_type, records, names), "names": names, "program": job.program,
            "status": "done" if records else "failed",
            # 레코드 0건 → failures 전체, 일부 페이지 실패 → 실패한 페이지만 (상태는 done)
            "error": json.dumps(failures, ensure_ascii=False) if failures else None,
        }

    def rel_path(self, p: Path) -> str:
        if self.data_dir:
            try:
                return p.resolve().relative_to(self.data_dir).as_posix()
            except ValueError:
                pass
        return p.resolve().as_posix()

    def raw_text(self, doc_type, records, names):
        if doc_type in CLUB_TYPES:
            return club.raw_text(doc_type, records, names)
        if doc_type in center.RANK and records:
            return center.raw_text(records[0])
        return None      # 만족도: 응답은 survey_responses 에 있다

    def save_document(self, existing_id, d, warnings) -> int:
        conn = self.conn
        if existing_id:  # --reprocess: 같은 행을 다시 채운다 (id 유지, 버전 관계 유지)
            self.delete_content(existing_id)
            conn.execute(
                """UPDATE documents SET source=%s, doc_type=%s, org_id=%s, org_resolved_by=%s, org_name_raw=%s,
                          title=%s, report_month=%s, file_path=%s, raw_text=%s, pii_masked=true,
                          parser_version=%s, extraction_status=%s, extraction_error=%s,
                          extraction_attempts=extraction_attempts + 1, processing_started_at=now()
                   WHERE id=%s""",
                (d["source"], d["doc_type"], d["org_id"], d["org_resolved_by"], d["org_name_raw"], d["title"],
                 d["report_month"], d["file_path"], d["raw_text"], self.parser_version, d["status"], d["error"],
                 existing_id))
            return existing_id

        # 버전: 같은 URL 의 현재 버전을 먼저 내리고(부분 유일 인덱스), 새 행을 넣은 뒤 superseded_by 연결.
        # 새 문서가 레코드 0건(failed)이면 기존 현재 버전을 내리지 않는다 (읽을 수 있는 버전을 숨기지 않게).
        prev = None
        if d["original_url"]:
            prev = conn.execute("SELECT id FROM documents WHERE original_url = %s AND is_current FOR UPDATE",
                                (d["original_url"],)).fetchone()
        is_current = True
        review_reason = None
        if prev and d["status"] == "failed":
            is_current = False
            warnings.append(f"같은 URL 의 현재 버전(documents.id={prev[0]})이 있어 실패한 새 파일은 현재 버전으로 올리지 않음")
            prev = None
        # 같은 동아리, 같은 보고 월의 활동보고서가 다른 URL 로 이미 현재 버전이면 자동으로 대체하지 않는다
        # (수정본인지 중복 업로드인지 코드로 알 수 없음). 새 문서는 현재 버전이 아니고 검수 필요로 남긴다.
        if d["doc_type"] == "activity_report" and d["org_id"] and d["report_month"]:
            same = conn.execute(
                """SELECT id, original_url FROM documents
                   WHERE doc_type = 'activity_report' AND org_id = %s AND report_month = %s AND is_current
                     AND id <> %s AND original_url IS DISTINCT FROM %s ORDER BY id LIMIT 1""",
                (d["org_id"], d["report_month"], prev[0] if prev else -1, d["original_url"])).fetchone()
            if same:
                is_current, prev = False, None
                review_reason = (f"같은 동아리, 같은 보고 월({str(d['report_month'])[:7]})의 활동보고서 documents.id={same[0]} "
                                 f"가 이미 현재 버전 (URL 다름): 수정본인지 중복인지 확인 필요, 자동 대체하지 않음")
                warnings.append("검수 필요: " + review_reason)
        if prev:
            conn.execute("UPDATE documents SET is_current = false WHERE id = %s", (prev[0],))
        doc_id = conn.execute(
            """INSERT INTO documents (source, org_id, org_resolved_by, org_name_raw, doc_type, title, report_month,
                                      original_url, file_path, content_hash, raw_text, pii_masked, parser_version,
                                      extraction_status, extraction_error, extraction_attempts,
                                      processing_started_at, is_current, needs_review, review_reason)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, true, %s, %s, %s, 1, now(), %s, %s, %s)
               RETURNING id""",
            (d["source"], d["org_id"], d["org_resolved_by"], d["org_name_raw"], d["doc_type"], d["title"],
             d["report_month"], d["original_url"], d["file_path"], d["sha"], d["raw_text"], self.parser_version,
             d["status"], d["error"], is_current, review_reason is not None, review_reason)).fetchone()[0]
        if prev:
            conn.execute("UPDATE documents SET superseded_by = %s WHERE id = %s", (doc_id, prev[0]))
            warnings.append(f"새 버전: documents.id={prev[0]} 를 현재 버전에서 내림")
        return doc_id

    # ── 내용 ──
    def write_content(self, doc_id, d, records, warnings) -> str:
        t = d["doc_type"]
        if t == "activity_report":
            return f"활동 {club.write_activities(self.conn, doc_id, d['org_id'], records)}건"
        if t == "meeting_minutes":
            return f"회의 {club.write_meetings(self.conn, doc_id, d['org_id'], records, d['names'])}건"
        if t in center.RANK:
            if d["program"]:
                warnings.append("--program 은 만족도 응답에만 씀 (내부 문서는 사업명, 연도, 기수로 연결)")
            return center.write_internal(self.conn, doc_id, t, records[0], warnings)
        if t == "survey_result":
            try:
                return center.write_survey(self.conn, doc_id, records, d["program"])
            except center.ProgramNotFound as e:
                raise IngestError(str(e))
        raise IngestError(f"아직 적재하지 않는 문서 종류: {t}")

    def delete_content(self, doc_id):
        """재처리 전 이 문서에서 나온 행을 지운다 (activities 를 지우면 activity_topics, startup_signals 도 CASCADE).
        사업(programs) 행은 지우지 않는다: 다른 문서와 공유하고, 다시 넣을 때 연결 규칙대로 채운다."""
        # 애로사항은 회의(meeting_id) 없이 문서에 바로 붙은 것도 있다: 본문이 바뀌면 인용이 어긋나므로 함께 지운다
        for sql in ("DELETE FROM pain_points WHERE document_id = %s",
                    "DELETE FROM activities WHERE document_id = %s",
                    "DELETE FROM meetings WHERE document_id = %s",
                    "DELETE FROM survey_responses WHERE document_id = %s",
                    "DELETE FROM participant_stats WHERE document_id = %s",
                    "DELETE FROM program_documents WHERE document_id = %s"):
            self.conn.execute(sql, (doc_id,))

    # ── --reprocess 안전장치 ──
    def reprocess_blockers(self, doc_id) -> list:
        """지우면 사람이 한 일(LLM 구조화, 검수)이나 그 결과가 사라지는 행이 있는지."""
        q = lambda sql: self.conn.execute(sql, (doc_id,)).fetchone()[0]
        reasons = []
        n = q("SELECT count(*) FROM activities WHERE document_id = %s AND structured_at IS NOT NULL")
        if n:
            reasons.append(f"LLM 구조화를 마친 활동 {n}건")
        n = q("SELECT count(*) FROM activities WHERE document_id = %s AND review_status <> 'auto'")
        if n:
            reasons.append(f"검수된 활동 {n}건 (review_status <> 'auto')")
        n = self.count_signals(doc_id)
        if n:
            reasons.append(f"연결된 창업 신호 {n}건")
        n = q("SELECT count(*) FROM pain_points WHERE document_id = %s")
        if n:
            reasons.append(f"연결된 애로사항 {n}건")
        return reasons

    def count_signals(self, doc_id) -> int:
        return self.conn.execute(
            """SELECT count(*) FROM startup_signals s
               WHERE s.activity_id IN (SELECT id FROM activities WHERE document_id = %(d)s)
                  OR s.meeting_id  IN (SELECT id FROM meetings   WHERE document_id = %(d)s)""",
            {"d": doc_id}).fetchone()[0]
