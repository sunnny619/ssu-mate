"""대상별 처리: 불러오기 → LLM 입력 → 스키마 → 검증 → 쓰기.

대상(target) 1건 = 활동 1건 / 회의 1건 / 만족도 응답 1건 / 메모 1건 = 트랜잭션 1개 = llm_runs 1행.
호출(unit)은 여러 대상을 묶을 수 있다: 활동은 같은 문서의 페이지들, 만족도는 같은 사업의 응답 15건씩.

다시 처리할 때는 그 대상의 auto 결과만 지우고 새로 넣는다. review_status 가 auto 가 아닌 행이 걸린 대상은
protected() 가 이유를 돌려주고, runner 가 통째로 건너뛴다 (읽기, 지우기, 덮어쓰기 모두 안 함).
"""
from dataclasses import dataclass, field

from . import vocab
from .validate import check_enum, check_list, check_quote, dedupe, quote_in

SURVEY_BATCH = 15


@dataclass
class Item:
    target_id: int
    payload: dict                 # 이 대상의 LLM 입력 조각 (input_hash 계산에 씀)
    ctx: dict                     # 쓰기에 필요한 값 (org_id, 월 등)
    pii_masked: bool
    file_path: str | None = None
    key: object = None            # 묶음 호출 안에서 결과를 찾는 키 (page_no, response_id)
    group: object = None          # 같은 호출로 묶을 단위 (문서, 사업)
    extra: dict = field(default_factory=dict)


def _month(d):
    return d.strftime("%Y-%m") if d else None


