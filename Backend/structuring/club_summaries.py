"""동아리별 AI 활동 요약 (aiSummary): 구조화된 데이터만 입력해 LLM 으로 3문장, 출처 문서와 함께 club_summaries 에 저장.

    python -m structuring summarize-clubs [--dry-run] [--redo]

- 입력은 tools.club_profiles 가 SQL 과 규칙으로 만든 프로필 중 구조화 정보뿐이다 (원문 본문은 보내지 않는다).
- 같은 입력(input_hash = 프롬프트 버전 + 입력 JSON)이고 같은 프롬프트 버전이면 다시 부르지 않는다 (--redo 로 강제).
- 검수된 요약(review_status 가 auto 가 아님)은 덮어쓰지 않는다.
- 검증: JSON, 3문장, sources 는 입력 문서의 부분집합, 요약 속 숫자는 입력에 있는 것만, 전화번호와 메일 패턴 없음.
  틀리면 오류를 붙여 1번 다시 요청하고, 그래도 틀리면 저장하지 않는다.
- 출처 문서 중 마스킹 안 된 문서(documents.pii_masked = false)가 있으면 그 동아리는 보내지 않는다 (safety).
"""
import hashlib
import json
import re
from pathlib import Path

from psycopg.types.json import Jsonb

from . import safety
from .llm import LLMCallError, parse_json

PROMPT_VERSION = "cs-v1"
PROMPT_FILE = Path(__file__).resolve().parent / "prompts" / "club_summary" / "v1.md"
RETRY_NOTE = "\n\n앞선 답에 아래 오류가 있었다. 오류를 고쳐 같은 형식으로 다시 답하라.\n"
SCHEMA = {"type": "object", "properties": {"summary": {"type": "string"},
                                            "sources": {"type": "array", "items": {"type": "string"}}},
          "required": ["summary", "sources"]}
_NUM = re.compile(r"\d[\d,.]*")
_PRIVATE = re.compile(r"\d{2,3}-\d{3,4}-\d{4}|[\w.+-]+@[\w-]+\.[\w.]+")
_SENTENCE = re.compile(r"[^.!?]+[.!?]")


def summary_input(profile: dict) -> dict:
    """프로필에서 요약에 보낼 구조화 정보만 (이름, 전화, 메일, 원문 본문은 없음)."""
    return {
        "club": profile["name"],
        "fields": profile.get("fields", []),
        "recent_flow": profile.get("activityFlow", []),
        "running_projects": profile.get("running", []),
        "meeting_talk": profile.get("talking", []),
        "connection": {"level": profile.get("connection"), "reasons": profile.get("connectionReasons", [])},
        "docs": [{"file": d["file"], "type": d["type"], "date": d["date"], "title": d["title"],
                  "tags": d.get("aiTags", []), "finding": d.get("aiFinding")} for d in profile["docs"]],
    }


def input_hash(profile: dict) -> str:
    text = json.dumps(summary_input(profile), ensure_ascii=False, sort_keys=True)
    return hashlib.sha256((PROMPT_VERSION + "\n" + text).encode("utf-8")).hexdigest()


def validate(out, inp: dict) -> list[str]:
    errors = []
    if not isinstance(out, dict) or not isinstance(out.get("summary"), str) or not isinstance(out.get("sources"), list):
        return ["형식이 {summary: 문자열, sources: 목록} 이 아님"]
    summary = out["summary"].strip()
    if len(_SENTENCE.findall(summary)) != 3 or _SENTENCE.sub("", summary).strip():
        errors.append("요약이 정확히 3문장(모두 마침표로 끝남)이 아님")
    files = {d["file"] for d in inp["docs"]}
    if not out["sources"] or not set(out["sources"]) <= files:
        errors.append(f"sources 는 입력 docs[].file 의 부분집합이어야 함 (1개 이상): {out['sources']}")
    source_text = json.dumps(inp, ensure_ascii=False)
    for n in _NUM.findall(summary):
        if n.strip(".,") not in source_text:
            errors.append(f"입력에 없는 숫자: {n}")
    if _PRIVATE.search(summary):
        errors.append("전화번호 또는 메일 주소 패턴이 있음")
    return errors


