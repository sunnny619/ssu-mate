"""tools.club_profiles, tools.export_clubs: 가상 데이터(labels.json 정답을 LLM 결과로 넣은 임시 DB)로 만든 JSON 검사."""
import json
import re
from datetime import date
from pathlib import Path

import pytest

from test_tools import conn, db_url, load  # noqa: F401  (fixture 재사용)
from tools import club_profiles as cp
from tools import export_clubs

FRONTEND_TYPES = Path(__file__).resolve().parents[2] / "Frontend" / "src" / "types" / "ssu-mate.ts"
SUR = list("김이박최정강조윤장임한오서신권황안송류홍")
GIV = ["민준", "서연", "도윤", "하은", "지호", "수아", "예준", "지우", "시우", "서윤", "주원", "하린",
       "지훈", "채원", "건우", "다은", "현우", "유나", "우진", "소율", "태윤", "윤서", "준서", "가은"]
FAKE_NAMES = [s + g for s in SUR for g in GIV] + ["이서준"]


def required_keys(type_name: str) -> list[str]:
    """Frontend 타입 정의에서 optional(?) 이 아닌 칸 이름."""
    text = FRONTEND_TYPES.read_text(encoding="utf-8")
    body = re.search(r"export type " + type_name + r" = \{\n(.*?)\n\};", text, re.S).group(1)
    return [k for k, q in re.findall(r"^  (\w+)(\??):", body, re.M) if not q]


@pytest.fixture(scope="module")
def data(conn):  # noqa: F811
    return export_clubs.build(conn)


def club(data, key):
    return next(c for c in data["clubs"] if key in c["name"])


def test_type_file_parsing_finds_the_required_fields():
    assert {"id", "name", "division", "intro", "head", "activity", "running", "talking", "tags", "docs"} <= set(
        required_keys("Club"))
    assert "members" not in required_keys("Club")                       # members 는 optional
    assert {"type", "date", "title"} == set(required_keys("ClubDocument"))


def test_every_club_has_all_required_fields_of_the_frontend_type(data):
    assert len(data["clubs"]) == 5
    for c in data["clubs"]:
        for k in required_keys("Club"):
            assert k in c, (c["name"], k)
        assert c["docs"] and all(set(required_keys("ClubDocument")) <= set(d) for d in c["docs"])
        assert len(c["activity"]) == 12 and len(c["activityMonths"]) == 12
        assert all(isinstance(v, int) and v >= 0 for v in c["activity"])
        assert c["division"] in cp.DIVISIONS | {"미분류"} and c["connection"] in ("높음", "보통", "낮음")
        assert set(c) <= {"id", "name", "division", "intro", "head", "activity", "activityMonths", "running", "talking",
                          "tags", "docs", "fields", "activityFlow", "connection", "connectionReasons",
                          "recommendedTypes", "aiSummary", "aiSummarySources"}     # 타입에 없는 칸을 내보내지 않는다


def test_growup_and_neuron_have_high_connection_and_others_do_not(data):
    assert club(data, "그로우업")["connection"] == "높음"
    assert club(data, "뉴런")["connection"] == "높음"
    assert all(club(data, k)["connection"] != "높음" for k in ("코드잇다", "픽셀하우스", "락픽"))
    reasons = club(data, "그로우업")["connectionReasons"]
    assert any("창업 신호 5종" in r for r in reasons) and any("검수 전" in r for r in reasons)


def test_connection_rule_thresholds():
    assert cp.classify_connection(3, 4) == "높음"
    assert cp.classify_connection(3, 3) == "보통" and cp.classify_connection(2, 9) == "보통"
    assert cp.classify_connection(0, 4) == "보통" and cp.classify_connection(0, 3) == "낮음"


def test_no_personal_data_in_the_json(data):
    text = json.dumps(data, ensure_ascii=False)
    assert not re.search(r"\d{2,3}-\d{3,4}-\d{3,4}", text)                # 전화번호
    assert not re.search(r"\b\d{8,9}\b", text)                            # 학번
    assert not re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", text)                # 메일 (공식 연락처가 없으면 하나도 없다)
    assert '"phone"' not in text and '"members"' not in text
    assert [n for n in FAKE_NAMES if n in text] == []                     # 가상 이름 (활동 본문 속 학생 이름 포함)
    assert all(c["head"] is None for c in data["clubs"])                  # 연락처 칸이 비어 있으면 null


