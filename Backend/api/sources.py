"""GET /api/sources/{source_id}: 출처 id 하나의 상세 (원문 문장, 문서 파일명, 페이지/회의일). 원본 파일은 내보내지 않는다.

act:, meet:, note: 는 DB 에서 바로 찾는다 (마스킹된 문서만). trend:, pain:, sig: 는 도구가 계산한 항목이고,
id 끝의 @인자 (trend: 데이터 마지막 달, pain: 기간 또는 all, sig: all) 로 같은 계산을 다시 해서 항목을 찾는다.
그래서 서버를 다시 띄워도, 어느 서버에서 불러도 같은 결과가 나온다 (기억하는 상태 없음).
"""
import re

from agent import tools as agent_tools
from agent.sanitize import sanitize

from .format import basename, detail_source

MAX_TEXT = 1500
_SECTION_COLS = {name: col for name, col in agent_tools.MEETING_SECTIONS}
_YM = r"\d{4}-(?:0[1-9]|1[0-2])"
_PERIOD = re.compile(rf"({_YM})?_({_YM})?")


def _cut(text):
    text = (text or "").strip()
    return text if len(text) <= MAX_TEXT else text[:MAX_TEXT] + "..."


def _out(sid, org, file, page_or_date, text):
    return {"id": sid, "label": f"{org} {page_or_date}".strip() or sid, "org": sanitize(org or ""), "file": basename(file),
            "page_or_date": page_or_date, "text": _cut(text), "refs": []}


def find(conn, sid: str):
    """-> 상세 dict 또는 None."""
    m = re.fullmatch(r"act:(\d{1,9})", sid)
    if m:
        row = conn.execute("""SELECT o.name, a.activity_month, a.title, a.body, d.file_path, a.source_page
                              FROM current_activities a JOIN documents d ON d.id = a.document_id AND d.pii_masked
                              JOIN organizations o ON o.id = a.org_id WHERE a.id = %s""", (int(m.group(1)),)).fetchone()
        if row:
            org, month, title, body, fp, page = row
            return _out(sid, org, fp, f"p.{page}" if page else f"{month:%Y-%m}", "\n".join(x for x in (title, body) if x))
        return None
    m = re.fullmatch(r"meet:(\d{1,9}):(.+)", sid)
    if m and m.group(2) in _SECTION_COLS:
        col = _SECTION_COLS[m.group(2)]                                   # 허용 목록에서 온 컬럼 이름만 쓴다
        row = conn.execute(f"""SELECT o.name, m.meeting_date, d.file_path, m.{col}
                               FROM current_meetings m JOIN documents d ON d.id = m.document_id AND d.pii_masked
                               JOIN organizations o ON o.id = m.org_id WHERE m.id = %s""", (int(m.group(1)),)).fetchone()
        if row:
            return _out(sid, row[0], row[2], f"{row[1]}", row[3])
        return None
    m = re.fullmatch(r"note:(\d{1,9})", sid)
    if m:
        row = conn.execute("""SELECT coalesce(o.name, ''), n.noted_on, n.source_type, n.content
                              FROM staff_notes n LEFT JOIN organizations o ON o.id = n.org_id
                              WHERE n.id = %s AND n.pii_masked""", (int(m.group(1)),)).fetchone()
        if row:
            out = _out(sid, row[0], None, f"{row[1]}", row[3])
            out["label"] = f"담당자 메모 {row[1]} ({row[2]})"
            return out
        return None
    return _derived(conn, sid)


def _derived(conn, sid):
    base, at, arg = sid.rpartition("@")
    kind = base.split(":", 1)[0]
    if not at:
        return None
    if kind == "trend" and re.fullmatch(_YM, arg):
        items = agent_tools.REGISTRY["trend_overview"].fn(conn, _end=arg)
    elif kind == "pain":
        m = _PERIOD.fullmatch(arg)
        if arg != "all" and not (m and (m.group(1) or m.group(2))):
            return None
        args = {} if arg == "all" else {k: v for k, v in (("start", m.group(1)), ("end", m.group(2))) if v}
        r = agent_tools.run_tool(conn, "pain_point_stats", args)
        items = [] if r.error else r.items
    elif kind == "sig" and arg == "all":
        items = agent_tools.REGISTRY["startup_watchlist"].fn(conn)
    else:
        return None
    for i in items:
        if i.id == sid and i.citable:                      # 만든 id 와 글자까지 같을 때만 (다른 표기는 찾지 못함)
            return detail_source({"id": i.id, "org": i.org, "when": i.when, "text": i.text, "refs": i.refs})
    return None
