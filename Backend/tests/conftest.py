"""테스트 공통 설정."""
import os

import pytest

SKIP_DB_ENV = "SSU_MATE_SKIP_DB_TESTS"


def db_unavailable(reason: str):
    """DB를 쓸 수 없을 때: 기본은 실패. SSU_MATE_SKIP_DB_TESTS=1 일 때만 건너뛴다.

    skip 이면 CI 에서 DB 테스트가 조용히 빠져 통과한 것처럼 보이므로,
    DB 없이 파서 테스트만 돌리려면 명시적으로 환경변수를 준다.
    """
    if os.environ.get(SKIP_DB_ENV) == "1":
        pytest.skip(f"{reason} ({SKIP_DB_ENV}=1)")
    pytest.fail(f"{reason} -- docker compose up -d 로 DB를 띄우거나, DB 테스트를 빼려면 {SKIP_DB_ENV}=1",
                pytrace=False)


def pytest_collection_modifyitems(config, items):
    """@pytest.mark.llm 은 RUN_LLM_TESTS=1 일 때만 (실제 API 호출, 비용, 네트워크)."""
    if os.environ.get("RUN_LLM_TESTS") == "1":
        return
    skip = pytest.mark.skip(reason="실제 LLM API 테스트: RUN_LLM_TESTS=1 일 때만")
    for item in items:
        if "llm" in item.keywords:
            item.add_marker(skip)
