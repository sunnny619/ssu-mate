"""DB 의 LLM 결과를 labels.json 정답과 비교한 리포트 → structuring/reports/<버전>_<날짜>.md

대조 기준: club_union 폴더의 현재 버전 문서(is_current)의 활동, 회의. 정답의 doc(파일 경로) + page_no 로 맞춘다.
  - edge_cases 는 ingest 경계 사례 시험용이라 대조하지 않는다 (같은 활동이 원본과 겹치는 파일이 있음).
  - 그래서 수정본(edge_cases/codeitda_2026-05_v2)으로 대체된 club_union/codeitda_2026-05 는 현재 버전이 아니고
    v2 는 edge_cases 라서, 이 달의 활동은 대조에서 빠진다.
애로사항은 같은 대상(회의, 응답, 메모) 안에서 인용이 서로 포함되거나 비슷한 것(SequenceMatcher 0.6 이상)끼리 짝짓는다.
"""
import datetime as dt
import json
from collections import defaultdict
from difflib import SequenceMatcher
from pathlib import Path

from . import vocab
from .validate import quote_in, squash

REPORT_DIR = Path(__file__).resolve().parent / "reports"
TOPIC_TARGET, HARD_NEG_TARGET = 0.90, 0
EVAL_PREFIX = "club_union/"      # 대조할 문서 (edge_cases 는 ingest 시험용)


# ── 순수 함수 (테스트 대상) ──
def prf(tp, fp, fn):
    p = tp / (tp + fp) if tp + fp else None
    r = tp / (tp + fn) if tp + fn else None
    f = 2 * p * r / (p + r) if p and r else (0.0 if p is not None and r is not None else None)
    return p, r, f


def quotes_match(a, b) -> bool:
    a, b = squash(a), squash(b)
    if not a or not b:
        return False
    return a in b or b in a or SequenceMatcher(None, a, b).ratio() >= 0.6


def match_pains(gold, pred):
    """같은 대상 안의 정답·예측 애로사항 [(category, quote)] 짝짓기 → (짝 [(g, p)], 놓친 정답, 남은 예측)."""
    used, pairs, missed = set(), [], []
    for g in gold:
        best = next((i for i, p in enumerate(pred) if i not in used and quotes_match(g[1], p[1])), None)
        if best is None:
            missed.append(g)
        else:
            used.add(best)
            pairs.append((g, pred[best]))
    return pairs, missed, [p for i, p in enumerate(pred) if i not in used]


def pct(x):
    return "-" if x is None else f"{x * 100:.1f}%"


# ── 예측 읽기: DB 또는 저장된 예측 JSON → 같은 모양 ──
#   acts[(doc, page)] = {title, type, roles(set), topics(set), structured, body, evidence, signals[(type, quote)]}
#   meets[doc] = {text, pains[(cat, quote)], signals[(type, quote)]}, survs[response_id], notes[squash(content)]
#   현재 버전 문서 전체를 읽고, 대조 범위(EVAL_PREFIX)는 score() 에서 거른다.
def _activities(conn):
    rows = conn.execute("""
        SELECT d.file_path, a.source_page, a.id, a.title, a.activity_type, coalesce(a.roles, '{}'),
               coalesce(array_agg(t.code) FILTER (WHERE t.code IS NOT NULL), '{}'), a.structured_at IS NOT NULL,
               a.body, a.evidence_quote
        FROM activities a JOIN documents d ON d.id = a.document_id
        LEFT JOIN activity_topics at ON at.activity_id = a.id LEFT JOIN topics t ON t.id = at.topic_id
        WHERE d.is_current GROUP BY d.file_path, a.id""").fetchall()
    sig = defaultdict(list)
    for aid, typ, q in conn.execute("SELECT activity_id, signal_type, evidence_quote FROM startup_signals "
                                    "WHERE activity_id IS NOT NULL"):
        sig[aid].append((typ, q))
    return {(r[0], r[1]): {"id": r[2], "title": r[3], "type": r[4], "roles": set(r[5]), "topics": set(r[6]),
                           "structured": r[7], "body": r[8], "evidence": r[9], "signals": sig[r[2]]} for r in rows}


