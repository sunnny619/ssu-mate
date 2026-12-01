"""python -m tools.report --out reports/explore_<날짜>.html

탐색, 발굴 리포트 한 장 (외부 파일 없이 열리는 HTML). 숫자는 tools 의 SQL 도구가 계산한 값을 그대로 싣는다.
모든 숫자와 문장 옆에 근거 문서, 페이지를 붙인다 (펼치기). 그래프는 없다.
"""
import argparse
import html
import json
import sys
from datetime import date
from pathlib import Path

import psycopg

from ingest import config
from structuring import safety

from . import quality
from .pain import SOURCE_NAMES, pain_point_stats
from .trend import trend_overview
from .watchlist import SIGNAL_NAMES, startup_watchlist

DEFAULT_PERIODS = "1학기=2026-03:2026-06,2학기=2026-09:2026-11"
PAIN_NAMES = {"people": "인력", "space": "공간", "funding": "지원금", "mentoring": "멘토링", "tech": "기술",
              "promotion": "홍보", "admin": "행정", "other": "기타"}
DOC_TYPE_NAMES = {"activity_report": "활동보고서", "meeting_minutes": "회의록", "result_report": "결과보고서",
                  "operation_plan": "운영계획서", "business_plan": "사업계획서", "survey_result": "만족도조사"}

CSS = """
body{font-family:system-ui,'Malgun Gothic',sans-serif;margin:0;background:#f6f7f9;color:#1d2330;line-height:1.55}
main{max-width:980px;margin:0 auto;padding:28px 20px 60px}
h1{font-size:24px;margin:0 0 4px} h2{font-size:19px;margin:36px 0 10px;padding-bottom:6px;border-bottom:2px solid #1d2330}
h3{font-size:15px;margin:0 0 6px}
.sub{color:#5b6475;font-size:13px}
.badge{display:inline-block;padding:2px 9px;border-radius:99px;font-size:12px;font-weight:600;margin-right:6px}
.fake{background:#fde8c8;color:#7a4400}.est{background:#e8e8f5;color:#3b3b7a}.warn{background:#fbe0e0;color:#8a1c1c}
.card{background:#fff;border:1px solid #dfe3ea;border-radius:8px;padding:14px 16px;margin:10px 0}
.kv{display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:10px;margin-top:10px}
.kv div{background:#fff;border:1px solid #dfe3ea;border-radius:8px;padding:10px 12px}
.kv b{display:block;font-size:20px} .kv span{font-size:12px;color:#5b6475}
table{border-collapse:collapse;width:100%;background:#fff;font-size:14px}
th,td{border:1px solid #dfe3ea;padding:7px 10px;text-align:left;vertical-align:top}
th{background:#eef1f5} td.n{text-align:right;white-space:nowrap}
.aux{color:#5b6475;font-size:12px}
details{font-size:12px;color:#39414f;margin-top:3px} summary{cursor:pointer;color:#35549a}
details ul{margin:4px 0 2px 16px;padding:0}
q{font-style:normal;background:#fff8d6;padding:0 3px}
.src{font-size:12px;color:#5b6475}
.note{font-size:13px;color:#39414f;background:#eef1f5;border-radius:6px;padding:8px 12px;margin:8px 0}
footer{margin-top:40px;font-size:12px;color:#5b6475}
"""


def e(x) -> str:
    return html.escape(str(x))


def pct(x) -> str:
    return f"{x * 100:.1f}%"


def loc(doc, page) -> str:
    if not doc:
        return ""
    return f"{doc} p.{page}" if page else str(doc)


def parse_periods(text: str):
    out = []
    for part in text.split(","):
        label, _, rng = part.partition("=")
        s, _, en = rng.partition(":")
        out.append((label.strip(), s.strip(), en.strip()))
    return out


