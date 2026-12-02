"""DB 연결 풀 설정. 로컬 Docker 는 지금처럼, Supabase(배포)는 서버리스에 맞게.

- 로컬: 연결 시작 옵션으로 읽기 전용 (-c default_transaction_read_only=on), 풀 크기 4.
- Supabase (호스트가 supabase.com / supabase.co): Transaction pooler(6543) 를 쓴다.
    prepare_threshold=None (pooler 가 연결을 돌려 쓰므로 서버 쪽 준비된 문장을 쓰지 않는다), sslmode=require (URL 에 없으면),
    풀 크기 작게 (기본 2), 시작 옵션은 보내지 않는다 (pooler 가 지원하지 않을 수 있음: 읽기 전용은 ssu_mate_api 역할 자체에 설정되어 있음).
접속 문자열(비밀번호 포함)은 로그와 repr 에 나오지 않는다.
"""
from dataclasses import dataclass, field
from urllib.parse import parse_qs, urlsplit

import psycopg_pool

HOSTED_SUFFIXES = (".supabase.com", ".supabase.co")
LOCAL_POOL_MAX = 4
HOSTED_POOL_MAX = 2


@dataclass(frozen=True)
class PoolSettings:
    conninfo: str = field(repr=False)            # 비밀번호가 들어 있다: repr 에서 뺀다
    kwargs: dict
    min_size: int
    max_size: int
    hosted: bool


def is_hosted(url: str) -> bool:
    host = (urlsplit(url).hostname or "").lower()
    return host.endswith(HOSTED_SUFFIXES)


def pool_settings(url: str, max_size: int | None = None) -> PoolSettings:
    url = url.replace("postgresql+psycopg://", "postgresql://", 1)
    hosted = is_hosted(url)
    kwargs: dict = {"autocommit": True}
    if hosted:
        kwargs["prepare_threshold"] = None
        if "sslmode" not in parse_qs(urlsplit(url).query):
            kwargs["sslmode"] = "require"
    else:
        kwargs["options"] = "-c default_transaction_read_only=on"      # conn.read_only 는 autocommit 에서 무시된다
    size = max_size or (HOSTED_POOL_MAX if hosted else LOCAL_POOL_MAX)
    return PoolSettings(url, kwargs, 1, max(1, size), hosted)


def make_pool(url: str, max_size: int | None = None):
    s = pool_settings(url, max_size)
    return psycopg_pool.ConnectionPool(s.conninfo, min_size=s.min_size, max_size=s.max_size, open=False, kwargs=s.kwargs,
                                       check=psycopg_pool.ConnectionPool.check_connection,   # 서버리스에서 pooler 가 끊은 연결을 쓰지 않게
                                       max_lifetime=300, max_idle=60)

