"""가상 데이터 전체(data/fake)를 파싱해 eval/labels.json 정답과 문서별로 대조한다.

대조 로직은 data/fake/generator/dataset_check.py (check_pipeline.py 와 같이 씀).
문서마다 테스트 1개라서 실패하면 어느 문서가 틀렸는지 테스트 이름으로 바로 보인다.
알려진 파서 문제(KNOWN_ISSUES)는 xfail(strict): 고쳐지면 XPASS 로 실패하니 목록에서 지운다.

느리다 (PDF 66개 파싱): pytest -m "not slow" 로 뺄 수 있다.
"""
import logging
import sys
from pathlib import Path

import pytest

from parsers import parse

FAKE = Path(__file__).resolve().parents[2] / "data" / "fake"
sys.path.insert(0, str(FAKE / "generator"))

pytestmark = pytest.mark.slow

if not (FAKE / "eval" / "labels.json").exists():
    pytest.skip(f"가상 데이터가 없음: {FAKE}", allow_module_level=True)

from dataset_check import DatasetChecker, KNOWN_ISSUES  # noqa: E402

logging.getLogger("pdfminer").setLevel(logging.ERROR)
CHECKER = DatasetChecker(FAKE, parse)            # 파싱 결과를 캐시해 원본과 비교하는 경계 사례도 한 번만 읽음


def _params():
    for d in CHECKER.documents():
        marks = [pytest.mark.xfail(reason=KNOWN_ISSUES[d["file"]], strict=True)] if d["file"] in KNOWN_ISSUES else []
        yield pytest.param(d, id=d["file"], marks=marks)


@pytest.mark.parametrize("doc", list(_params()))
def test_document_matches_labels(doc):
    problems = CHECKER.check(doc)
    assert problems == [], "\n".join(problems)


def test_every_file_has_label():
    """정답 없이 들어온 파일이 없는지 (staff_notes.csv 는 문서가 아니라 메모 목록이라 제외)."""
    labelled = {d["file"] for d in CHECKER.documents()}
    files = {p.relative_to(FAKE).as_posix() for folder in ("club_union", "edge_cases", "startup_center")
             for p in (FAKE / folder).rglob("*") if p.is_file()}
    assert files - labelled == {"startup_center/staff_notes.csv"}
