# -*- coding: utf-8 -*-
"""가상 데이터 파서 대조: 파서 출력 ↔ eval/labels.json 정답.

check_pipeline.py(스크립트)와 Backend/tests/test_fake_dataset.py(pytest)가 같이 쓴다.
문서 1건 단위로 대조해 어느 문서가 틀렸는지 바로 보이게 한다.

    checker = DatasetChecker(Path("data/fake"), parse)
    for d in checker.documents():
        problems = checker.check(d)        # [] 이면 통과
"""
import json
import re
from pathlib import Path

ws = lambda s: re.sub(r"\s+", "", s or "")

# 결과보고서에서 정답과 비교하는 사업 칸 (cohort_label 은 정답에 없는 '상반기' 같은 표기를 파서가 읽으므로 제외)
PROGRAM_KEYS = ("name", "program_year", "started_on", "ended_on", "budget_krw", "spent_krw",
                "actual_participants", "team_count", "satisfaction_score", "satisfaction_scale")


# 알려진 파서 문제: 고치기 전까지 테스트는 xfail(strict), 스크립트는 '알려진 문제'로 따로 출력.
# 고쳐지면 테스트가 XPASS 로 실패하므로 여기서 지운다.
KNOWN_ISSUES = {
    f"startup_center/programs/{k}_result_report.pdf":
        "internal_doc: 문서 꼬리말(가상 데이터 안내문)이 개선사항 마지막 항목으로 들어감"
    for k in ("IDEA2025", "CLUB2025", "MENTOR2026H1")
}