# ─────────────────────────── 활동 ───────────────────────────
class Activities:
    table, prompt, label = "activities", "activity", "활동"

    def __init__(self, taxonomy):
        self.topic_codes = [c for c, _, _ in taxonomy["topics"]]
        self.type_codes = [c for c, _, _ in taxonomy["activity_types"]]
        self.topic_ids = taxonomy["topic_ids"]

    def load(self, conn):
        rows = conn.execute("""
            SELECT a.id, a.document_id, a.org_id, o.name, a.activity_month, a.activity_date, a.location,
                   a.participant_raw, a.body, a.source_page, d.pii_masked, d.file_path
            FROM activities a JOIN documents d ON d.id = a.document_id JOIN organizations o ON o.id = a.org_id
            WHERE d.is_current ORDER BY a.document_id, a.item_index""").fetchall()
        return [Item(target_id=r[0], group=r[1], key=r[9], pii_masked=r[10], file_path=r[11],
                     payload={"club": r[3], "month": _month(r[4]),
                              "page": {"page_no": r[9], "date": str(r[5]), "location": r[6],
                                       "participants_raw": r[7], "body": r[8]}},
                     ctx={"org_id": r[2], "activity_month": r[4], "body": r[8]})
                for r in rows]

    def units(self, items):
        return _group(items, lambda it: it.group)

    def build_input(self, items):
        return {"club": items[0].payload["club"], "month": items[0].payload["month"],
                "pages": [it.payload["page"] for it in items]}

    def schema(self, items):
        sig = {"type": "object", "properties": {"type": {"type": "string", "enum": vocab.SIGNALS},
                                                "evidence_quote": {"type": "string"}},
               "required": ["type", "evidence_quote"]}
        page = {"type": "object", "properties": {
            "page_no": {"type": "integer", "enum": [it.key for it in items]},
            "title": {"type": "string"},
            "activity_type": {"type": "string", "enum": self.type_codes},
            "topics": {"type": "array", "items": {"type": "string", "enum": self.topic_codes}},
            "roles": {"type": "array", "items": {"type": "string", "enum": vocab.ROLES}},
            "evidence_quote": {"type": "string"},
            "startup_signals": {"type": "array", "items": sig}},
            "required": ["page_no", "title", "activity_type", "topics", "roles", "evidence_quote", "startup_signals"]}
        return {"type": "object", "properties": {"pages": {"type": "array", "items": page,
                                                           "minItems": len(items), "maxItems": len(items)}},
                "required": ["pages"]}

    def split(self, output, items):
        pages = output.get("pages") if isinstance(output, dict) else None
        if not isinstance(pages, list):
            return {}, ["출력에 pages 배열이 없음"]
        by_key, errors = {}, []
        keys = {it.key for it in items}
        for p in pages:
            k = p.get("page_no") if isinstance(p, dict) else None
            if k not in keys:
                errors.append(f"입력에 없는 page_no {k!r}")
            elif k in by_key:
                errors.append(f"page_no {k} 가 두 번 나옴")
            else:
                by_key[k] = p
        return {it.target_id: by_key.get(it.key) for it in items}, errors

    def validate(self, item, out):
        if out is None:
            return [f"page_no {item.key} 의 결과가 없음"]
        body, e = item.ctx["body"], []
        if not isinstance(out.get("title"), str) or not out["title"].strip():
            e.append("title 이 비어 있음")
        e += check_enum(out.get("activity_type"), self.type_codes, "activity_type")
        e += check_list(out.get("topics"), self.topic_codes, "topics")
        e += check_list(out.get("roles"), vocab.ROLES, "roles")
        e += check_quote(out.get("evidence_quote"), body, "evidence_quote")
        sigs = out.get("startup_signals")
        if not isinstance(sigs, list):
            e.append("startup_signals 는 배열이어야 함")
        else:
            for s in sigs:
                e += check_enum(s.get("type"), vocab.SIGNALS, "startup_signals.type")
                e += check_quote(s.get("evidence_quote"), body, "startup_signals.evidence_quote")
        return [f"page_no {item.key}: {x}" for x in e]

    def protected(self, conn, item):
        r = conn.execute("""SELECT a.review_status,
                                   (SELECT count(*) FROM startup_signals s WHERE s.activity_id = a.id
                                    AND s.review_status <> 'auto')
                            FROM activities a WHERE a.id = %s""", (item.target_id,)).fetchone()
        if r[0] != "auto":
            return f"검수된 활동 (review_status={r[0]})"
        if r[1]:
            return f"검수된 창업 신호 {r[1]}건"
        return None

    def clear(self, conn, item):
        aid = item.target_id
        conn.execute("DELETE FROM activity_topics WHERE activity_id = %s", (aid,))
        conn.execute("DELETE FROM startup_signals WHERE activity_id = %s AND review_status = 'auto'", (aid,))
        conn.execute("""UPDATE activities SET activity_type = NULL, title = NULL, roles = NULL, evidence_quote = NULL,
                               extraction_model = NULL, prompt_version = NULL, extracted_at = NULL, structured_at = NULL
                        WHERE id = %s AND review_status = 'auto'""", (aid,))

    def write(self, conn, item, out, model, version):
        aid = item.target_id
        conn.execute("""UPDATE activities SET activity_type = %s, title = %s, roles = %s, evidence_quote = %s,
                               extraction_model = %s, prompt_version = %s, extracted_at = now(), structured_at = now()
                        WHERE id = %s AND review_status = 'auto'""",
                     (out["activity_type"], out["title"].strip(), sorted(set(out["roles"])) or None,
                      out["evidence_quote"], model, version, aid))
        for code in sorted(set(out["topics"])):
            conn.execute("INSERT INTO activity_topics (activity_id, topic_id) VALUES (%s, %s)",
                         (aid, self.topic_ids[code]))
        for s in dedupe(out["startup_signals"], ("type", "evidence_quote")):
            conn.execute("""INSERT INTO startup_signals (org_id, activity_id, signal_type, signal_month, evidence_quote,
                                                         extraction_model, prompt_version)
                            VALUES (%s, %s, %s, %s, %s, %s, %s)""",
                         (item.ctx["org_id"], aid, s["type"], item.ctx["activity_month"], s["evidence_quote"],
                          model, version))
        return f"분야 {len(set(out['topics']))}, 신호 {len(out['startup_signals'])}"