# ── 머리말 데이터 (건수만 세는 SQL) ──
def overview(conn) -> dict:
    ov = {}
    ov["docs"] = dict(conn.execute("SELECT doc_type, count(*) FROM documents WHERE is_current GROUP BY 1").fetchall())
    ov["docs_total"] = sum(ov["docs"].values())
    r = conn.execute("""SELECT min(activity_month), max(activity_month), count(*),
                               count(*) FILTER (WHERE structured_at IS NOT NULL)
                        FROM current_activities""").fetchone()
    ov["month_min"], ov["month_max"], ov["acts"], ov["acts_done"] = r
    m = conn.execute("SELECT min(meeting_month), max(meeting_month), count(*) FROM current_meetings").fetchone()
    ov["meet_min"], ov["meet_max"], ov["meetings"] = m
    ov["versions"] = dict(conn.execute("""SELECT prompt_version, count(*) FROM current_activities
                                          WHERE structured_at IS NOT NULL GROUP BY 1""").fetchall())
    ov["unreviewed"] = conn.execute("""
        SELECT (SELECT count(*) FROM current_activities WHERE structured_at IS NOT NULL AND review_status <> 'auto')
             + (SELECT count(*) FROM pain_points WHERE review_status <> 'auto')
             + (SELECT count(*) FROM startup_signals WHERE review_status <> 'auto')""").fetchone()[0]
    d = config.data_dir()
    ov["fake"] = d is not None and Path(d).resolve() == safety.FAKE_DIR
    return ov


def month_range(ov) -> str:
    lo = min(x for x in (ov["month_min"], ov["meet_min"]) if x)
    hi = max(x for x in (ov["month_max"], ov["meet_max"]) if x)
    return f"{lo:%Y-%m} ~ {hi:%Y-%m}"


# ── HTML 조각 ──
def details(summary: str, items: list[str]) -> str:
    if not items:
        return ""
    lis = "".join(f"<li>{i}</li>" for i in items)
    return f"<details><summary>{e(summary)}</summary><ul>{lis}</ul></details>"


def trend_evidence(items) -> list[str]:
    return [f"{e(i['org'])} / {e(loc(i['doc'], i['page']))} / {e(i['month'])} / {e(i['title'])}" for i in items]


def interpretation(conn) -> list:
    """대상별 마지막 ok 기록 기준으로 지금 DB 의 해석이 어느 버전, 모델, 실행인지. 복원(restore) 기록은 원래 실행 이름으로 묶는다."""
    rows = conn.execute("""
        SELECT prompt_version, model, regexp_replace(coalesce(run_label, '(라벨 없음)'), '^restore:', ''), count(*)
        FROM (SELECT DISTINCT ON (target_table, target_id) *
              FROM llm_runs WHERE status = 'ok' ORDER BY target_table, target_id, id DESC) x
        GROUP BY 1, 2, 3 ORDER BY 4 DESC""").fetchall()
    return [{"version": v, "model": m, "run_label": r, "targets": n} for v, m, r, n in rows]


def single_version(interp):
    """해석이 한 버전, 한 모델이면 그 버전. 아니면 None (섞여 있음)."""
    versions = {i["version"] for i in interp}
    return versions.pop() if len(versions) == 1 else None


