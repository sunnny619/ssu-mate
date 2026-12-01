"""반복 실행 평가: 같은 설정으로 N번 처리해 지표의 평균, 최소, 최대와 회차마다 답이 바뀐 사례를 본다.

Gemini 3.6+ 는 temperature 를 무시해 같은 입력에도 실행마다 답이 달라진다. 한 번의 실행으로는
목표 달성 여부를 판단할 수 없으므로 N번(기본 3) 처리하고 다음 기준으로 판단한다.
  - 분야 집합 일치율: N회 평균 90% 이상
  - hard negative 오탐: N회 모두 0건

    python -m structuring eval --repeat 3 --version v1 --labels new=<새 정답> --labels old=<옛 정답> --tag v1
    python -m structuring table --col "v1(새 정답)=reports/x.json:new" ... [--scope-json 예전_예측.json --scope-labels 옛_정답.json]
"""
import datetime as dt
import json
import statistics
from pathlib import Path

from . import evaluate as ev
from .runner import Runner

TARGETS = ["activities", "meetings", "surveys", "notes"]
FIELDS_ACT = ("type", "topics", "roles", "signals")


def parse_labels(items, default):
    """['new=path', 'old=path'] 또는 ['path'] → [(이름, 경로)]"""
    out = []
    for x in items or [default]:
        name, _, path = x.partition("=") if "=" in x else ("정답", "", x)
        out.append((name, path))
    return out


def _metrics(r, stats):
    r = dict(r)
    r.update(stats)
    return ev.summary_metrics(r)


def unstable_cases(preds, prefix=ev.EVAL_PREFIX):
    """회차마다 다른 답을 낸 [(대상, 필드, [회차별 답])]. preds = 회차별 pred_json."""
    rows = []

    def norm(v):
        return json.dumps(v, ensure_ascii=False, sort_keys=True)

    keys = sorted(set().union(*[p["activities"].keys() for p in preds]))
    for k in keys:
        if not k.startswith(prefix):
            continue
        for f in FIELDS_ACT:
            vals = [p["activities"].get(k, {}).get(f) for p in preds]
            if len({norm(v) for v in vals}) > 1:
                rows.append((f"활동 {k}", f, vals))
    for kind, label in (("meetings", "회의"), ("surveys", "만족도"), ("notes", "메모")):
        for k in sorted(set().union(*[p[kind].keys() for p in preds])):
            if kind == "meetings" and not k.startswith(prefix):
                continue
            cats = [sorted(c for c, _ in p[kind].get(k, {}).get("pains", [])) for p in preds]
            if len({norm(v) for v in cats}) > 1:
                rows.append((f"{label} {k}", "애로사항 분류", cats))
            if kind == "meetings":
                sigs = [p[kind].get(k, {}).get("signals") for p in preds]
                if len({norm(v) for v in sigs}) > 1:
                    rows.append((f"{label} {k}", "창업 신호", sigs))
    return rows


def aggregate(values):
    vals = [v for v in values if v is not None]
    if not vals:
        return {"mean": None, "min": None, "max": None, "values": values}
    return {"mean": statistics.fmean(vals), "min": min(vals), "max": max(vals), "values": values}


def run_repeat(conn, client, version, n, label_sets, tag=None, printer=print):
    stamp = dt.datetime.now().strftime("%Y%m%dT%H%M")
    labels = {name: ev.load_labels(path) for name, path in label_sets}
    first_L = labels[label_sets[0][0]][0]
    runs, preds = [], []
    for i in range(1, n + 1):
        label = f"{version}-{tag or 'rep'}-{stamp}-r{i}"
        printer(f"[{i}/{n}] {label} 처리 중 (모든 대상 다시 처리)")
        runner = Runner(conn, client, version=version, redo=True, run_label=label)
        s = runner.run(TARGETS)                      # 연속 API 오류면 StopRun 이 올라가 멈춘다
        printer(f"  처리 {s.done}, invalid {s.invalid}, error {s.error}, 토큰 {s.input_tokens:,}/{s.output_tokens:,}")
        data = ev.load_db(conn)
        stats = ev.db_stats(conn, version, run_label=label)
        runs.append({"label": label, "summary": {name: _metrics(ev.score(data, L, E), stats)
                                                 for name, (L, E) in labels.items()}})
        preds.append(ev.pred_json(data, first_L))
    agg = {name: {m: aggregate([r["summary"][name][m] for r in runs]) for m in runs[0]["summary"][name]}
           for name in labels}
    return {"version": version, "tag": tag, "n": n, "stamp": stamp, "labels": [x for x, _ in label_sets],
            "runs": runs, "aggregate": agg, "unstable": unstable_cases(preds), "models": stats["models"]}