# ─────────────────────────── 회의 ───────────────────────────
class Meetings:
    table, prompt, label = "meetings", "meeting", "회의"

    def __init__(self, taxonomy):
        pass

    def load(self, conn):
        cols = ", ".join(f"m.{c}" for c in vocab.MEETING_SECTIONS.values())
        rows = conn.execute(f"""
            SELECT m.id, m.document_id, m.org_id, o.name, m.meeting_date, m.meeting_month, d.pii_masked, d.file_path,
                   {cols}
            FROM meetings m JOIN documents d ON d.id = m.document_id JOIN organizations o ON o.id = m.org_id
            WHERE d.is_current ORDER BY m.id""").fetchall()
        items = []
        for r in rows:
            sections = {name: text for name, text in zip(vocab.MEETING_SECTIONS, r[8:]) if text and text.strip()}
            items.append(Item(target_id=r[0], group=r[0], pii_masked=r[6], file_path=r[7],
                              payload={"club": r[3], "date": str(r[4]), "sections": sections},
                              ctx={"document_id": r[1], "org_id": r[2], "month": r[5], "sections": sections}))
        return items

    def units(self, items):
        return [[it] for it in items]

    def build_input(self, items):
        return items[0].payload

    def schema(self, items):
        names = list(items[0].ctx["sections"]) or list(vocab.MEETING_SECTIONS)
        entry = lambda key, enum: {"type": "object", "properties": {
            key: {"type": "string", "enum": enum}, "quote": {"type": "string"},
            "section": {"type": "string", "enum": names}}, "required": [key, "quote", "section"]}
        return {"type": "object", "properties": {
            "pain_points": {"type": "array", "items": entry("category", vocab.PAIN_CATEGORIES)},
            "startup_signals": {"type": "array", "items": entry("type", vocab.SIGNALS)}},
            "required": ["pain_points", "startup_signals"]}

    def split(self, output, items):
        if not isinstance(output, dict):
            return {}, ["출력이 객체가 아님"]
        return {items[0].target_id: output}, []

    def validate(self, item, out):
        e, secs = [], item.ctx["sections"]
        for key, enum, attr in (("pain_points", vocab.PAIN_CATEGORIES, "category"),
                                ("startup_signals", vocab.SIGNALS, "type")):
            entries = out.get(key)
            if not isinstance(entries, list):
                e.append(f"{key} 는 배열이어야 함")
                continue
            for x in entries:
                e += check_enum(x.get(attr), enum, f"{key}.{attr}")
                sec = x.get("section")
                if sec not in secs:
                    e.append(f"{key}.section {sec!r} 는 이 회의록에 없는 섹션 (있는 섹션: {', '.join(secs)})")
                    continue
                if not quote_in(x.get("quote"), secs[sec]):
                    where = next((n for n, t in secs.items() if quote_in(x.get("quote"), t)), None)
                    hint = f" ({where} 섹션의 문장)" if where else ""
                    e += [f"{key}.quote {str(x.get('quote'))[:40]!r} 는 {sec} 섹션에 그대로 있는 문장이 아님{hint}"]
        return e

    def protected(self, conn, item):
        n = conn.execute("""SELECT (SELECT count(*) FROM pain_points WHERE meeting_id = %(m)s AND review_status <> 'auto')
                                 + (SELECT count(*) FROM startup_signals WHERE meeting_id = %(m)s AND review_status <> 'auto')""",
                         {"m": item.target_id}).fetchone()[0]
        return f"검수된 애로사항, 창업 신호 {n}건" if n else None

    def clear(self, conn, item):
        conn.execute("DELETE FROM pain_points WHERE meeting_id = %s AND review_status = 'auto'", (item.target_id,))
        conn.execute("DELETE FROM startup_signals WHERE meeting_id = %s AND review_status = 'auto'", (item.target_id,))

    def write(self, conn, item, out, model, version):
        c = item.ctx
        pains = dedupe(out["pain_points"], ("category", "quote"))
        sigs = dedupe(out["startup_signals"], ("type", "quote"))
        for p in pains:
            conn.execute("""INSERT INTO pain_points (document_id, meeting_id, org_id, category, mentioned_month, quote,
                                                     extraction_model, prompt_version)
                            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
                         (c["document_id"], item.target_id, c["org_id"], p["category"], c["month"], p["quote"],
                          model, version))
        for s in sigs:
            conn.execute("""INSERT INTO startup_signals (org_id, meeting_id, signal_type, signal_month, evidence_quote,
                                                         extraction_model, prompt_version)
                            VALUES (%s, %s, %s, %s, %s, %s, %s)""",
                         (c["org_id"], item.target_id, s["type"], c["month"], s["quote"], model, version))
        return f"애로사항 {len(pains)}, 신호 {len(sigs)}"


# ─────────────────────────── 만족도 ───────────────────────────
class Surveys:
    """mentioned_month 규칙: 연결된 사업의 종료 월. 사업이 연결되지 않았거나 종료일이 없으면 문서 수집 월.
    (ingest link-surveys 로 먼저 연결한다. 수집 월로 채운 건수는 eval 리포트에 따로 표시한다.)"""
    table, prompt, label = "survey_responses", "survey", "만족도 응답"

    def __init__(self, taxonomy):
        pass

    def load(self, conn):
        rows = conn.execute("""
            SELECT r.id, r.document_id, r.program_id, r.response_id, r.free_texts, p.name,
                   coalesce(date_trunc('month', p.ended_on), date_trunc('month', d.collected_at))::date,
                   (p.ended_on IS NULL), d.pii_masked, d.file_path
            FROM survey_responses r JOIN documents d ON d.id = r.document_id
            LEFT JOIN programs p ON p.id = r.program_id
            WHERE d.is_current AND r.free_texts <> '{}'::jsonb
            ORDER BY r.document_id, r.program_id NULLS LAST, r.row_no""").fetchall()
        return [Item(target_id=r[0], key=r[3], group=(r[1], r[2]), pii_masked=r[8], file_path=r[9],
                     payload={"program": r[5], "response": {"response_id": r[3], "texts": r[4]}},
                     ctx={"document_id": r[1], "program_id": r[2], "month": r[6], "texts": r[4],
                          "month_from_document": r[7]})
                for r in rows]

    def units(self, items):
        out = []
        for g in _group(items, lambda it: it.group):
            out += [g[i:i + SURVEY_BATCH] for i in range(0, len(g), SURVEY_BATCH)]
        return out

    def build_input(self, items):
        return {"program": items[0].payload["program"], "responses": [it.payload["response"] for it in items]}

    def schema(self, items):
        return {"type": "object", "properties": {"pain_points": {"type": "array", "items": {
            "type": "object", "properties": {
                "response_id": {"type": "string", "enum": [it.key for it in items]},
                "category": {"type": "string", "enum": vocab.PAIN_CATEGORIES},
                "quote": {"type": "string"}},
            "required": ["response_id", "category", "quote"]}}}, "required": ["pain_points"]}

    def split(self, output, items):
        pains = output.get("pain_points") if isinstance(output, dict) else None
        if not isinstance(pains, list):
            return {}, ["출력에 pain_points 배열이 없음"]
        keys = {it.key: it.target_id for it in items}
        per = {it.target_id: {"pain_points": []} for it in items}
        errors = []
        for p in pains:
            rid = p.get("response_id") if isinstance(p, dict) else None
            if rid not in keys:
                errors.append(f"입력에 없는 response_id {rid!r}")
            else:
                per[keys[rid]]["pain_points"].append(p)
        return per, errors

    def validate(self, item, out):
        e, text = [], "\n".join(str(v) for v in item.ctx["texts"].values())
        for p in out["pain_points"]:
            e += check_enum(p.get("category"), vocab.PAIN_CATEGORIES, "category")
            e += check_quote(p.get("quote"), text, "quote", where=f"응답 {item.key} 본문")
        return [f"response_id {item.key}: {x}" for x in e]

    def protected(self, conn, item):
        n = conn.execute("SELECT count(*) FROM pain_points WHERE survey_response_id = %s AND review_status <> 'auto'",
                         (item.target_id,)).fetchone()[0]
        return f"검수된 애로사항 {n}건" if n else None

    def clear(self, conn, item):
        conn.execute("DELETE FROM pain_points WHERE survey_response_id = %s AND review_status = 'auto'",
                     (item.target_id,))

    def write(self, conn, item, out, model, version):
        c = item.ctx
        pains = dedupe(out["pain_points"], ("category", "quote"))
        for p in pains:
            conn.execute("""INSERT INTO pain_points (document_id, survey_response_id, program_id, source_ref, category,
                                                     mentioned_month, quote, extraction_model, prompt_version)
                            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                         (c["document_id"], item.target_id, c["program_id"], item.key, p["category"], c["month"],
                          p["quote"], model, version))
        return f"애로사항 {len(pains)}"