def header_html(ov, periods_label, interp, grp, n_flagged=None) -> str:
    version = single_version(interp)
    c = quality.classification(version) if version else None
    badges = ('<span class="badge fake">가상 데이터</span>' if ov["fake"]
              else '<span class="badge warn">실제 데이터 (검수 전 외부 공유 금지)</span>')
    docs = ", ".join(f"{DOC_TYPE_NAMES.get(k, k)} {v}" for k, v in sorted(ov["docs"].items()))
    runs = "; ".join(f"프롬프트 {i['version']}, {i['model']}, 실행 {i['run_label']} (대상 {i['targets']}건)" for i in interp)
    mixed = ("" if version or not interp else
             '<div class="note"><span class="badge warn">주의</span>해석이 서로 다른 프롬프트 버전으로 섞여 있어 정확도를 싣지 않습니다. '
             '평가한 한 버전으로 되돌린 뒤(python -m structuring restore) 다시 만드세요.</div>')
    if c:
        acc = (f"<div><b>{pct(c['value'])}</b><span>분류 정확도 ({e(c['metric'])}, {e(version)} {c['runs']}회 평균, "
               f"{pct(c['min'])}~{pct(c['max'])}). 가상 데이터의 정답과 비교한 값이며 실제 문서에서는 다를 수 있음</span></div>")
    else:
        acc = "<div><b>-</b><span>이 해석 버전의 분류 정확도는 평가되지 않았습니다</span></div>"
    if grp:
        gr = (f"<div><b>{pct(grp['recall'])}</b><span>묶기 재현율: 같은 프로젝트의 페이지 쌍 중 하나로 묶인 비율. 잘못 묶은 쌍 "
              f"{grp['wrong_pairs']}개. 나머지는 따로 세어지므로 활동 수는 실제보다 많게 나올 수 있어 보조 지표로만 쓴다</span></div>")
    else:
        gr = "<div><b>-</b><span>이 해석 버전의 묶기 재현율은 측정되지 않았습니다</span></div>"
    flagged = ("" if n_flagged is None else
               f'<div class="note">정답과 다른 창업 신호 {n_flagged}건(오탐 가능)은 이 리포트에서 빼고 별도 확인 목록으로 두었습니다.</div>')
    return f"""
<h1>창업지원단 탐색, 발굴 리포트</h1>
<div>{badges}<span class="badge est">LLM 해석은 검수 전 ({ov['unreviewed']}건 검수됨)</span></div>
<div class="note"><b>해석: {e(runs) if runs else '기록 없음 (llm_runs 가 비어 있음)'}</b></div>
{mixed}
<div class="kv">
 <div><b>{e(month_range(ov))}</b><span>데이터 기간 (활동, 회의 기준)</span></div>
 <div><b>{ov['docs_total']}건</b><span>현재 버전 문서: {e(docs)}</span></div>
 <div><b>{ov['acts_done']} / {ov['acts']}건</b><span>LLM 구조화가 끝난 활동</span></div>
 {acc}
 {gr}
</div>
{flagged}
<p class="sub">주 지표는 분야별 활동 동아리 수입니다. 숫자 아래 &quot;근거&quot;를 펼치면 문서와 페이지가 나옵니다.
비교 기간: {e(periods_label)}</p>"""


def section_topics(t) -> str:
    labels = t["periods"]
    head = "".join(f"<th>{e(p)} 동아리 수</th>" for p in labels)
    rows, empty = [], []
    for row in t["topics"]:
        bp = row["by_period"]
        if all(bp[p]["orgs"] == 0 for p in labels):
            empty.append(row["name"])
            continue
        cells = []
        for p in labels:
            b = bp[p]
            orgs = ", ".join(b["org_names"])
            cells.append(f"<td><b>{b['orgs']}</b><div class='aux'>{e(orgs)}</div>"
                         f"{details('근거 ' + str(b['pages']) + '페이지', trend_evidence(b['evidence']))}</td>")
        first, last = bp[labels[0]], bp[labels[-1]]
        diff = last["orgs"] - first["orgs"]
        sign = f"+{diff}" if diff > 0 else str(diff)
        acts = " &rarr; ".join(f"{bp[p]['activities']}" for p in labels)
        pages = " &rarr; ".join(f"{bp[p]['pages']}" for p in labels)
        rows.append(f"<tr><td>{e(row['name'])}</td>{''.join(cells)}<td class='n'><b>{sign}</b></td>"
                    f"<td class='n'>{acts}<div class='aux'>추정치, 페이지 {pages}</div></td></tr>")
    note = f"<p class='aux'>두 기간 모두 활동이 없는 분야: {e(', '.join(empty))}</p>" if empty else ""
    return f"""
<h2>1. 관심 분야: 기간별 활동 동아리 수</h2>
<div class="note"><span class="badge est">추정치</span>{e(t['caution'])}</div>
<table><tr><th>분야</th>{head}<th>동아리 수 증감</th><th>활동 수 (보조, 추정)</th></tr>{''.join(rows)}</table>{note}"""


