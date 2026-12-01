"""두 eval 결과(.json) 비교: 지표별 점수, 틀린 사례 수, 토큰, 시간 + 한 모델만 맞힌 사례(원문 발췌와 함께).

    python -m structuring compare reports/v1_lite_<날짜>.json reports/v1_flash_<날짜>.json
"""
import datetime as dt
import json
from pathlib import Path

from .evaluate import REPORT_DIR, match_pains, pct

EXAMPLES = 8          # 종류마다 원문과 함께 보여 줄 사례 수


def _fmt(key, v):
    if v is None:
        return "-"
    if isinstance(v, float) and ("율" in key or "정확도" in key or "F1" in key or "정밀도" in key):
        return pct(v)
    if key.startswith("소요 시간"):
        return f"{int(v) // 60}분 {int(v) % 60}초"
    return f"{v:,}" if isinstance(v, (int, float)) else str(v)


def _excerpt(text, n=120):
    t = " ".join((text or "").split())
    return t if len(t) <= n else t[:n] + "..."


def _pain_status(gold, pred):
    """정답 애로사항마다 'ok' / 'wrong:<예측 분류>' / 'missed'."""
    pairs, missed, _ = match_pains(gold, pred)
    st = {}
    for g, p in pairs:
        st[(g[0], g[1])] = "ok" if g[0] == p[0] else f"wrong:{p[0]}"
    for g in missed:
        st[(g[0], g[1])] = "missed"
    return st


def compare(a, b, L, E):
    na, nb = a.get("tag") or "A", b.get("tag") or "B"
    pa, pb = a["pred"], b["pred"]
    diffs = {"분야": [], "활동 유형": [], "창업 신호 (활동)": [], "창업 신호 (회의)": [], "hard negative": [], "애로사항": []}

    def who(ok_a, ok_b):
        return f"{na}만 맞힘" if ok_a and not ok_b else f"{nb}만 맞힘"

    for g in L["activities"]:
        k = f"{g['doc']}#{g['page_no']}"
        if k not in pa["activities"] or k not in pb["activities"]:
            continue
        xa, xb, gl = pa["activities"][k], pb["activities"][k], g["llm"]
        head = f"{g['doc']} p{g['page_no']} '{gl['title_reference']}'"
        body = _excerpt(xa["body"])
        for name, gold, va, vb in (("분야", sorted(gl["topics"]), xa["topics"], xb["topics"]),
                                   ("활동 유형", gl["activity_type"], xa["type"], xb["type"]),
                                   ("창업 신호 (활동)", sorted({s["type"] for s in gl["startup_signals"]}),
                                    xa["signals"], xb["signals"])):
            if (va == gold) != (vb == gold):
                diffs[name].append(f"**{who(va == gold, vb == gold)}** {head}: 정답 {gold} / {na} {va} / {nb} {vb}"
                                   f"\n  - 원문: {body}")
    for m in L["meetings"]:
        if m["doc"] not in pa["meetings"] or m["doc"] not in pb["meetings"]:
            continue
        gold = sorted({s["type"] for s in m["startup_signals"]})
        va, vb = pa["meetings"][m["doc"]]["signals"], pb["meetings"][m["doc"]]["signals"]
        if (va == gold) != (vb == gold):
            diffs["창업 신호 (회의)"].append(f"**{who(va == gold, vb == gold)}** {m['doc']}: 정답 {gold} / {na} {va} / "
                                         f"{nb} {vb}\n  - 원문: {_excerpt(pa['meetings'][m['doc']]['text'], 200)}")
    for h in E["startup_hard_negatives"]:
        k = f"{h['doc']}#{h['page_no']}"
        if k in pa["activities"] and k in pb["activities"]:
            sa, sb = pa["activities"][k]["signals"], pb["activities"][k]["signals"]
            if bool(sa) != bool(sb):
                diffs["hard negative"].append(f"**{who(not sa, not sb)}** {h['doc']} p{h['page_no']} '{h['title']}': "
                                              f"{na} {sa} / {nb} {sb} ({h['why']})"
                                              f"\n  - 원문: {_excerpt(pa['activities'][k]['body'])}")
    sources = (("회의록", "meetings", [(m["doc"], m["pain_points"]) for m in L["meetings"]]),
               ("만족도", "surveys", [(s["response_id"], s["pain_points"]) for s in L["survey_responses"]]),
               ("메모", "notes", [(n["note_id"], n["pain_points"]) for n in L["staff_notes"]]))
    for src, key, rows in sources:
        for target, gp in rows:
            if target not in pa[key] or target not in pb[key]:
                continue
            gold = [(p["category"], p["quote"]) for p in gp]
            sa = _pain_status(gold, [tuple(x) for x in pa[key][target]["pains"]])
            sb = _pain_status(gold, [tuple(x) for x in pb[key][target]["pains"]])
            for g in gold:
                if (sa[g] == "ok") != (sb[g] == "ok"):
                    diffs["애로사항"].append(f"**{who(sa[g] == 'ok', sb[g] == 'ok')}** [{src}] {target}: 정답 {g[0]} / "
                                         f"{na} {sa[g]} / {nb} {sb[g]}\n  - 원문: {_excerpt(g[1])}")
    return diffs


def render(a, b, diffs, today):
    na, nb = a.get("tag") or "A", b.get("tag") or "B"
    lines = [f"# 모델 비교 ({a['version']}, {today})", "",
             f"- {na}: {', '.join(a['models'])}", f"- {nb}: {', '.join(b['models'])}", "",
             "## 지표", "", f"| 지표 | {na} | {nb} |", "|---|---|---|"]
    for k in a["summary"]:
        lines.append(f"| {k} | {_fmt(k, a['summary'][k])} | {_fmt(k, b['summary'].get(k))} |")
    lines += ["", "## 한 모델만 맞힌 사례", "", f"| 종류 | {na}만 맞힘 | {nb}만 맞힘 |", "|---|---|---|"]
    for k, items in diffs.items():
        lines.append(f"| {k} | {sum(1 for x in items if x.startswith(f'**{na}만'))} | "
                     f"{sum(1 for x in items if x.startswith(f'**{nb}만'))} |")
    for k, items in diffs.items():
        if items:
            lines += ["", f"### {k} ({len(items)}건, 원문과 함께 {min(len(items), EXAMPLES)}건)", ""]
            lines += [f"- {x}" for x in items[:EXAMPLES]]
    return "\n".join(lines) + "\n"


def write_compare(a_path, b_path, labels_path, out=None):
    a = json.loads(Path(a_path).read_text(encoding="utf-8"))
    b = json.loads(Path(b_path).read_text(encoding="utf-8"))
    labels_path = Path(labels_path)
    L = json.loads(labels_path.read_text(encoding="utf-8"))
    E = json.loads((labels_path.parent / "expected_stats.json").read_text(encoding="utf-8"))
    today = dt.date.today().isoformat()
    text = render(a, b, compare(a, b, L, E), today)
    path = Path(out) if out else REPORT_DIR / f"{a['version']}_compare_{today}.md"
    path.parent.mkdir(exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path, text.split("## 한 모델만")[0]