def rescore_runs(conn, version, run_labels, label_sets, tag=None, printer=print):
    """이미 있는 반복 실행(llm_runs 의 run_label 들)을 API 호출 없이 다시 채점한다.

    회차마다 restore 로 그 회차의 출력을 DB 에 되돌린 뒤 같은 방식으로 채점하고, 마지막 회차가 DB 에 남는다.
    결과는 run_repeat 과 같은 모양이라 write_repeat, table 을 그대로 쓴다.
    """
    from . import restore

    stamp = dt.datetime.now().strftime("%Y%m%dT%H%M")
    labels = {name: ev.load_labels(path) for name, path in label_sets}
    first_L = labels[label_sets[0][0]][0]
    runs, preds = [], []
    for i, label in enumerate(run_labels, 1):
        printer(f"[{i}/{len(run_labels)}] {label} 되돌려서 채점 (API 호출 없음)")
        res = restore.restore(conn, version, label, printer=lambda x: None)
        missing = sum(len(r["missing"]) for r in res.values())
        if missing:
            printer(f"  경고: 그 회차에 기록이 없는 대상 {missing}건")
        data = ev.load_db(conn)
        stats = ev.db_stats(conn, version, run_label=label)
        runs.append({"label": label, "summary": {name: _metrics(ev.score(data, L, E), stats)
                                                 for name, (L, E) in labels.items()}})
        preds.append(ev.pred_json(data, first_L))
    agg = {name: {m: aggregate([r["summary"][name][m] for r in runs]) for m in runs[0]["summary"][name]}
           for name in labels}
    return {"version": version, "tag": tag, "n": len(run_labels), "stamp": stamp, "labels": [x for x, _ in label_sets],
            "runs": runs, "aggregate": agg, "unstable": unstable_cases(preds), "models": stats["models"]}


# ── 리포트 ──
def _fmt(key, v):
    if v is None:
        return "-"
    if any(w in key for w in ("율", "정확도", "F1", "정밀도", "재현율")):
        return f"{v * 100:.1f}%"
    if key.startswith("소요 시간"):
        return f"{int(v) // 60}분 {int(v) % 60}초"
    return f"{v:,.0f}" if isinstance(v, (int, float)) else str(v)


def _cell(key, a):
    if a["mean"] is None:
        return "-"
    if a["min"] == a["max"]:
        return _fmt(key, a["mean"])
    return f"{_fmt(key, a['mean'])} ({_fmt(key, a['min'])}~{_fmt(key, a['max'])})"


def verdict(agg):
    topic, hn = agg["분야 집합 일치율"], agg["hard negative 오탐"]
    t_ok = topic["mean"] is not None and topic["mean"] >= ev.TOPIC_TARGET
    h_ok = all(v == 0 for v in hn["values"])
    return t_ok, h_ok


def render_repeat(res) -> str:
    n, lines = res["n"], []
    lines += [f"# 반복 실행 평가 ({res['version']}, {res['n']}회, {res['stamp']})", "",
              f"- 모델: {', '.join(res['models'])}", f"- 회차: {', '.join(r['label'] for r in res['runs'])}",
              f"- 판단 기준: 분야 집합 일치율 {n}회 평균 90% 이상, hard negative 오탐 {n}회 모두 0건", ""]
    for name in res["labels"]:
        agg = res["aggregate"][name]
        t_ok, h_ok = verdict(agg)
        lines += [f"## 정답: {name}", "",
                  f"- 분야 일치율 평균 {_fmt('율', agg['분야 집합 일치율']['mean'])}: {'달성' if t_ok else '미달'}"
                  f" / hard negative 회차별 {agg['hard negative 오탐']['values']}: {'달성' if h_ok else '미달'}", "",
                  "| 지표 | 평균 (최소~최대) | " + " | ".join(f"r{i + 1}" for i in range(n)) + " |",
                  "|---|---|" + "---|" * n]
        for m, a in agg.items():
            lines.append(f"| {m} | {_cell(m, a)} | " + " | ".join(_fmt(m, v) for v in a["values"]) + " |")
        lines.append("")
    rows = res["unstable"]
    by_field = {}
    for t, f, v in rows:
        by_field.setdefault(f, []).append((t, v))
    lines += [f"## 회차마다 답이 달라진 사례 ({len(rows)}건)", "",
              "| 필드 | 건수 |", "|---|---|"] + [f"| {f} | {len(v)} |" for f, v in sorted(by_field.items())]
    for f, items in sorted(by_field.items()):
        lines += ["", f"### {f} ({len(items)}건)", ""]
        lines += [f"- {t}: " + " / ".join(f"r{i + 1} {v}" for i, v in enumerate(vals)) for t, vals in items]
    return "\n".join(lines) + "\n"


