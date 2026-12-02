"""FastAPI 앱: agent/ 를 감싸기만 한다. 실행: cd Backend && uvicorn api.main:app --reload

  POST /api/chat             {question, history?: [{role, text}]} -> 문장별 태그와 출처, 도구 호출, 사용량
  GET  /api/sources/{id}     출처 상세 (동아리, 문서 파일명, 페이지/회의일, 원문 문장)
  GET  /api/health           DB 연결, CHAT_MODEL 설정 여부 (키 값은 응답에 넣지 않는다)
오류 응답은 {"error": 코드, "message": 설명}. 스택트레이스는 로그에만 남긴다.
"""
import hmac
import logging
import threading
from contextlib import asynccontextmanager
from typing import Literal

import psycopg
import psycopg_pool
from fastapi import Depends, FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from agent.llm import ChatClient, QuotaExceeded, env as llm_env
from agent.loop import Agent
from ingest import config
from structuring.llm import LLMCallError

from . import sources as source_lookup
from . import stats as stats_lookup
from .fixed import cacheable, fixed_key, is_fixed, replay
from .cache import build_cache
from .db import make_pool as make_db_pool
from .format import clean_history, format_turn
from .settings import TOKEN_HEADER, Settings

log = logging.getLogger("api")
QUOTA_MESSAGE = "오늘 LLM 사용 한도를 다 썼습니다. 17:00 이후 다시 시도해 주세요."
DB_WAIT_S = 5


class ApiError(Exception):
    def __init__(self, status: int, error: str, message: str):
        self.status, self.error, self.message = status, error, message


class LLMUnavailable(Exception):
    """CHAT_MODEL, API 키가 없어 LLM 클라이언트를 만들 수 없음."""


class HistoryTurn(BaseModel):
    role: Literal["user", "assistant", "model"]
    text: str = Field(max_length=4000)


class ChatRequest(BaseModel):
    question: str = Field(max_length=500)
    history: list[HistoryTurn] = Field(default_factory=list, max_length=100)


def make_pool(settings: Settings):
    """로컬 Docker 면 읽기 전용 시작 옵션, Supabase 면 Transaction pooler 설정 (api/db.py)."""
    return make_db_pool(config.database_url(), settings.pool_max)


class NoPool:
    """DATABASE_URL 이 없어 풀을 못 만들 때: 서버는 뜨고, DB 가 필요한 요청은 db_error(500) 가 된다 (health 는 db=false)."""

    def connection(self, timeout=None):
        raise psycopg.OperationalError("DATABASE_URL 이 설정되지 않았습니다")

    def close(self):
        pass


def _error(status, error, message):
    return JSONResponse(status_code=status, content={"error": error, "message": message})