def _meetings(conn):
    out = {}
    for mid, path, *secs in conn.execute(f"""
            SELECT m.id, d.file_path, {', '.join('m.' + c for c in vocab.MEETING_SECTIONS.values())}
            FROM meetings m JOIN documents d ON d.id = m.document_id WHERE d.is_current"""):
        out[path] = {"id": mid, "text": "\n".join(s for s in secs if s), "pains": [], "signals": []}
    by_id = {v["id"]: v for v in out.values()}
    for mid, cat, q in conn.execute("SELECT meeting_id, category, quote FROM pain_points WHERE meeting_id IS NOT NULL"):
        if mid in by_id:
            by_id[mid]["pains"].append((cat, q))
    for mid, typ, q in conn.execute("SELECT meeting_id, signal_type, evidence_quote FROM startup_signals "
                                    "WHERE meeting_id IS NOT NULL"):
        if mid in by_id:
            by_id[mid]["signals"].append((typ, q))
    return out


def _surveys(conn):
    out = {}
    for rid, texts in conn.execute("SELECT response_id, free_texts FROM survey_responses"):
        out[rid] = {"text": "\n".join(str(v) for v in texts.values()), "pains": []}
    for rid, cat, q in conn.execute("""SELECT r.response_id, p.category, p.quote FROM pain_points p
                                       JOIN survey_responses r ON r.id = p.survey_response_id"""):
        out[rid]["pains"].append((cat, q))
    return out


def _notes(conn):
    out = {}
    for nid, content in conn.execute("SELECT id, content FROM staff_notes"):
        out[squash(content)] = {"id": nid, "text": content, "pains": []}
    by_id = {v["id"]: v for v in out.values()}
    for nid, cat, q in conn.execute("SELECT staff_note_id, category, quote FROM pain_points WHERE staff_note_id IS NOT NULL"):
        by_id[nid]["pains"].append((cat, q))
    return out


def load_db(conn) -> dict:
    return {"acts": _activities(conn), "meets": _meetings(conn), "survs": _surveys(conn), "notes": _notes(conn)}


def from_pred_json(pred, L) -> dict:
    """eval 이 저장한 예측 JSON(pred) → load_db 와 같은 모양. 예전 JSON 에 없는 칸(인용)은 None."""
    acts = {}
    for k, p in pred["activities"].items():
        doc, page = k.rsplit("#", 1)
        acts[(doc, int(page))] = {"title": p.get("title"), "type": p.get("type"), "roles": set(p.get("roles", [])),
                                  "topics": set(p.get("topics", [])), "structured": p.get("type") is not None,
                                  "body": p.get("body"), "evidence": p.get("evidence"),
                                  "signals": [tuple(s) for s in p["signal_quotes"]] if "signal_quotes" in p
                                  else [(t, None) for t in p.get("signals", [])]}
    meets = {d: {"text": m.get("text"), "pains": [tuple(x) for x in m.get("pains", [])],
                 "signals": [tuple(s) for s in m["signal_quotes"]] if "signal_quotes" in m
                 else [(t, None) for t in m.get("signals", [])]} for d, m in pred["meetings"].items()}
    survs = {k: {"text": v.get("text"), "pains": [tuple(x) for x in v.get("pains", [])]}
             for k, v in pred["surveys"].items()}
    content = {n["note_id"]: squash(n["content"]) for n in L["staff_notes"]}
    notes = {content.get(k, k): {"text": v.get("text"), "pains": [tuple(x) for x in v.get("pains", [])]}
             for k, v in pred["notes"].items()}
    return {"acts": acts, "meets": meets, "survs": survs, "notes": notes}


