"""만족도 파서: 점수·서술형·그룹이 아닌 열(사업명·연도 등)을 레코드의 extra 로 남기는지.

재현: 예전 파서는 이런 열을 columns.ignored 에만 적고 값은 버려서,
응답을 사업에 연결할 근거(사업명·연도·기수)가 DB에 남지 않았다.
"""
from parsers import parse

CSV = (
    "response_id,program_key,program_name,program_year,cohort,성명,연락처,score,scale,free_text\n"
    "A01,IDEA2025,SSU 창업아이디어 경진대회,2025,1,김가상,010-1234-5678,5,5,발표 코칭이 큰 도움이 되었습니다 정말로.\n"
    "A02,IDEA2025,SSU 창업아이디어 경진대회,2025,1,이가상,010-2222-3333,3,5,팀원을 구하지 못해 아쉬웠습니다 다음엔.\n"
    "A03,IDEA2025,SSU 창업아이디어 경진대회,2025,1,박가상,,4,5,멘토링 시간이 짧아서 아쉬웠습니다 조금.\n"
)


def _parse(tmp_path):
    p = tmp_path / "survey.csv"
    p.write_text(CSV, encoding="utf-8-sig")
    return parse(str(p), doc_type="survey_result")


def test_extra_keeps_ignored_columns(tmp_path):
    r = _parse(tmp_path)
    assert set(r) >= {"doc_type", "records", "failures"} and r["failures"] == []
    rec = r["records"][0]
    assert rec["group"] == "IDEA2025"
    assert rec["extra"]["program_name"] == "SSU 창업아이디어 경진대회"
    assert rec["extra"]["program_year"] == "2025"
    assert rec["extra"]["cohort"] == "1"


def test_program_name_column_is_not_free_text(tmp_path):
    """사업명이 15자 이상이면 길이 기준으로 서술형으로 잡히던 문제 (애로사항 추출 대상이 돼 버림)."""
    r = _parse(tmp_path)
    assert "program_name" not in r["columns"]["texts"]
    assert all("program_name" not in rec["free_texts"] for rec in r["records"])
    assert r["columns"]["texts"] == ["free_text"]


def test_extra_excludes_pii_and_mapped_columns(tmp_path):
    for rec in _parse(tmp_path)["records"]:
        extra = rec["extra"]
        assert "성명" not in extra and "연락처" not in extra          # 개인정보 열은 읽지 않는다
        assert not {"response_id", "program_key", "score", "free_text"} & set(extra)   # 이미 다른 칸에 있음
        assert not any("가상" in v or "010" in v for v in extra.values())


def test_extra_skips_empty_values(tmp_path):
    p = tmp_path / "s.csv"
    p.write_text("program_name,score,free_text\n,5,아주 좋은 경험이었습니다 감사합니다\n", encoding="utf-8")
    rec = parse(str(p), doc_type="survey_result")["records"][0]
    assert rec["extra"] == {}