# ─────────────────────────── 메모 ───────────────────────────
class Notes:
    table, prompt, label = "staff_notes", "note", "메모"

    def __init__(self, taxonomy):
        pass

    def load(self, conn):
        rows = conn.execute("""SELECT id, noted_on, source_type, content, org_id, pii_masked,
                                      date_trunc('month', noted_on)::date
                               FROM staff_notes ORDER BY id""").fetchall()
        return [Item(target_id=r[0], group=r[0], pii_masked=r[5],
                     payload={"noted_on": str(r[1]), "source_type": r[2], "content": r[3]},
                     ctx={"org_id": r[4], "month": r[6], "content": r[3]}) for r in rows]

    def units(self, items):
        return [[it] for it in items]

    def build_input(self, items):
        return items[0].payload

    def schema(self, items):
        return {"type": "object", "properties": {"pain_points": {"type": "array", "items": {
            "type": "object", "properties": {"category": {"type": "string", "enum": vocab.PAIN_CATEGORIES},
                                             "quote": {"type": "string"}},
            "required": ["category", "quote"]}}}, "required": ["pain_points"]}

    def split(self, output, items):
        if not isinstance(output, dict) or not isinstance(output.get("pain_points"), list):
            return {}, ["출력에 pain_points 배열이 없음"]
        return {items[0].target_id: output}, []

    def validate(self, item, out):
        e = []
        for p in out["pain_points"]:
            e += check_enum(p.get("category"), vocab.PAIN_CATEGORIES, "category")
            e += check_quote(p.get("quote"), item.ctx["content"], "quote", where="메모 본문")
        return e

    def protected(self, conn, item):
        n = conn.execute("SELECT count(*) FROM pain_points WHERE staff_note_id = %s AND review_status <> 'auto'",
                         (item.target_id,)).fetchone()[0]
        return f"검수된 애로사항 {n}건" if n else None

    def clear(self, conn, item):
        conn.execute("DELETE FROM pain_points WHERE staff_note_id = %s AND review_status = 'auto'", (item.target_id,))

    def write(self, conn, item, out, model, version):
        pains = dedupe(out["pain_points"], ("category", "quote"))
        for p in pains:
            conn.execute("""INSERT INTO pain_points (staff_note_id, org_id, category, mentioned_month, quote,
                                                     extraction_model, prompt_version)
                            VALUES (%s, %s, %s, %s, %s, %s, %s)""",
                         (item.target_id, item.ctx["org_id"], p["category"], item.ctx["month"], p["quote"],
                          model, version))
        return f"애로사항 {len(pains)}"


def _group(items, keyfn):
    groups = {}
    for it in items:
        groups.setdefault(keyfn(it), []).append(it)
    return list(groups.values())


TARGETS = {"activities": Activities, "meetings": Meetings, "surveys": Surveys, "notes": Notes}
