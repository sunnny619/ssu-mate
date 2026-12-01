"""LLM 으로 보내기 전 안전 검사. 여기서 거부되면 그 대상은 LLM 에 보내지 않는다.

1. 마스킹 확인: documents.pii_masked (메모는 staff_notes.pii_masked) 가 true 인 것만 보낸다.
2. 실제 데이터 차단: DATA_DIR 이 저장소의 data/fake 가 아니면 LLM_ALLOW_REAL_DATA=true 일 때만 실행한다.
   문서의 file_path 가 절대경로(= DATA_DIR 밖에서 들어온 파일)인 대상도 같은 허용 없이는 보내지 않는다.
   이유: ingest/masking.py 는 이름 목록이 없는 자유 텍스트 속 이름(활동 본문, 만족도 서술형, 메모)을 가리지 못한다.
   또 무료 등급 Gemini API 는 입력을 제품 개선에 쓴다 (https://ai.google.dev/gemini-api/docs/pricing,
   "Content used to improve our products"). CLAUDE.md 원칙 6: 실제 문서를 무료 키로 보내지 않는다.
3. 검수 보호: review_status 가 'auto' 가 아닌 행이 걸린 대상은 통째로 건너뛴다 (targets.*.protected).
"""
import os
from pathlib import Path, PurePosixPath, PureWindowsPath

from ingest import config

FAKE_DIR = (config.REPO_DIR / "data" / "fake").resolve()


class RealDataBlocked(SystemExit):
    pass


def allow_real_data() -> bool:
    config.load_env()
    return os.environ.get("LLM_ALLOW_REAL_DATA", "").strip().lower() == "true"


def check_data_dir() -> list:
    """실행 시작 전에 부른다. 막히면 RealDataBlocked, 허용이면 경고 목록을 돌려준다."""
    d = config.data_dir()
    if d is not None and Path(d).resolve() == FAKE_DIR:
        return []
    if not allow_real_data():
        raise RealDataBlocked(
            f"DATA_DIR({d}) 이 data/fake 가 아니어서 LLM 호출을 막았습니다. 마스킹은 이름 목록이 없는 자유 텍스트 속 "
            "이름을 가리지 못합니다. 학교 보안 협의 후 유료 키로만 LLM_ALLOW_REAL_DATA=true 를 주세요.")
    return ["LLM_ALLOW_REAL_DATA=true: 실제 데이터를 보냅니다. 무료 등급 키는 입력이 제품 개선에 쓰입니다."]


def is_outside_data(file_path) -> bool:
    """ingest 는 DATA_DIR 안의 파일을 상대경로로 저장한다. 절대경로 = DATA_DIR 밖에서 들어온 파일."""
    if not file_path:
        return False
    return PurePosixPath(file_path).is_absolute() or PureWindowsPath(file_path).is_absolute()


def refuse_reason(pii_masked, file_path=None):
    """대상 1건을 보내면 안 되는 이유 (None 이면 보내도 됨)."""
    if not pii_masked:
        return "마스킹 전 텍스트 (pii_masked=false)"
    if is_outside_data(file_path) and not allow_real_data():
        return f"DATA_DIR 밖에서 들어온 문서 ({file_path}) - LLM_ALLOW_REAL_DATA=true 필요"
    return None