def pred_json(data, L) -> dict:
    """대상별 예측 (모델 비교, 반복 실행 비교, 다시 채점용). 틀린 사례를 원문과 같이 보여 주려고 본문을 함께 둔다."""
    note_id = {squash(n["content"]): n["note_id"] for n in L["staff_notes"]}
    return {
        "activities": {f"{d}#{pg}": {"title": p["title"], "type": p["type"], "topics": sorted(p["topics"]),
                                     "roles": sorted(p["roles"]), "signals": sorted({t for t, _ in p["signals"]}),
                                     "signal_quotes": sorted(p["signals"]), "evidence": p.get("evidence"),
                                     "body": p["body"]} for (d, pg), p in data["acts"].items()},
        "meetings": {d: {"signals": sorted({t for t, _ in m["signals"]}), "signal_quotes": sorted(m["signals"]),
                         "pains": m["pains"], "text": m["text"]} for d, m in data["meets"].items()},
        "surveys": {k: {"pains": v["pains"], "text": v["text"]} for k, v in data["survs"].items()},
        "notes": {note_id.get(k, k): {"pains": v["pains"], "text": v["text"]} for k, v in data["notes"].items()},
    }


def load_labels(labels_path):
    labels_path = Path(labels_path)
    L = json.loads(labels_path.read_text(encoding="utf-8"))
    E = json.loads((labels_path.parent / "expected_stats.json").read_text(encoding="utf-8"))
    return L, E