def create_app(settings: Settings | None = None, pool=None, client_factory=None) -> FastAPI:
    """pool, client_factory 는 테스트가 가짜를 넣는 자리 (pool.connection(timeout=) 만 쓴다)."""
    settings = settings or Settings.from_env()
    state = {"pool": pool, "client": None, "lock": threading.Lock(), "owns_pool": pool is None}

    @asynccontextmanager
    async def lifespan(app):
        if not settings.api_token:
            log.warning("API_TOKEN 이 없어 토큰 검사 없이 모두 통과시킵니다 (배포 전에 .env 에 API_TOKEN 을 넣으세요)")
        if state["pool"] is None:
            try:
                state["pool"] = make_pool(settings)
                state["pool"].open(wait=False)                    # DB 가 아직 없어도 서버는 뜬다 (health 가 false 로 알림)
            except SystemExit as e:                               # DATABASE_URL 없음
                log.error("DB 풀을 만들 수 없음: %s", e)
                state["pool"] = NoPool()
        yield
        if state["owns_pool"] and state["pool"] is not None:
            state["pool"].close()

    app = FastAPI(title="SSU MATE API", lifespan=lifespan)
    app.state.settings = settings

    # 안쪽: 예상 못 한 예외를 JSON 500 으로 (CORS 헤더가 붙도록 CORSMiddleware 보다 안쪽에 둔다)
    @app.middleware("http")
    async def catch_all(request: Request, call_next):
        try:
            return await call_next(request)
        except Exception:                                         # noqa: BLE001
            log.exception("처리하지 못한 오류: %s %s", request.method, request.url.path)
            return _error(500, "internal", "서버 오류가 났습니다. 잠시 후 다시 시도해 주세요.")

    app.add_middleware(CORSMiddleware, allow_origins=settings.allowed_origins, allow_credentials=False,
                       allow_methods=["GET", "POST", "OPTIONS"], allow_headers=["Content-Type", TOKEN_HEADER])

    # ── 오류 ──
    @app.exception_handler(ApiError)
    async def _api_error(request, e):
        return _error(e.status, e.error, e.message)

    @app.exception_handler(RequestValidationError)
    async def _invalid(request, e):
        return _error(422, "invalid_request", "요청 형식이 올바르지 않습니다 (question 은 1~500자, history 는 {role, text} 목록).")

    @app.exception_handler(QuotaExceeded)
    async def _quota(request, e):
        log.warning("LLM 하루 한도 초과: %s", e)
        return _error(503, "daily_quota", QUOTA_MESSAGE)

    @app.exception_handler(LLMCallError)
    async def _llm(request, e):
        log.exception("LLM 호출 실패")
        return _error(502, "llm_error", "LLM 호출에 실패했습니다. 잠시 후 다시 시도해 주세요.")

    @app.exception_handler(LLMUnavailable)
    async def _llm_missing(request, e):
        log.error("LLM 을 쓸 수 없음: %s", e)
        return _error(502, "llm_error", "LLM 설정이 없어 답할 수 없습니다. 관리자에게 알려 주세요.")

    @app.exception_handler(psycopg.Error)                        # 연결 풀 시간 초과(PoolTimeout), 닫힘(PoolClosed) 도 여기에 든다
    async def _db(request, e):
        log.exception("DB 오류")
        return _error(500, "db_error", "데이터베이스 오류가 났습니다. 잠시 후 다시 시도해 주세요.")

    # ── 토큰 ──
    def check_token(x_token: str | None = Header(default=None, alias=TOKEN_HEADER)):
        want = settings.api_token
        if want and not (x_token and hmac.compare_digest(x_token.encode("utf-8"), want.encode("utf-8"))):
            raise ApiError(401, "unauthorized", f"{TOKEN_HEADER} 헤더가 없거나 올바르지 않습니다.")

    def client():
        with state["lock"]:
            if state["client"] is None:
                try:
                    state["client"] = (client_factory or ChatClient)()
                except SystemExit as e:                           # CHAT_MODEL, GEMINI_API_KEY 없음 (메시지는 로그에만)
                    raise LLMUnavailable(str(e)) from None
            return state["client"]

    # ── 엔드포인트 (동기 함수: FastAPI 가 스레드풀에서 돌린다) ──
    @app.post("/api/chat", dependencies=[Depends(check_token)])
    def chat(body: ChatRequest):
        question = body.question.strip()
        if not question:
            raise ApiError(422, "invalid_request", "질문이 비어 있습니다.")
        fixed, cache = is_fixed(question), build_cache()
        with state["pool"].connection(timeout=DB_WAIT_S) as conn:
            key = fixed_key(conn, question) if fixed else None
            if key and (stored := cache.get(key)):                       # 고정 질문: 완성된 답변이 있으면 LLM 호출 없이 (데이터가 바뀌면 키가 달라짐)
                return replay(stored)
            turn = Agent(conn, client(), cache=cache).ask(question, [] if fixed else clean_history(body.history))
        out = format_turn(turn)
        if key and cacheable(out):
            cache.put(key, out)
        return out

    @app.get("/api/sources/{source_id}", dependencies=[Depends(check_token)])
    def get_source(source_id: str):
        with state["pool"].connection(timeout=DB_WAIT_S) as conn:
            found = source_lookup.find(conn, source_id)
        if found is None:
            raise ApiError(404, "not_found", "해당 출처를 찾을 수 없습니다.")
        return found

    @app.get("/api/stats", dependencies=[Depends(check_token)])
    def get_stats():
        with state["pool"].connection(timeout=DB_WAIT_S) as conn:
            return stats_lookup.stats(conn)

    @app.get("/api/health")
    def health():
        try:
            with state["pool"].connection(timeout=2) as conn:
                db = conn.execute("SELECT 1").fetchone() == (1,)
        except Exception:                                         # noqa: BLE001
            db = False
        config.load_env()
        model = bool(llm_env("CHAT_MODEL")) if client_factory is None else True
        return {"status": "ok" if db and model else "degraded", "db": db, "chat_model_configured": model}

    return app


def _default_app():
    return create_app()


app = _default_app()
