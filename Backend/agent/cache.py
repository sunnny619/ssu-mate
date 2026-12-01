"""같은 질문, 같은 도구 결과는 캐시 (파일, Backend/agent/.cache/<해시>.json). 키에는 모델, 프롬프트 버전, 데이터 지문이 들어간다."""
import hashlib
import json
from pathlib import Path

DEFAULT_DIR = Path(__file__).resolve().parent / ".cache"


def key_of(*parts) -> str:
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")).hexdigest()


class Cache:
    def __init__(self, directory=None, enabled=True):
        self.dir = Path(directory) if directory else DEFAULT_DIR
        self.enabled = enabled

    def get(self, key: str):
        p = self.dir / f"{key}.json"
        if not self.enabled or not p.exists():
            return None
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def put(self, key: str, value) -> None:
        if not self.enabled:
            return
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / f"{key}.json").write_text(json.dumps(value, ensure_ascii=False, indent=1), encoding="utf-8")