# ── 채점 (예측 + 정답 → 지표, 틀린 사례) ──
def score(data, L, E, prefix=EVAL_PREFIX):
    acts = {k: v for k, v in data["acts"].items() if k[0].startswith(prefix)}
    meets = {k: v for k, v in data["meets"].items() if k.startswith(prefix)}
    survs, notes = data["survs"], data["notes"]
    r = {"cases": defaultdict(list)}

    # 활동: 유형, 분야, 역할
    matched = [(g, acts[(g["doc"], g["page_no"])]) for g in L["activities"] if (g["doc"], g["page_no"]) in acts]
    r["act_matched"], r["act_labels"], r["act_db"] = len(matched), len(L["activities"]), len(acts)
    r["act_structured"] = sum(1 for _, p in matched if p["structured"])
    r["type_acc"] = sum(1 for g, p in matched if p["type"] == g["llm"]["activity_type"]) / len(matched)
    r["topic_exact"] = sum(1 for g, p in matched if p["topics"] == set(g["llm"]["topics"])) / len(matched)
    per_topic = {}
    codes = (L.get("taxonomy") or {}).get("topics") or sorted(
        {c for g, p in matched for c in list(p["topics"]) + list(g["llm"]["topics"])})
    for code in codes:
        tp = sum(1 for g, p in matched if code in p["topics"] and code in g["llm"]["topics"])
        fp = sum(1 for g, p in matched if code in p["topics"] and code not in g["llm"]["topics"])
        fn = sum(1 for g, p in matched if code not in p["topics"] and code in g["llm"]["topics"])
        per_topic[code] = (tp, fp, fn, *prf(tp, fp, fn))
    r["per_topic"] = per_topic
    rtp = sum(len(p["roles"] & set(g["llm"]["roles"])) for g, p in matched)
    rfp = sum(len(p["roles"] - set(g["llm"]["roles"])) for g, p in matched)
    rfn = sum(len(set(g["llm"]["roles"]) - p["roles"]) for g, p in matched)
    r["roles"] = (rtp, rfp, rfn, *prf(rtp, rfp, rfn))
    for g, p in matched:
        if p["topics"] != set(g["llm"]["topics"]):
            r["cases"]["topic"].append(f"{g['doc']} p{g['page_no']} '{g['llm']['title_reference']}': "
                                       f"정답 {sorted(g['llm']['topics'])} / 결과 {sorted(p['topics'])}")
        if p["type"] != g["llm"]["activity_type"]:
            r["cases"]["type"].append(f"{g['doc']} p{g['page_no']} '{g['llm']['title_reference']}': "
                                      f"정답 {g['llm']['activity_type']} / 결과 {p['type']}")

    # 창업 신호: (대상, 유형) 쌍
    gold_sig, pred_sig = set(), set()
    for g, p in matched:
        gold_sig |= {(("act", g["doc"], g["page_no"]), s["type"]) for s in g["llm"]["startup_signals"]}
        pred_sig |= {(("act", g["doc"], g["page_no"]), t) for t, _ in p["signals"]}
    for m in L["meetings"]:
        if m["doc"] in meets:
            gold_sig |= {(("meet", m["doc"]), s["type"]) for s in m["startup_signals"]}
            pred_sig |= {(("meet", m["doc"]), t) for t, _ in meets[m["doc"]]["signals"]}
    tp, fp, fn = len(gold_sig & pred_sig), len(pred_sig - gold_sig), len(gold_sig - pred_sig)
    r["signals"] = (tp, fp, fn, *prf(tp, fp, fn))
    r["cases"]["signal_fp"] = sorted(f"{k[1]} {k[2] if len(k) > 2 else ''} {t}".strip() for k, t in pred_sig - gold_sig)
    r["cases"]["signal_fn"] = sorted(f"{k[1]} {k[2] if len(k) > 2 else ''} {t}".strip() for k, t in gold_sig - pred_sig)
    hn = [h for h in E["startup_hard_negatives"] if h["doc"].startswith(prefix)]
    hits = [h for h in hn if (h["doc"], h["page_no"]) in acts and acts[(h["doc"], h["page_no"])]["signals"]]
    r["hard_neg"] = (len(hits), len(hn))
    r["cases"]["hard_neg"] = [f"{h['doc']} p{h['page_no']} '{h['title']}': 붙인 신호 "
                              f"{[t for t, _ in acts[(h['doc'], h['page_no'])]['signals']]} ({h['why']})" for h in hits]

    # 애로사항: 출처별
    sources = {
        "회의록": [(meets[m["doc"]]["pains"], [(p["category"], p["quote"]) for p in m["pain_points"]], m["doc"])
                for m in L["meetings"] if m["doc"] in meets],
        "만족도": [(survs[s["response_id"]]["pains"], [(p["category"], p["quote"]) for p in s["pain_points"]],
                 s["response_id"]) for s in L["survey_responses"] if s["response_id"] in survs],
        "메모": [(notes[squash(n["content"])]["pains"], [(p["category"], p["quote"]) for p in n["pain_points"]],
                n["note_id"]) for n in L["staff_notes"] if squash(n["content"]) in notes],
    }
    r["pain"] = {}
    for src, rows in sources.items():
        n_gold = n_pred = n_pair = n_cat = 0
        for pred, gold, where in rows:
            pairs, missed, extra = match_pains(gold, pred)
            n_gold, n_pred, n_pair = n_gold + len(gold), n_pred + len(pred), n_pair + len(pairs)
            n_cat += sum(1 for g, p in pairs if g[0] == p[0])
            r["cases"]["pain"] += [f"[{src}] {where} 분류 틀림: 정답 {g[0]} / 결과 {p[0]} - {g[1][:50]}"
                                   for g, p in pairs if g[0] != p[0]]
            r["cases"]["pain"] += [f"[{src}] {where} 놓침 ({g[0]}): {g[1][:50]}" for g in missed]
            r["cases"]["pain"] += [f"[{src}] {where} 정답에 없음 ({p[0]}): {p[1][:50]}" for p in extra]
        r["pain"][src] = {"gold": n_gold, "pred": n_pred, "pairs": n_pair,
                          "cat_acc": n_cat / n_pair if n_pair else None,
                          "recall": n_pair / n_gold if n_gold else None,
                          "precision": n_pair / n_pred if n_pred else None}

    # 인용 유효율: 저장된 인용이 원문에 있는가 (검증을 거쳤으므로 100% 여야 정상). 예전 JSON 처럼 인용이 없으면 뺀다
    quotes = [(p["body"], p.get("evidence")) for p in data["acts"].values() if p.get("evidence")]
    quotes += [(p["body"], q) for p in data["acts"].values() for _, q in p["signals"]]
    quotes += [(m["text"], q) for m in data["meets"].values() for _, q in m["pains"] + m["signals"]]
    quotes += [(s["text"], q) for s in survs.values() for _, q in s["pains"]]
    quotes += [(n["text"], q) for n in notes.values() for _, q in n["pains"]]
    quotes = [(t, q) for t, q in quotes if q is not None]
    r["quotes"] = (sum(1 for text, q in quotes if quote_in(q, text)), len(quotes))
    return r