def refuse_reason(conn, profile):
    """보내면 안 되는 이유 (None 이면 보내도 됨)."""
    files = [d["file"] for d in profile["docs"]]
    unmasked = conn.execute("SELECT count(*) FROM documents WHERE file_path = ANY(%s) AND is_current AND NOT pii_masked",
                            (files,)).fetchone()[0]
    return f"마스킹 안 된 출처 문서 {unmasked}건" if unmasked else None


def summarize_clubs(conn, client, profiles, redo=False, dry_run=False, printer=print) -> dict:
    stats = {"done": 0, "skipped": 0, "protected": 0, "refused": 0, "invalid": 0, "error": 0, "calls": 0,
             "input_tokens": 0, "output_tokens": 0}
    system = PROMPT_FILE.read_text(encoding="utf-8")
    for p in profiles:
        org_id = int(p["id"].lstrip("c"))
        h = input_hash(p)
        row = conn.execute("SELECT input_hash, prompt_version, review_status FROM club_summaries WHERE org_id = %s",
                           (org_id,)).fetchone()
        if row and row[2] != "auto":
            stats["protected"] += 1
            printer(f"[검수됨, 건너뜀] {p['name']}")
            continue
        if row and row[0] == h and row[1] == PROMPT_VERSION and not redo:
            stats["skipped"] += 1
            continue
        reason = refuse_reason(conn, p)
        if reason:
            stats["refused"] += 1
            printer(f"[거부] {p['name']}: {reason}")
            continue
        inp = summary_input(p)
        user = json.dumps(inp, ensure_ascii=False, indent=1)
        if dry_run:
            printer(f"[dry-run] {p['name']} (입력 {len(user)}자, 출처 후보 {len(inp['docs'])}건)")
            continue
        out, errors, model = None, ["호출 안 함"], None
        for attempt in (1, 2):
            text = user if attempt == 1 else user + RETRY_NOTE + "\n".join(f"- {e}" for e in errors)
            try:
                res = client.generate(system, text, SCHEMA)
            except LLMCallError as e:
                stats["error"] += 1
                printer(f"[error] {p['name']}: {str(e)[:200]}")
                errors = None
                break
            stats["calls"] += 1
            stats["input_tokens"] += res.input_tokens
            stats["output_tokens"] += res.output_tokens
            model = res.model
            try:
                out = parse_json(res.text)
                errors = validate(out, inp)
            except ValueError as e:
                out, errors = None, [str(e)]
            if not errors:
                break
        if errors is None:
            continue
        if errors:
            stats["invalid"] += 1
            printer(f"[invalid] {p['name']}: " + "; ".join(errors)[:300])
            continue
        sources = [{"doc": f, "page": None} for f in out["sources"]]
        with conn.transaction():
            conn.execute(
                """INSERT INTO club_summaries (org_id, summary, source_docs, input_hash, model, prompt_version)
                   VALUES (%s, %s, %s, %s, %s, %s)
                   ON CONFLICT (org_id) DO UPDATE SET summary = EXCLUDED.summary, source_docs = EXCLUDED.source_docs,
                       input_hash = EXCLUDED.input_hash, model = EXCLUDED.model,
                       prompt_version = EXCLUDED.prompt_version, review_status = 'auto', created_at = now()""",
                (org_id, out["summary"].strip(), Jsonb(sources), h, model, PROMPT_VERSION))
        stats["done"] += 1
        printer(f"[처리] {p['name']}")
    return stats


def current_summaries(conn, profiles) -> dict:
    """내보내기용: 입력이 지금 데이터와 같은(해시 일치) 요약만. {프로필 id: (요약, 출처 파일 목록)}"""
    out = {}
    for p in profiles:
        org_id = int(p["id"].lstrip("c"))
        row = conn.execute("""SELECT summary, source_docs, input_hash, prompt_version FROM club_summaries
                              WHERE org_id = %s AND review_status <> 'rejected'""", (org_id,)).fetchone()
        if row and row[2] == input_hash(p) and row[3] == PROMPT_VERSION:
            out[p["id"]] = (row[0], [s["doc"] for s in row[1]])
    return out


def check_safety():
    return safety.check_data_dir()