class DatasetChecker:
    def __init__(self, root, parse):
        self.root = Path(root)
        self.parse_fn = parse
        self.L = json.loads((self.root / "eval/labels.json").read_text(encoding="utf-8"))
        self.acts_by_doc = {}
        for a in self.L["activities"]:
            self.acts_by_doc.setdefault(a["doc"], []).append(a)
        self.meet_by_doc = {m["doc"]: m for m in self.L["meetings"]}
        self.orgname = {o["key"]: o["name"] for o in self.L["organizations"]}
        self.programs = {p["key"]: p for p in self.L["programs"]}
        self._cache = {}

    def documents(self):
        return list(self.L["documents"])

    def parse(self, file, doc_type):
        if file not in self._cache:
            self._cache[file] = self.parse_fn(str(self.root / file), doc_type=doc_type)
        return self._cache[file]

    # ── 문서 1건 ──
    def check(self, d) -> list:
        r = self.parse(d["file"], d["doc_type"])
        name = Path(d["file"]).name
        if d["file"].startswith("edge_cases/"):
            return self._edge(d, r, name)
        if d["doc_type"] == "activity_report":
            return self._activity(d, r)
        if d["doc_type"] == "meeting_minutes":
            return self._meeting(d, r)
        if d["doc_type"] == "survey_result":
            return self._survey(d, r)
        return self._internal(d, r)

    def _activity(self, d, r, expect_failures=False):
        bad = []
        exp = sorted(self.acts_by_doc.get(d["file"], []), key=lambda a: a["page_no"])
        got = r["records"]
        if r["failures"] and not expect_failures:
            bad.append(f"예상 못 한 실패 {r['failures']}")
        if len(got) != len(exp):
            return bad + [f"레코드 {len(got)}건, 정답 {len(exp)}건"]
        for g, e in zip(got, exp):
            where = f"p{e['page_no']}"
            for k in ("activity_date", "activity_end_date", "participant_count"):
                if g[k] != e[k]:
                    bad.append(f"{where}: {k} {g[k]!r} != {e[k]!r}")
            if (g["participant_raw"] or "-") != e["participant_raw"]:
                bad.append(f"{where}: participant_raw {g['participant_raw']!r} != {e['participant_raw']!r}")
            if ws(g["location"] or "-") != ws(e["location"]):
                bad.append(f"{where}: location {g['location']!r} != {e['location']!r}")
            if ws(g["activity_body"]) != ws(e["body"]):
                bad.append(f"{where}: body 불일치 {g['activity_body'][:40]!r}")
            if g["_meta"]["club_name_raw"] != self.orgname[e["org"]]:
                bad.append(f"{where}: club_name_raw {g['_meta']['club_name_raw']!r}")
        return bad

    def _meeting(self, d, r):
        e = self.meet_by_doc[d["file"]]
        if len(r["records"]) != 1:
            return [f"회의록 레코드 {len(r['records'])}건 {r['failures']}"]
        bad, g = [], r["records"][0]
        for k in ("meeting_date", "session_no", "attendee_count"):
            if g[k] != e[k]:
                bad.append(f"{k} {g[k]!r} != {e[k]!r}")
        if ws(g["location"]) != ws(e["location"]):
            bad.append(f"location {g['location']!r}")
        for sec, txt in e["sections"].items():
            if ws(g["agenda_sections"].get(sec)) != ws(txt):
                bad.append(f"{sec} {g['agenda_sections'].get(sec)!r} != {txt!r}")
        if ws(g["schedule_body"]) != ws(e["schedule"]):
            bad.append(f"일정공유 {g['schedule_body']!r}")
        want = self.orgname[e["org"]] if d["org_name_in_document"] else None
        if g["_meta"]["club_name_raw"] != want:
            bad.append(f"club_name_raw {g['_meta']['club_name_raw']!r} != {want!r}")
        return bad

    def _edge(self, d, r, name):
        if name == "lockpick_2026-08_scanned.pdf":
            return [] if (not r["records"] and r["failures"]) else [f"스캔본: 레코드 {len(r['records'])}건, failures {r['failures']}"]
        if name == "pixel_2026-04_blank_fields.pdf":
            pages = [f["page_no"] for f in r["failures"]]
            return [] if (pages == [1, 2] and not r["records"]) else [f"빈 칸: failures {r['failures']}"]
        if name == "growup_2026-09_long_body.pdf":
            orig = self.parse("club_union/activity_reports/growup_2026-09.pdf", "activity_report")
            ok = (not r["failures"] and len(r["records"]) == len(orig["records"])
                  and "9월30일" in ws(r["records"][0]["activity_body"]))
            return [] if ok else [f"긴 본문: 레코드 {len(r['records'])}건, failures {r['failures']}"]
        if name == "lockpick_2025-12_cross_year.pdf":
            ok = r["records"] and r["records"][0]["activity_end_date"] == "2026-01-03"
            return [] if ok else [f"해 넘김: {r['records'][:1]}"]
        if name == "growup_2026-03_duplicate.pdf":
            orig = self.parse("club_union/activity_reports/growup_2026-03.pdf", "activity_report")
            same = (self.root / d["file"]).read_bytes() == (self.root / "club_union/activity_reports/growup_2026-03.pdf").read_bytes()
            return [] if same and len(r["records"]) == len(orig["records"]) else ["중복본이 원본과 다름"]
        # 수정 제출본(codeitda_2026-05_v2) 등: 정답 페이지와 대조
        return self._activity(d, r)

    def _internal(self, d, r):
        p = self.programs[d["program"]]
        if len(r["records"]) != 1:
            return [f"내부 문서 레코드 {len(r['records'])}건 {r['failures']}"]
        rec, bad = r["records"][0], []
        if r["doc_type"] != d["doc_type"]:
            bad.append(f"doc_type {r['doc_type']!r} != {d['doc_type']!r}")
        got = {k: f["value"] for k, f in rec["program_fields"].items()}
        # 계획서는 읽은 칸만 정답과 같아야 하고, 결과보고서는 정답 칸을 모두 읽어야 한다
        keys = PROGRAM_KEYS if d["doc_type"] == "result_report" else [k for k in PROGRAM_KEYS if k in got]
        for k in keys:
            want = p.get(k)
            if want is None:
                continue
            g = got.get(k)
            if g is None or (float(g) != float(want) if isinstance(want, (int, float)) and not isinstance(want, bool)
                             else str(g) != str(want)):
                bad.append(f"{k} {g!r} != {want!r}")
        if d["doc_type"] == "result_report":
            if rec["participant_stats"] != p["participant_stats"]:
                bad.append(f"participant_stats {rec['participant_stats']} != {p['participant_stats']}")
            got_imp = [ws(i["text"]) for i in rec["improvements"]]
            if got_imp != [ws(t) for t in p["improvements"]]:
                bad.append(f"improvements {[i['text'][:20] for i in rec['improvements']]}")
        return bad

    def _survey(self, d, r):
        exp = self.L["survey_responses"]
        got = r["records"]
        bad = [f"예상 못 한 실패 {r['failures']}"] if r["failures"] else []
        if [g["response_id"] for g in got] != [e["response_id"] for e in exp]:
            return bad + [f"응답 ID {len(got)}건이 정답 {len(exp)}건과 다름"]
        for g, e in zip(got, exp):
            if g["group"] != e["program"]:
                bad.append(f"{e['response_id']}: group {g['group']!r} != {e['program']!r}")
        return bad
