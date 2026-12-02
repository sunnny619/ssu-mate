"""agent.Turn -> API 응답. 원본 파일 경로는 내보내지 않고 파일명만 낸다."""
import re

from agent.loop import EXTERNAL_NOTICE

_SPLIT = re.compile(r"[\\/]")
_NUM = re.compile(r"\d[\d,.]*")
HISTORY_TURNS = 4
HISTORY_CHARS = 300


def basename(path):
    return _SPLIT.split(path)[-1] if path else None


def public_source(src: dict) -> dict:
    """turn.sources 의 항목 -> {id, label, org, file, page_or_date}."""
    refs = src.get("refs") or []
    ref = refs[0] if refs else {}
    where = ref.get("where") or ""
    org = src.get("org") or ""
    label = where if (not org or org in where) else f"{org} {where}".strip()
    page = ref.get("page")
    return {"id": src["id"], "label": label or org or src["id"], "org": org, "file": basename(ref.get("doc")),
            "page_or_date": f"p.{page}" if page else (src.get("when") or where or "")}


def detail_source(src: dict) -> dict:
    """GET /api/sources 용: 대표 정보 + 원문 문장 + 근거 목록."""
    out = public_source(src)
    out["text"] = src.get("text", "")
    out["refs"] = [{"file": basename(r.get("doc")), "page_or_date": f"p.{r['page']}" if r.get("page") else (r.get("where") or ""),
                    "where": r.get("where") or ""} for r in (src.get("refs") or [])]
    return out


def format_turn(turn) -> dict:
    by_id = {s["id"]: s for s in turn.sources}
    sentences, notice = [], None
    for s in turn.answer.sentences:
        if notice is None and s.text == EXTERNAL_NOTICE:               # 외부 검색 미지원 안내는 문장이 아니라 notice 로
            notice = s.text
            continue
        d = s.to_dict()
        sentences.append({"text": d["text"], "tag": d["tag"], "total_sources": d["total_sources"],
                          "sources": [public_source(by_id[i]) for i in d["shown_source_ids"] if i in by_id]})
    tk = turn.to_dict()["tokens"]
    out = {"sentences": sentences, "abstained": turn.answer.abstained}
    if notice:
        out["notice"] = notice
    out["tool_calls"] = [{"name": c["name"], "ok": not c.get("error"), "ms": int(round(c.get("seconds", 0) * 1000))}
                         for c in turn.tool_log]
    out["usage"] = {"llm_calls": tk["calls"], "input_tokens": tk["input"], "output_tokens": tk["output"], "cache_hit": False}
    return out


def clean_history(history) -> list:
    """최근 4턴만. 계획 단계의 다시 쓰기에만 쓰인다. 이전 답변의 숫자는 지운다 (다시 쓴 질문을 거쳐 숫자 검사를 통과하지 못하게)."""
    out = []
    for h in list(history)[-HISTORY_TURNS:]:
        text = h.text.strip()
        if h.role != "user":
            text = _NUM.sub("", text)
        out.append({"role": "user" if h.role == "user" else "assistant", "text": text[:HISTORY_CHARS]})
    return out