def section_pain(p, top=5) -> str:
    cards = []
    for rank, c in enumerate(p["categories"][:top], 1):
        src = ", ".join(f"{SOURCE_NAMES[s]} {n}" for s, n in c["by_source"].items() if n)
        quotes = "".join(
            f"<div style='margin:6px 0'><q>{e(q['quote'])}</q><div class='src'>{e(SOURCE_NAMES[q['source']])}"
            f"{' / ' + e(q['org']) if q['org'] else ''} / {e(q['month'])} / {e(loc(q['doc'], q['page']) or q['where'])}"
            f"{' (' + e(q['where']) + ')' if q['doc'] else ''}</div></div>" for q in c["quotes"])
        allq = [f"<q>{e(q['quote'])}</q> {e(SOURCE_NAMES[q['source']])} / {e(q['month'])} / "
                f"{e(loc(q['doc'], q['page']) or q['where'])}{' (' + e(q['where']) + ')' if q['doc'] else ''}"
                for q in c["all"]]
        cards.append(f"""<div class="card"><h3>{rank}. {e(PAIN_NAMES.get(c['category'], c['category']))}
 &mdash; {c['count']}건 <span class="aux">(출처별: {e(src)} / 동아리가 특정된 건의 동아리 수 {c['orgs']})</span></h3>
 {quotes}{details('이 분류 원문 전체 ' + str(c['count']) + '건과 출처', allq)}</div>""")
    return f"""
<h2>2. 반복 애로사항 TOP {top}</h2>
<p class="sub">전체 {p['total']}건 (회의록 {p['by_source']['meeting']}, 만족도 {p['by_source']['survey']},
메모 {p['by_source']['note']}). 만족도, 일부 메모는 동아리가 특정되지 않아 동아리 수에 잡히지 않습니다.</p>
{''.join(cards)}"""


def section_watch(w) -> str:
    cards = []
    for x in w:
        chips = "".join(f"<span class='badge est'>{e(SIGNAL_NAMES[s])}</span>" for s in x["signal_types"])
        rows = "".join(
            f"<tr><td class='n'>{e(s['month'])}</td><td>{e(SIGNAL_NAMES[s['type']])}"
            f"<div><span class='badge {'est' if s['review_status'] == 'auto' else 'fake'}'>"
            f"{'검수 전' if s['review_status'] == 'auto' else '검수됨 (' + e(s['review_status']) + ')'}</span></div></td>"
            f"<td><q>{e(s['quote'])}</q></td><td class='src'>{e(loc(s['doc'], s['page']))}</td></tr>" for s in x["signals"])
        cards.append(f"""<div class="card"><h3>{e(x['org'])} <span class="aux">신호 {len(x['signals'])}건,
 종류 {len(x['signal_types'])}가지</span></h3><div>{chips}</div>
 <table><tr><th>월</th><th>신호</th><th>근거 문장</th><th>문서, 페이지</th></tr>{rows}</table></div>""")
    body = "".join(cards) or "<p>창업 신호가 잡힌 동아리가 없습니다.</p>"
    return f"""
<h2>3. 주목할 동아리 (창업 신호)</h2>
<div class="note">모든 신호는 LLM 해석이며 <b>검수 전</b>입니다. 동아리 내부용 배포, 보안, 디자인 대회 수상처럼 창업 신호가 아닌 것이
섞여 있을 수 있으니 근거 문장을 확인한 뒤 판단하세요.</div>{body}"""


def gold_signals(labels_path) -> tuple[set, set]:
    """정답의 창업 신호: 활동 (문서, 페이지, 종류), 회의 (문서, 종류)."""
    L = json.loads(Path(labels_path).read_text(encoding="utf-8"))
    acts = {(a["doc"], a["page_no"], s["type"]) for a in L["activities"] for s in a["llm"]["startup_signals"]}
    meets = {(m["doc"], s["type"]) for m in L["meetings"] for s in m["startup_signals"]}
    return acts, meets


def split_by_labels(watch, labels_path):
    """정답에 없는 신호를 (오탐 가능) 빼서 따로 돌려준다. → (남은 워치리스트, 확인 목록)"""
    acts, meets = gold_signals(labels_path)
    kept, flagged = [], []
    for x in watch:
        ok = []
        for s in x["signals"]:
            key_ok = ((s["doc"], s["page"], s["type"]) in acts if s["kind"] == "activity"
                      else (s["doc"], s["type"]) in meets)
            (ok if key_ok else flagged).append(s if key_ok else {**s, "org": x["org"]})
        if ok:
            kept.append({"org": x["org"], "signal_types": sorted({s["type"] for s in ok}), "signals": ok})
    kept.sort(key=lambda x: (-len(x["signal_types"]), x["org"]))
    return kept, flagged


