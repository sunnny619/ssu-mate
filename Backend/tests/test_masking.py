"""마스킹·동아리 결정 단위 테스트 (DB 없이)."""
from ingest.masking import mask_text, mask_dict
from ingest.orgs import OrgIndex, norm, resolve_org


def test_mask_names_from_list():
    names = ["김민준", "이서연"]
    t = "김민준: 공간 부족 문제 보고. 이서연 부원이 예산안 설명. 김민준님 의견 반영."
    out = mask_text(t, names)
    assert "김민준" not in out and "이서연" not in out
    assert out.count("[이름]") == 3


def test_mask_patterns():
    t = "연락처 010-1234-5678, 메일 test.user@example.com, 학번 20231234 / 예산 2025년 3,000,000원"
    out = mask_text(t)
    assert "[전화번호]" in out and "[이메일]" in out and "[학번]" in out
    assert "010-1234-5678" not in out and "20231234" not in out
    assert "3,000,000원" in out            # 금액·연도는 건드리지 않는다


def test_mask_limits_documented():
    """이름 목록에 없는 이름은 가려지지 않는다 (한계 — masking.py 주석 참고)."""
    assert "박지훈" in mask_text("박지훈 학생이 발표함", names=["김민준"])


def test_mask_none_and_dict():
    assert mask_text(None, ["김민준"]) is None
    assert mask_dict({"q": "김민준 010-1111-2222", "n": 3}, ["김민준"]) == {"q": "[이름] [전화번호]", "n": 3}


def _idx():
    idx = OrgIndex()
    for oid, name, aliases in [(1, "코드잇다", ["CODE-IT-DA", "코드 잇다"]), (2, "픽셀하우스", ["PIXEL HOUSE"])]:
        idx.names[oid] = name
        for n in [name] + aliases:
            idx.by_key[norm(n)] = oid
    return idx


def test_resolve_document_match():
    assert resolve_org(_idx(), ["code it da"], "코드잇다")[:3] == (1, "document", "code it da")


def test_resolve_placeholder_uses_upload():
    oid, by, raw, warnings, err = resolve_org(_idx(), [None, "동아리명"], "코드잇다")
    assert (oid, by, raw, err) == (1, "upload_context", None, None)


def test_resolve_conflict_uses_upload_with_warning():
    oid, by, raw, warnings, err = resolve_org(_idx(), ["PIXEL HOUSE"], "코드잇다")
    assert (oid, by, raw) == (1, "upload_context", "PIXEL HOUSE") and warnings


def test_resolve_errors():
    assert resolve_org(_idx(), ["코드잇다"], "없는동아리")[4]          # 업로드 맥락 동아리가 DB에 없음
    assert resolve_org(_idx(), [None], None)[4]                         # 아무 근거 없음
    assert resolve_org(_idx(), ["픽셀하우스"], None)[:2] == (2, "document")
