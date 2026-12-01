# -*- coding: utf-8 -*-
"""통합 검증: (수정한) 파서로 가상 데이터를 읽어 정답과 대조하고, 01~04 스키마 DB에 적재까지 해 본다.

사용: python check_pipeline.py <parsers 폴더의 부모 경로> <데이터 폴더> [DB 접속 문자열]
"""
import csv, json, logging, re, sys
from collections import defaultdict
from pathlib import Path

logging.getLogger("pdfminer").setLevel(logging.ERROR)
sys.path.insert(0, sys.argv[1])
from parsers import parse  # noqa: E402

ROOT = Path(sys.argv[2])
DSN = sys.argv[3] if len(sys.argv) > 3 else None
L = json.loads((ROOT / "eval/labels.json").read_text(encoding="utf-8"))
ws = lambda s: re.sub(r"\s+", "", s or "")
problems = []


def bad(msg):
    problems.append(msg)


acts_by_doc = defaultdict(list)
for a in L["activities"]:
    acts_by_doc[a["doc"]].append(a)
meet_by_doc = {m["doc"]: m for m in L["meetings"]}
orgname = {o["key"]: o["name"] for o in L["organizations"]}
parsed = {}

# ── 1. 파서 출력 ↔ 정답 ──
for d in L["documents"]:
    if d["source"] != "club_union":
        continue
    r = parse(str(ROOT / d["file"]), doc_type=d["doc_type"])
    parsed[d["file"]] = r
    if d["doc_type"] == "activity_report" and d["file"] in acts_by_doc:
        exp = sorted(acts_by_doc[d["file"]], key=lambda a: a["page_no"])
        got = r["records"]
        if r["failures"]:
            bad(f"{d['file']}: 예상 못 한 실패 {r['failures']}")
        if len(got) != len(exp):
            bad(f"{d['file']}: 레코드 {len(got)}건, 정답 {len(exp)}건")
            continue
        for g, e in zip(got, exp):
            where = f"{d['file']} p{e['page_no']}"
            for k in ("activity_date", "activity_end_date", "participant_count"):
                if g[k] != e[k]:
                    bad(f"{where}: {k} {g[k]!r} ≠ {e[k]!r}")
            if (g["participant_raw"] or "-") != e["participant_raw"]:
                bad(f"{where}: participant_raw {g['participant_raw']!r} ≠ {e['participant_raw']!r}")
            if ws(g["location"] or "-") != ws(e["location"]):
                bad(f"{where}: location {g['location']!r} ≠ {e['location']!r}")
            if ws(g["activity_body"]) != ws(e["body"]):
                bad(f"{where}: body 불일치 {g['activity_body'][:40]!r}")
            if g["_meta"]["club_name_raw"] != orgname[e["org"]]:
                bad(f"{where}: club_name_raw {g['_meta']['club_name_raw']!r}")
    elif d["doc_type"] == "meeting_minutes":
        e = meet_by_doc[d["file"]]
        if len(r["records"]) != 1:
            bad(f"{d['file']}: 회의록 레코드 {len(r['records'])}건 {r['failures']}")
            continue
        g = r["records"][0]
        for k_got, k_exp in (("meeting_date", "meeting_date"), ("session_no", "session_no"),
                             ("attendee_count", "attendee_count")):
            if g[k_got] != e[k_exp]:
                bad(f"{d['file']}: {k_got} {g[k_got]!r} ≠ {e[k_exp]!r}")
        if ws(g["location"]) != ws(e["location"]):
            bad(f"{d['file']}: location {g['location']!r}")
        for sec, txt in e["sections"].items():
            if ws(g["agenda_sections"].get(sec)) != ws(txt):
                bad(f"{d['file']}: {sec} {g['agenda_sections'].get(sec)!r} ≠ {txt!r}")
        if ws(g["schedule_body"]) != ws(e["schedule"]):
            bad(f"{d['file']}: 일정공유 {g['schedule_body']!r}")
        want = orgname[e["org"]] if d["org_name_in_document"] else None
        if g["_meta"]["club_name_raw"] != want:
            bad(f"{d['file']}: club_name_raw {g['_meta']['club_name_raw']!r} ≠ {want!r}")