def test_head_and_intro_come_only_from_the_organizations_columns(conn):  # noqa: F811
    conn.execute("UPDATE organizations SET intro = '공식 소개 한 줄.', contact_email = 'club@ssu.ac.kr' WHERE id = 1")
    try:
        c = next(p for p in cp.club_profiles(conn) if p["id"] == "c1")
        assert c["intro"] == "공식 소개 한 줄." and c["head"] == {"email": "club@ssu.ac.kr"}
        exported = next(x for x in export_clubs.build(conn)["clubs"] if x["id"] == "c1")
        assert exported["head"] == {"email": "club@ssu.ac.kr"}
    finally:
        conn.execute("UPDATE organizations SET intro = NULL, contact_email = NULL WHERE id = 1")
    c = next(p for p in cp.club_profiles(conn) if p["id"] == "c1")
    assert c["intro"] is None and c["head"] is None


def test_field_rules(conn, data):  # noqa: F811
    c = club(data, "뉴런")
    assert c["tags"] == c["fields"] and c["tags"][0] == "AI·데이터"            # 빈도순 한글 이름
    assert data["meta"]["dataEnd"] == "2026-11"
    assert c["activityMonths"][-1] == "11월" and c["activityMonths"][0] == "12월"   # 데이터의 마지막 달까지 12개월
    L, _ = load()
    assert c["activity"][-1] == sum(1 for a in L["activities"] if a["org"] == "neuron"
                                    and a["activity_month"] == "2026-11-01" and a["doc"].startswith("club_union/"))
    assert c["running"] == ["LLM 논문 리딩 세미나"] or "수강도우미" in " ".join(c["running"])
    assert 1 <= len(c["talking"]) <= cp.TALKING_MAX
    assert c["recommendedTypes"] and all(t.startswith(cp.PROPOSAL) for t in c["recommendedTypes"])
    assert [d["date"] for d in c["docs"]] == sorted((d["date"] for d in c["docs"]), reverse=True)
    assert {d["type"] for d in c["docs"]} == {"활동보고서", "회의록"}
    assert any(d.get("aiTags") for d in c["docs"]) and any(d.get("aiFinding") for d in c["docs"])
    assert all(len(f["text"]) > 0 for f in c["activityFlow"])
    assert set(map(lambda d: d["file"].split("/")[0], c["docs"])) == {"club_union"}   # 근거 문서 경로


def test_months_helper():
    assert cp.add_months(date(2026, 11, 1), -11) == date(2025, 12, 1)
    assert cp.add_months(date(2026, 1, 1), -1) == date(2025, 12, 1)


def test_ai_summary_is_absent_without_a_stored_summary(data):
    assert all("aiSummary" not in c for c in data["clubs"])
    assert data["meta"]["fake"] is True or data["meta"]["fake"] is False   # 값은 DATA_DIR 에 따라 다름 (키는 항상 있음)
    assert set(data["meta"]) == {"fake", "generatedAt", "dataEnd", "interpretation"}


def test_fake_clubs_use_only_official_divisions(data):
    from ingest.orgs import OFFICIAL_DIVISIONS
    assert set(OFFICIAL_DIVISIONS) == cp.DIVISIONS
    assert {c["division"] for c in data["clubs"]} <= set(OFFICIAL_DIVISIONS)       # 미분류가 없다
    assert club(data, "픽셀하우스")["division"] == "창작전시분과"


def test_seed_orgs_warns_about_an_unofficial_division(conn, tmp_path):  # noqa: F811
    from ingest.orgs import seed_orgs
    f = tmp_path / "labels.json"
    f.write_text(json.dumps({"organizations": [{"name": "시험동아리", "division": "문화예술분과", "aliases": []}]},
                            ensure_ascii=False), encoding="utf-8")
    conn.execute("SELECT setval(pg_get_serial_sequence('organizations', 'id'), 1000)")      # 시드가 id 를 직접 넣어 둠
    try:
        out = seed_orgs(conn, f)
        assert any("문화예술분과" in w and "공식 분과" in w for w in out["warnings"])
    finally:
        conn.execute("DELETE FROM organizations WHERE name = '시험동아리'")