def write_repeat(res):
    ev.REPORT_DIR.mkdir(exist_ok=True)
    stem = f"{res['version']}_{res['tag'] or 'rep'}_repeat{res['n']}_{res['stamp'][:8]}"
    path = ev.REPORT_DIR / f"{stem}.md"
    path.write_text(render_repeat(res), encoding="utf-8")
    (ev.REPORT_DIR / f"{stem}.json").write_text(json.dumps(res, ensure_ascii=False, indent=1, default=str),
                                                 encoding="utf-8")
    return path


# ── 비교표 ──
def scope_line(pred_path, labels_path):
    """예전 실행의 예측을 옛 대조 범위(현재 문서 전체)와 새 범위(club_union)로 다시 채점."""
    L, E = ev.load_labels(labels_path)
    pred = json.loads(Path(pred_path).read_text(encoding="utf-8"))["pred"]
    data = ev.from_pred_json(pred, L)
    empty = {"runs": {}, "tokens": (None, None, None, None)}
    return _metrics(ev.score(data, L, E, prefix=""), empty), _metrics(ev.score(data, L, E), empty)


METRICS_TABLE = ["분야 집합 일치율", "활동 유형 정확도", "역할 F1", "창업 신호 정밀도", "창업 신호 재현율",
                 "hard negative 오탐", "애로사항 분류 정확도 (회의록)", "애로사항 분류 정확도 (만족도)",
                 "애로사항 분류 정확도 (메모)", "인용 유효율", "invalid", "입력 토큰", "출력 토큰", "소요 시간(초)"]


def write_table(cols, scope=None, out=None):
    """cols = [(열 이름, 반복 결과 json 경로, 정답 세트 이름)]"""
    data = []
    for title, path, label in cols:
        res = json.loads(Path(path).read_text(encoding="utf-8"))
        data.append((title, res, res["aggregate"][label]))
    lines = [f"# 비교표 ({dt.date.today().isoformat()})", "",
             "칸: 평균 (최소~최대). 판단 기준: 분야 일치율 평균 90% 이상, hard negative 오탐 모든 회차 0건.", "",
             "| 지표 | " + " | ".join(t for t, _, _ in data) + " |", "|---|" + "---|" * len(data)]
    for m in METRICS_TABLE:
        lines.append(f"| {m} | " + " | ".join(_cell(m, agg[m]) if m in agg else "-" for _, _, agg in data) + " |")
    lines.append("| **판단 (분야 / hard negative)** | " + " | ".join(
        "{} / {}".format(*["달성" if x else "미달" for x in verdict(agg)]) for _, _, agg in data) + " |")
    lines.append("| 회차마다 답이 달라진 사례 | " + " | ".join(str(len(res["unstable"])) for _, res, _ in data) + " |")
    if scope:
        old, new = scope
        lines += ["", "## 대조 범위 변경만의 영향 (첫 v1 실행 1회, 옛 정답)", "",
                  "같은 예측을 옛 범위(현재 문서 전체, edge_cases 포함)와 새 범위(club_union 만)로 다시 채점.", "",
                  "| 지표 | 옛 범위 | 새 범위 |", "|---|---|---|"]
        for m in METRICS_TABLE[:9]:
            lines.append(f"| {m} | {_fmt(m, old.get(m))} | {_fmt(m, new.get(m))} |")
    text = "\n".join(lines) + "\n"
    path = Path(out) if out else ev.REPORT_DIR / f"compare_repeat_{dt.date.today().isoformat()}.md"
    path.write_text(text, encoding="utf-8")
    return path, text