# ── 호출 기록 ──
def db_stats(conn, version, model=None, run_label=None) -> dict:
    """대상별 마지막 기록 (model, run_label 로 거를 수 있음). 토큰과 시간은 그 마지막 기록을 만든 호출만 센다
    (시험 실행이나 다른 모델, 다른 회차의 호출이 섞이지 않게)."""
    last = """SELECT DISTINCT ON (target_table, target_id) * FROM llm_runs
              WHERE prompt_version = %(v)s AND model LIKE %(m)s AND (%(r)s::text IS NULL OR run_label = %(r)s)
              ORDER BY target_table, target_id, id DESC"""
    prm = {"v": version, "m": (model or "") + "%", "r": run_label}
    s = {"runs": dict(conn.execute(f"SELECT status, count(*) FROM ({last}) l GROUP BY 1", prm).fetchall())}
    s["tokens"] = conn.execute(f"""SELECT coalesce(sum(input_tokens), 0), coalesce(sum(output_tokens), 0),
                                          count(DISTINCT call_id),
                                          extract(epoch FROM max(created_at) - min(created_at))
                                   FROM llm_runs WHERE call_id IN (SELECT call_id FROM ({last}) l)""", prm).fetchone()
    s["models"] = [m for m, in conn.execute(f"SELECT DISTINCT model FROM ({last}) l", prm)]
    s["invalid_list"] = [f"{t}#{i} {st}: {(e or '')[:150]}" for t, i, st, e in conn.execute(
        f"SELECT target_table, target_id, status, error FROM ({last}) l WHERE status <> 'ok' ORDER BY 1, 2", prm)]
    s["survey_month_fallback"] = conn.execute("""
        SELECT count(*) FROM pain_points p JOIN survey_responses s ON s.id = p.survey_response_id
        LEFT JOIN programs g ON g.id = s.program_id WHERE g.ended_on IS NULL""").fetchone()[0]
    return s


# ── 리포트 ──
def evaluate(conn, labels_path, version, model=None, run_label=None):
    L, E = load_labels(labels_path)
    data = load_db(conn)
    r = score(data, L, E)
    r.update(db_stats(conn, version, model, run_label))
    r["pred"] = pred_json(data, L)
    return r


def summary_metrics(r) -> dict:
    v, n = r["quotes"]
    return {
        "분야 집합 일치율": r["topic_exact"], "활동 유형 정확도": r["type_acc"], "역할 F1": r["roles"][5],
        "창업 신호 정밀도": r["signals"][3], "창업 신호 재현율": r["signals"][4],
        "hard negative 오탐": r["hard_neg"][0],
        **{f"애로사항 분류 정확도 ({k})": p["cat_acc"] for k, p in r["pain"].items()},
        **{f"애로사항 재현율 ({k})": p["recall"] for k, p in r["pain"].items()},
        "인용 유효율": v / n if n else None,
        "invalid": r["runs"].get("invalid", 0), "error": r["runs"].get("error", 0),
        "틀린 사례: 분야": len(r["cases"]["topic"]), "틀린 사례: 활동 유형": len(r["cases"]["type"]),
        "틀린 사례: 창업 신호 오탐": len(r["cases"]["signal_fp"]),
        "틀린 사례: 창업 신호 놓침": len(r["cases"]["signal_fn"]),
        "틀린 사례: 애로사항": len(r["cases"]["pain"]),
        "입력 토큰": r["tokens"][0], "출력 토큰": r["tokens"][1], "호출 수": r["tokens"][2],
        "소요 시간(초)": float(r["tokens"][3]) if r["tokens"][3] is not None else None,
    }