def render_flagged(flagged, labels_path) -> str:
    lines = [f"# 창업 신호 확인 목록 ({date.today():%Y-%m-%d})", "",
             f"정답({Path(labels_path).name})에 없는 신호 {len(flagged)}건. 오탐 가능성이 있어 리포트 본문에서 뺐다. "
             "근거 문장을 보고 정답 쪽이 맞는지, 모델 쪽이 맞는지 확인한다.", "",
             "| 동아리 | 월 | 신호 | 근거 문장 | 문서, 페이지 |", "|---|---|---|---|---|"]
    for s in sorted(flagged, key=lambda s: (s["org"], s["month"], s["type"])):
        lines.append(f"| {s['org']} | {s['month']} | {SIGNAL_NAMES[s['type']]} ({s['type']}) | {s['quote']} | "
                     f"{loc(s['doc'], s['page'])} |")
    return "\n".join(lines) + "\n"


def build_html(conn, periods, pain_start=None, pain_end=None, labels_path=None) -> tuple[str, dict]:
    ov = overview(conn)
    interp = interpretation(conn)
    version = single_version(interp)
    grp = quality.grouping(version) if version else None
    t = trend_overview(conn, periods, grouping_recall=grp["recall"] if grp else None)
    p = pain_point_stats(conn, pain_start, pain_end)
    w = startup_watchlist(conn)
    flagged = None
    if labels_path and Path(labels_path).exists():
        w, flagged = split_by_labels(w, labels_path)
    label = ", ".join(f"{a} {b}~{c}" for a, b, c in periods)
    cls = quality.classification(version) if version else None
    src = ", ".join(x for x in (cls and cls["source"], grp and grp["source"]) if x) or "측정값 없음"
    doc = f"""<!doctype html><html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>창업지원단 탐색, 발굴 리포트</title>
<style>{CSS}</style></head><body><main>
{header_html(ov, label, interp, grp, None if flagged is None else len(flagged))}
{section_topics(t)}
{section_pain(p)}
{section_watch(w)}
<footer>생성일 {date.today():%Y-%m-%d}. 숫자는 SQL 로 계산했고 문장은 원문 인용입니다. 분류 정확도와 묶기 재현율은
가상 데이터로 측정한 값입니다 ({e(src)}).</footer>
</main></body></html>"""
    return doc, {"overview": ov, "interpretation": interp, "trend": t, "pain": p, "watch": w,
                 "flagged": flagged or []}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m tools.report", description="탐색, 발굴 리포트 (HTML 한 장)")
    ap.add_argument("--out", default="reports/explore_{date}.html", help="저장 경로 ({date} 와 <날짜> 는 오늘 날짜)")
    ap.add_argument("--periods", default=DEFAULT_PERIODS, help="라벨=YYYY-MM:YYYY-MM 를 쉼표로 (기본 1학기, 2학기)")
    ap.add_argument("--pain-start")
    ap.add_argument("--pain-end")
    ap.add_argument("--labels", default=str(config.REPO_DIR / "data" / "fake" / "eval" / "labels.json"),
                    help="정답 파일. 있으면 정답에 없는 창업 신호를 본문에서 빼고 확인 목록으로 출력 (가상 데이터 전용)")
    ap.add_argument("--no-labels", action="store_true", help="정답과 대조하지 않음")
    args = ap.parse_args(argv)
    today = f"{date.today():%Y-%m-%d}"
    out = Path(args.out.replace("{date}", today).replace("<날짜>", today))
    labels = None if args.no_labels else args.labels
    with psycopg.connect(config.database_url()) as conn:
        doc, data = build_html(conn, parse_periods(args.periods), args.pain_start, args.pain_end, labels)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(doc, encoding="utf-8")
    print(out.resolve())
    if labels and Path(labels).exists():
        check = out.with_name(out.stem + "_check.md")
        text = render_flagged(data["flagged"], labels)
        check.write_text(text, encoding="utf-8")
        print(f"\n{text}\n확인 목록 파일: {check.resolve()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
