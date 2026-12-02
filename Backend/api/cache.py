"""챗봇 캐시 위치. 배포(Vercel)는 파일시스템이 읽기 전용이고 /tmp 만 쓸 수 있다 (인스턴스마다 따로, 인스턴스가 멈추면 사라짐).

- CHAT_CACHE=off 이면 끈다.
- CHAT_CACHE_DIR 가 있으면 그 폴더. 없고 VERCEL 환경이면 <임시폴더>/ssu-mate-cache. 그 밖(로컬)은 agent/.cache (기본값).
- 쓰기가 실패해도 (읽기 전용 등) 요청은 죽지 않고, 캐시만 끈다.
"""
import logging
import os
import tempfile
from pathlib import Path

from agent.cache import Cache

log = logging.getLogger("api")


class SafeCache(Cache):
    def put(self, key, value):
        try:
            super().put(key, value)
        except OSError as e:                                   # 읽기 전용 파일시스템, 용량 초과 등
            if self.enabled:
                log.warning("캐시를 쓸 수 없어 이 인스턴스에서는 끕니다: %s", e.__class__.__name__)
            self.enabled = False


def cache_dir(env=None) -> str | None:
    env = os.environ if env is None else env
    explicit = (env.get("CHAT_CACHE_DIR") or "").split("#")[0].strip()
    if explicit:
        return explicit
    if env.get("VERCEL"):
        return str(Path(tempfile.gettempdir()) / "ssu-mate-cache")
    return None


def build_cache(env=None) -> Cache:
    env = os.environ if env is None else env
    if (env.get("CHAT_CACHE") or "").split("#")[0].strip().lower() in ("off", "0", "false", "no"):
        return SafeCache(enabled=False)
    return SafeCache(cache_dir(env))