# 경계 사례
E = {Path(e["file"]).name: e for e in L["edge_cases"]}
def edge(name):
    return parsed[next(f for f in parsed if f.endswith(name))]
r = edge("lockpick_2026-08_scanned.pdf")
if r["records"] or not r["failures"]:
    bad(f"스캔본: {r}")
r = edge("pixel_2026-04_blank_fields.pdf")
if [f["page_no"] for f in r["failures"]] != [1, 2]:
    bad(f"빈 칸: failures {r['failures']}")
r = edge("growup_2026-09_long_body.pdf")
orig = parsed["club_union/activity_reports/growup_2026-09.pdf"]
if r["failures"] or len(r["records"]) != len(orig["records"]) or "9월30일" not in ws(r["records"][0]["activity_body"]):
    bad(f"긴 본문: 레코드 {len(r['records'])}건, failures {r['failures']}")
r = edge("lockpick_2025-12_cross_year.pdf")
if not r["records"] or r["records"][0]["activity_end_date"] != "2026-01-03":
    bad(f"해 넘김: {r['records'][:1]}")

print(f"[파서] 문서 {len(parsed)}건 확인, 문제 {len(problems)}건")
for p in problems[:30]:
    print("  -", p)

# ── 2. DB 적재 ──
if DSN:
    import psycopg
    n_before = len(problems)
    manifest = {row["file"]: row for row in csv.DictReader(open(ROOT / "manifest.csv", encoding="utf-8-sig"))}
    with psycopg.connect(DSN, autocommit=False) as conn:
        cur = conn.cursor()
        org_id = {}
        for o in L["organizations"]:
            org_id[o["key"]] = cur.execute(
                "INSERT INTO organizations (name, org_type, division) VALUES (%s,'club',%s) RETURNING id",
                (o["name"], o["division"])).fetchone()[0]
            for al in o["aliases"]:
                cur.execute("INSERT INTO organization_aliases (org_id, alias) VALUES (%s,%s)", (org_id[o["key"]], al))
        alias = {al: org_id[o["key"]] for o in L["organizations"] for al in o["aliases"] + [o["name"]]}
        topic_id = dict(cur.execute("SELECT code, id FROM topics").fetchall())
        proj_id = {}
        for p in L["projects"]:
            proj_id[p["key"]] = cur.execute(
                "INSERT INTO club_projects (org_id, title, activity_type) VALUES (%s,%s,%s) RETURNING id",
                (org_id[p["org"]], p["title"], p["activity_type"])).fetchone()[0]
        conn.commit()

        doc_id, seen_hash = {}, set()
        for d in L["documents"]:
            if d["source"] != "club_union":
                continue
            r, m = parsed[d["file"]], manifest[d["file"]]
            if m["sha256"] in seen_hash:              # 중복 파일 건너뛰기
                continue
            seen_hash.add(m["sha256"])
            if not r["records"]:                       # 실패 문서는 failed 상태로만 남긴다
                cur.execute("""INSERT INTO documents (source, org_id, org_resolved_by, doc_type, title, report_month,
                                 original_url, content_hash, extraction_status, extraction_error)
                               VALUES ('club_union',%s,'upload_context',%s,%s,%s,%s,%s,'failed',%s)""",
                            (org_id[d["org"]], d["doc_type"], d["file"], d["report_month"], d["original_url"],
                             m["sha256"], json.dumps(r["failures"], ensure_ascii=False)))
                conn.commit()
                continue
            # 동아리 결정: 문서 속 이름이 별칭과 맞으면 document, 아니면 업로드 맥락
            raw = r["records"][0]["_meta"].get("club_name_raw")
            by = "document" if raw and alias.get(raw) == org_id[d["org"]] else "upload_context"
            # 같은 URL의 이전 버전은 현재 버전에서 내린다 (부분 유일 인덱스와 같은 트랜잭션)
            cur.execute("UPDATE documents SET is_current = false WHERE original_url = %s AND is_current", (d["original_url"],))
            did = cur.execute("""INSERT INTO documents (source, org_id, org_name_raw, org_resolved_by, doc_type, title,
                                   report_month, original_url, content_hash, pii_masked, extraction_status)
                                 VALUES ('club_union',%s,%s,%s,%s,%s,%s,%s,%s,false,'processing') RETURNING id""",
                              (org_id[d["org"]], raw, by, d["doc_type"], d["file"], d["report_month"],
                               d["original_url"], m["sha256"])).fetchone()[0]
            if by == "document":
                cur.execute("UPDATE documents SET org_resolved_by='document' WHERE id=%s", (did,))
            doc_id[d["file"]] = did
            if d["doc_type"] == "activity_report":
                for i, g in enumerate(r["records"]):
                    cur.execute("""INSERT INTO activities (document_id, org_id, activity_month, activity_date,
                                     activity_end_date, location, participant_count, participant_raw, body,
                                     source_page, item_index)
                                   VALUES (%s,%s,date_trunc('month',%s::date)::date,%s,%s,%s,%s,%s,%s,%s,%s)""",
                                (did, org_id[d["org"]], g["activity_date"], g["activity_date"], g["activity_end_date"],
                                 g["location"], g["participant_count"], g["participant_raw"], g["activity_body"],
                                 g["page_no"], i))
            else:
                g, s = r["records"][0], r["records"][0]["agenda_sections"]
                cur.execute("""INSERT INTO meetings (document_id, org_id, meeting_date, session_no, location,
                                 attendee_count, agenda_report, agenda_unit, agenda_discussion, agenda_other, schedule_body)
                               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                            (did, org_id[d["org"]], g["meeting_date"], g["session_no"], g["location"],
                             g["attendee_count"], s["보고안건"], s["단위보고"], s["논의안건"], s["기타안건"],
                             g["schedule_body"]))
            cur.execute("UPDATE documents SET extraction_status='done' WHERE id=%s", (did,))
            conn.commit()

        # LLM 구조화 흉내: 정답 라벨을 LLM 결과로 넣어 제약이 통과하는지 본다
        for a in L["activities"]:
            if a["doc"] not in doc_id:
                continue
            aid = cur.execute("SELECT id FROM activities WHERE document_id=%s AND source_page=%s",
                              (doc_id[a["doc"]], a["page_no"])).fetchone()[0]
            quote = a["llm"]["evidence_quote"]
            cur.execute("""UPDATE activities SET activity_type=%s, title=%s, roles=%s, evidence_quote=%s,
                             project_id=%s, extraction_model='label', prompt_version='v0', extracted_at=now(),
                             structured_at=now() WHERE id=%s""",
                        (a["llm"]["activity_type"], a["llm"]["title_reference"], a["llm"]["roles"] or None, quote,
                         proj_id.get(a["project"]), aid))
            for t in a["llm"]["topics"]:
                cur.execute("INSERT INTO activity_topics VALUES (%s,%s)", (aid, topic_id[t]))
            for s in a["llm"]["startup_signals"]:
                cur.execute("""INSERT INTO startup_signals (org_id, activity_id, signal_type, signal_month, evidence_quote,
                                 extraction_model, prompt_version) VALUES (%s,%s,%s,%s,%s,'label','v0')""",
                            (org_id[a["org"]], aid, s["type"], a["activity_month"], s["evidence"]))
        for mt in L["meetings"]:
            mid = cur.execute("SELECT id FROM meetings WHERE document_id=%s", (doc_id[mt["doc"]],)).fetchone()[0]
            month = mt["meeting_date"][:8] + "01"
            for p in mt["pain_points"]:
                cur.execute("""INSERT INTO pain_points (document_id, meeting_id, org_id, category, mentioned_month, quote,
                                 extraction_model, prompt_version) VALUES (%s,%s,%s,%s,%s,%s,'label','v0')""",
                            (doc_id[mt["doc"]], mid, org_id[p["org"]], p["category"], month, p["quote"]))
            for s in mt["startup_signals"]:
                cur.execute("""INSERT INTO startup_signals (org_id, meeting_id, signal_type, signal_month, evidence_quote,
                                 extraction_model, prompt_version) VALUES (%s,%s,%s,%s,%s,'label','v0')""",
                            (org_id[s["org"]], mid, s["type"], month, s["evidence"]))
        conn.commit()

        # 제약이 실제로 막는지: 본문에 없는 인용, LLM 칸 일부만 채우기
        for sql, label in [
            ("UPDATE activities SET evidence_quote='본문에 없는 문장' WHERE id=(SELECT min(id) FROM activities)", "지어낸 인용"),
            ("UPDATE activities SET title=NULL WHERE id=(SELECT min(id) FROM activities)", "LLM 칸 일부만"),
            ("UPDATE activities SET activity_month='2026-01-01' WHERE id=(SELECT min(id) FROM activities)", "월·일시 불일치"),
        ]:
            try:
                cur.execute(sql)
                bad(f"DB 제약이 막지 못함: {label}")
            except psycopg.errors.CheckViolation:
                pass
            conn.rollback()

        # 기대 집계와 비교 (현재 버전 문서, 서로 다른 활동 단위)
        exp = json.loads((ROOT / "eval/expected_stats.json").read_text(encoding="utf-8"))
        rows = cur.execute("""
            SELECT CASE WHEN extract(month FROM a.activity_month) <= 6 THEN 'h1' ELSE 'h2' END AS half,
                   count(DISTINCT a.org_id) AS orgs,
                   count(DISTINCT coalesce(a.project_id::text,
                          a.org_id || regexp_replace(a.title, '\\s\\d+회차$', '') || a.activity_month)) AS acts,
                   count(*) AS pages
            FROM current_activities a
            JOIN activity_topics at ON at.activity_id = a.id
            JOIN topics t ON t.id = at.topic_id AND t.code = 'ai'
            JOIN documents d ON d.id = a.document_id AND d.file_path IS NULL AND d.title LIKE 'club_union/%%'
            WHERE extract(month FROM a.activity_month) BETWEEN 3 AND 6
               OR extract(month FROM a.activity_month) BETWEEN 9 AND 11
            GROUP BY 1 ORDER BY 1""").fetchall()
        got = {h: {"orgs": o, "distinct_activities": n, "pages": p} for h, o, n, p in rows}
        want = {"h1": exp["topic_stats_h1_2026-03_to_06"]["ai"], "h2": exp["topic_stats_h2_2026-09_to_11"]["ai"]}
        if got != want:
            bad(f"AI 집계 SQL {got} ≠ 기대 {want}")
        pain = dict(cur.execute("SELECT category, count(*) FROM pain_points GROUP BY 1").fetchall())
        if pain != exp["pain_points_by_source"]["meeting_minutes"]:
            bad(f"회의록 애로사항 SQL {pain} ≠ {exp['pain_points_by_source']['meeting_minutes']}")
        counts = cur.execute("""SELECT (SELECT count(*) FROM documents), (SELECT count(*) FROM documents WHERE is_current),
                                       (SELECT count(*) FROM documents WHERE extraction_status='failed'),
                                       (SELECT count(*) FROM activities), (SELECT count(*) FROM meetings),
                                       (SELECT count(*) FROM startup_signals), (SELECT count(*) FROM pain_points)""").fetchone()
        print("[DB] 문서·현재·실패·활동·회의·창업신호·애로사항 =", counts, "| AI 집계:", got)
        print(f"[DB] 문제 {len(problems) - n_before}건")
        for p in problems[n_before:]:
            print("  -", p)

print("총 문제:", len(problems))
sys.exit(1 if problems else 0)