def render_report(r, version, today) -> str:
    topic_ok = r["topic_exact"] >= TOPIC_TARGET
    hn_ok = r["hard_neg"][0] <= HARD_NEG_TARGET
    sp, sr, sf = r["signals"][3:]
    rp, rr, rf = r["roles"][3:]
    lines = [
        f"# 구조화 평가 리포트 ({version}, {today})", "",
        f"- 모델: {', '.join(r['models']) or '-'}",
        f"- 활동: 정답 {r['act_labels']}건 중 DB 현재 문서와 맞춘 {r['act_matched']}건 (구조화됨 {r['act_structured']}건), "
        f"DB 현재 활동 {r['act_db']}건", "",
        "## 요약", "",
        "| 항목 | 값 | 목표 |", "|---|---|---|",
        f"| 분야 집합 일치율 | {pct(r['topic_exact'])} | 90% 이상 {'(달성)' if topic_ok else '(미달)'} |",
        f"| 활동 유형 정확도 | {pct(r['type_acc'])} | |",
        f"| 역할 F1 (P / R) | {pct(rf)} ({pct(rp)} / {pct(rr)}) | |",
        f"| 창업 신호 정밀도 / 재현율 | {pct(sp)} / {pct(sr)} (TP {r['signals'][0]}, FP {r['signals'][1]}, FN {r['signals'][2]}) | |",
        f"| hard negative 오탐 | {r['hard_neg'][0]} / {r['hard_neg'][1]} | 0건 {'(달성)' if hn_ok else '(미달)'} |",
    ]
    for src, p in r["pain"].items():
        lines.append(f"| 애로사항 분류 정확도 ({src}) | {pct(p['cat_acc'])} (짝 {p['pairs']}건, 재현율 {pct(p['recall'])}, "
                     f"정밀도 {pct(p['precision'])}) | |")
    v, n = r["quotes"]
    lines += [
        f"| 인용 유효율 | {pct(v / n if n else None)} ({v}/{n}) | 100% |",
        "| 대상별 마지막 상태 (llm_runs) | " + ", ".join(f"{k} {c}" for k, c in sorted(r["runs"].items())) + " | |",
        f"| 토큰 (입력 / 출력, 호출 {r['tokens'][2]}회) | {r['tokens'][0]:,} / {r['tokens'][1]:,} | |",
        f"| 소요 시간 (첫 호출 기록 ~ 마지막 기록) | {_dur(r['tokens'][3])} | |",
        f"| 만족도 애로사항 중 문서 수집 월로 채운 건수 | {r['survey_month_fallback']} | (사업이 연결 안 됨) |", "",
        "## 분야별 정밀도, 재현율", "", "| 분야 | TP | FP | FN | 정밀도 | 재현율 |", "|---|---|---|---|---|---|",
    ]
    lines += [f"| {c} | {tp} | {fp} | {fn} | {pct(p)} | {pct(rc)} |" for c, (tp, fp, fn, p, rc, _) in r["per_topic"].items()]

    def section(title, items, limit=30):
        if not items:
            return []
        return ["", f"## {title} ({len(items)}건)", ""] + [f"- {x}" for x in items[:limit]] + (
            [f"- ... 외 {len(items) - limit}건"] if len(items) > limit else [])

    if not topic_ok:
        lines += section("분야 틀린 사례 (목표 미달)", r["cases"]["topic"])
    if not hn_ok:
        lines += section("hard negative 오탐 (목표 미달)", r["cases"]["hard_neg"])
    lines += section("활동 유형 틀린 사례", r["cases"]["type"], 15)
    lines += section("창업 신호 오탐 (정답에 없음)", r["cases"]["signal_fp"])
    lines += section("창업 신호 놓침", r["cases"]["signal_fn"])
    lines += section("애로사항 틀린 사례", r["cases"]["pain"])
    lines += section("invalid / error 대상", r["invalid_list"])
    return "\n".join(lines) + "\n"


def _dur(sec):
    if sec is None:
        return "-"
    sec = int(float(sec))
    return f"{sec // 60}분 {sec % 60}초"


def write_report(conn, labels_path, version, tag=None, model=None):
    """리포트 <버전>[_<tag>]_<날짜>.md 와 같은 이름의 .json (요약 지표 + 대상별 예측, compare 용)."""
    today = dt.date.today().isoformat()
    r = evaluate(conn, labels_path, version, model=model)
    text = render_report(r, version, today)
    REPORT_DIR.mkdir(exist_ok=True)
    stem = f"{version}_{tag}_{today}" if tag else f"{version}_{today}"
    path = REPORT_DIR / f"{stem}.md"
    path.write_text(text, encoding="utf-8")
    (REPORT_DIR / f"{stem}.json").write_text(json.dumps(
        {"version": version, "tag": tag, "models": r["models"], "summary": summary_metrics(r), "pred": r["pred"]},
        ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    summary = "\n".join(text.split("## 분야별")[0].splitlines()[2:])
    return path, summary
