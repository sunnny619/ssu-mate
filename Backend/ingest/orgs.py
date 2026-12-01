"""동아리 등록(개발용)과 이름, 별칭 → 동아리 찾기, 문서의 동아리 결정."""
import json
import re
from dataclasses import dataclass, field
from pathlib import Path


def norm(name: str) -> str:
    """'코드 잇다' == '코드잇다', 'Grow-Up' == 'grow up' 처럼 공백, 기호, 대소문자 차이를 무시한다."""
    return re.sub(r"[\s\-_\u00b7.]+", "", name or "").casefold()      # \u00b7 = 가운뎃점


# 동아리연합회 분과 (Frontend 의 Division 타입과 같은 7개). 이 밖의 값은 화면에서 "미분류" 로 나온다.
OFFICIAL_DIVISIONS = ("교양분과", "연대사업분과", "연행예술분과", "종교분과", "창작전시분과", "체육분과", "학술분과")


def seed_orgs(conn, labels_path) -> dict:
    """labels.json 의 organizations (name, division, aliases) 를 넣는다. 여러 번 실행해도 결과가 같다."""
    L = json.loads(Path(labels_path).read_text(encoding="utf-8"))
    out = {"orgs_new": 0, "aliases_new": 0, "warnings": []}
    with conn.transaction():
        for o in L["organizations"]:
            if o.get("division") not in OFFICIAL_DIVISIONS:
                out["warnings"].append(f"{o['name']}: 분과 {o.get('division')!r} 는 공식 분과 7개에 없음 (화면에서 미분류)")
            row = conn.execute(
                """INSERT INTO organizations (name, org_type, division) VALUES (%s, 'club', %s)
                   ON CONFLICT (name, org_type) DO NOTHING RETURNING id""",
                (o["name"], o.get("division"))).fetchone()
            if row:
                out["orgs_new"] += 1
                oid = row[0]
            else:
                oid = conn.execute("SELECT id FROM organizations WHERE name = %s AND org_type = 'club'",
                                   (o["name"],)).fetchone()[0]
            for al in o.get("aliases", []):
                owner = conn.execute("SELECT org_id FROM organization_aliases WHERE alias = %s", (al,)).fetchone()
                if owner is None:
                    conn.execute("INSERT INTO organization_aliases (org_id, alias) VALUES (%s, %s)", (oid, al))
                    out["aliases_new"] += 1
                elif owner[0] != oid:
                    out["warnings"].append(f"별칭 '{al}' 은 이미 다른 동아리(id={owner[0]})의 것이라 건너뜀")
    return out


@dataclass
class OrgIndex:
    by_key: dict = field(default_factory=dict)     # norm(이름, 별칭) → org_id
    names: dict = field(default_factory=dict)      # org_id → 공식 이름

    @classmethod
    def load(cls, conn):
        idx = cls()
        for oid, name in conn.execute("SELECT id, name FROM organizations"):
            idx.by_key[norm(name)] = oid
            idx.names[oid] = name
        for oid, alias in conn.execute("SELECT org_id, alias FROM organization_aliases"):
            idx.by_key.setdefault(norm(alias), oid)
        return idx

    def find(self, name):
        return self.by_key.get(norm(name)) if name else None


# 회의록 양식에 그대로 남은 자리표시 (파서도 거르지만 한 번 더)
PLACEHOLDERS = {norm(x) for x in ("동아리명", "동아리 명", "OO동아리", "\u25cb\u25cb동아리")}


def resolve_org(idx: OrgIndex, raw_names, upload_name):
    """문서의 동아리를 정한다.

    raw_names   : 문서에 적힌 동아리명들 (활동보고서는 페이지마다, 회의록은 1개). None, 자리표시는 무시
    upload_name : 업로드 맥락(manifest, --org)의 동아리명
    반환 (org_id, org_resolved_by, org_name_raw, warnings, error)
      - 문서 속 이름이 업로드 맥락과 같은 동아리 → 'document'
      - 문서에 이름이 없거나 자리표시 → 업로드 맥락 'upload_context'
      - 둘이 다른 동아리 → 업로드 맥락을 쓰고 경고
      - 업로드 맥락이 없으면 문서 속 이름으로 'document'
    """
    warnings = []
    raws = [r for r in dict.fromkeys(raw_names) if r and norm(r) not in PLACEHOLDERS]
    org_name_raw = raws[0] if raws else None
    doc_ids = {r: idx.find(r) for r in raws}
    upload_id = idx.find(upload_name) if upload_name else None

    if upload_name and upload_id is None:
        return None, None, org_name_raw, warnings, f"업로드 맥락의 동아리 '{upload_name}' 를 organizations 에서 찾지 못함"

    known = {oid for oid in doc_ids.values() if oid}
    unknown = [r for r, oid in doc_ids.items() if oid is None]
    if unknown:
        warnings.append(f"문서 속 동아리명 {unknown} 는 등록된 이름, 별칭에 없음")

    if upload_id:
        if known - {upload_id}:
            others = [idx.names[o] for o in known - {upload_id}]
            warnings.append(f"문서 속 동아리 {others} ≠ 업로드 맥락 '{idx.names[upload_id]}' → 업로드 맥락을 씀")
            return upload_id, "upload_context", org_name_raw, warnings, None
        if known == {upload_id}:
            return upload_id, "document", org_name_raw, warnings, None
        return upload_id, "upload_context", org_name_raw, warnings, None

    if len(known) == 1:
        return known.pop(), "document", org_name_raw, warnings, None
    if len(known) > 1:
        return None, None, org_name_raw, warnings, f"문서에 여러 동아리가 적혀 있고 업로드 맥락이 없음: {raws}"
    return None, None, org_name_raw, warnings, "동아리를 정할 수 없음 (문서에 이름 없음, --org 또는 manifest 필요)"
