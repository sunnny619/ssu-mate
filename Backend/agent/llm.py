"""챗봇용 LLM 호출 (google-genai SDK, JSON 출력).

구조: 질문마다 "계획 1회 + 답변 1회" (검사 실패 시 재생성 1회만 추가). 계획 호출이 다시 쓰기, 유형, 도구 계획(인자 포함)을
JSON 으로 주고, 도구는 코드가 실행한다 (function calling 루프를 돌지 않는다: 호출 수와 토큰을 줄이려는 구조).
그래서 이 클라이언트는 도구 선언 없이 JSON 스키마 출력만 쓴다.

설치된 버전: google-genai 3.6.1. 2026-12-01 에 확인한 출처 (기억이 아니라 설치된 소스와 공식 문서):
  - 구조화 출력(response_mime_type, response_json_schema), usage_metadata, APIError: structuring/llm.py 머리말과 같음
    (https://googleapis.github.io/python-genai/, https://ai.google.dev/gemini-api/docs/structured-output)
  - 생각(thinking) 줄이기: GenerateContentConfig(thinking_config=types.ThinkingConfig(thinking_level=...)).
    SDK 소스(google/genai/types.py): ThinkingConfig 의 필드는 include_thoughts, thinking_budget, thinking_level.
    thinking_level 설명 "The number of thoughts tokens that the model should generate." 값(types.ThinkingLevel):
    MINIMAL, LOW, MEDIUM, HIGH, XHIGH. thinking_budget 은 토큰 수이고 "0 is DISABLED. -1 is AUTOMATIC. The default values
    and allowed ranges are model dependent." (모델마다 허용 범위가 달라 이 모델에서 확신할 수 없어 쓰지 않는다)
    공식 문서: https://ai.google.dev/gemini-api/docs/thinking
    계획 단계는 MINIMAL, 답변 단계는 LOW. 모델이 그 수준을 받지 않으면(400, thinking 언급) 한 단계 높여 한 번 더 시도한다.
    .env 의 CHAT_THINK_PLAN, CHAT_THINK_ANSWER 로 바꿀 수 있다. 실제 효과(출력 토큰)는 실제 실행에서 확인해야 한다.
  - temperature 는 설정하지 않는다 (Gemini 3.6 이후 무시됨, structuring/llm.py 머리말 참고).
  - 429 중 "per day" (하루 한도) 는 기다려도 풀리지 않으므로 재시도하지 않고 QuotaExceeded 로 바로 멈춘다.
    (structuring/llm.py 의 call_with_retry 는 429 를 모두 최대 5번 다시 시도해 하루 한도에서 7분을 헛되이 썼다.)

모델은 .env 의 CHAT_MODEL 만 쓴다. 없으면 GEMINI_MODEL (구조화 전용) 로 대체하지 않고 멈춘다.
무료 한도는 모델마다 따로라서 속도 제한(LLM_RPM)도 모델별 제한기를 따로 둔다 (구조화 모델과 섞이지 않음).
"""
import os
from dataclasses import dataclass, field

from ingest import config
from structuring.llm import DEFAULT_TIMEOUT_S, LLMCallError, RateLimiter, call_with_retry

_LIMITERS: dict[str, RateLimiter] = {}
THINK_ORDER = ["MINIMAL", "LOW", "MEDIUM", "HIGH", "XHIGH"]
THINK_DEFAULT = {"plan": "MINIMAL", "answer": "LOW"}


class QuotaExceeded(LLMCallError):
    """하루 한도 초과: 기다려도 풀리지 않는다 (재시도하지 않는다)."""


def limiter_for(model: str, rpm: int) -> RateLimiter:
    """모델마다 하나 (같은 프로세스에서 같은 모델을 쓰는 호출끼리만 간격을 공유한다)."""
    if model not in _LIMITERS:
        _LIMITERS[model] = RateLimiter(rpm)
    return _LIMITERS[model]


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).split("#")[0].strip()


@dataclass
class Message:
    role: str                                   # "user" | "model"
    text: str = ""


@dataclass
class ChatResult:
    text: str
    input_tokens: int
    output_tokens: int                          # 답변 + 생각 토큰
    model: str
    thinking: str = ""                          # 실제로 쓴 생각 수준


def is_thinking_error(e) -> bool:
    """400 이면서 생각 설정(thinking)을 문제 삼는 오류인지 (그 수준을 모델이 받지 않을 때)."""
    return getattr(e, "code", None) == 400 and "think" in str(getattr(e, "message", None) or e).lower()


class ChatClient:
    def __init__(self, model=None, rpm=None, api_key=None, on_retry=None, timeout_s=None):
        from google import genai
        from google.genai import types

        config.load_env()
        self.model = model or env("CHAT_MODEL")
        if not self.model:
            raise SystemExit("CHAT_MODEL 이 없습니다 (.env). 챗봇은 구조화용 GEMINI_MODEL 로 대체하지 않습니다 "
                             "(모델마다 무료 한도가 따로이고, GEMINI_MODEL 은 캐시 키에 들어 있어 바꾸면 안 됩니다).")
        key = api_key or os.environ.get("GEMINI_API_KEY")
        if not key:
            raise SystemExit("GEMINI_API_KEY 가 없습니다 (.env)")
        rpm = rpm if rpm is not None else int(env("LLM_RPM", "10") or 10)
        self.limiter = limiter_for(self.model, rpm)
        self.timeout_s = timeout_s or int(env("LLM_TIMEOUT_S", str(DEFAULT_TIMEOUT_S)))
        self.client = genai.Client(api_key=key, http_options=types.HttpOptions(
            timeout=self.timeout_s * 1000, retry_options=types.HttpRetryOptions(attempts=1)))   # 재시도는 call_with_retry 한 곳
        self.on_retry = on_retry
        self.levels = {"plan": env("CHAT_THINK_PLAN", THINK_DEFAULT["plan"]).upper(),
                       "answer": env("CHAT_THINK_ANSWER", THINK_DEFAULT["answer"]).upper()}
        for p, lv in self.levels.items():
            if lv not in THINK_ORDER:
                raise SystemExit(f"생각 수준 {lv!r} 을 알 수 없습니다 (.env, 가능한 값: {', '.join(THINK_ORDER)})")

    @staticmethod
    def _contents(messages):
        from google.genai import types

        return [types.Content(role="user" if m.role == "user" else "model", parts=[types.Part(text=m.text)])
                for m in messages]

    def _call(self, contents, system, schema, level):
        from google.genai import errors, types

        cfg = types.GenerateContentConfig(system_instruction=system, response_mime_type="application/json",
                                          response_json_schema=schema,
                                          thinking_config=types.ThinkingConfig(thinking_level=level))

        def go():
            try:
                return self.client.models.generate_content(model=self.model, contents=contents, config=cfg)
            except errors.APIError as e:
                if getattr(e, "code", None) == 429 and "per day" in str(getattr(e, "message", None) or e).lower():
                    raise QuotaExceeded(f"API 오류 429 (하루 한도 초과): {getattr(e, 'message', None) or e}") from e
                raise                                              # 그 밖의 429, 5xx 는 call_with_retry 가 다시 시도한다
        return call_with_retry(go, self.limiter, on_retry=self.on_retry)

    def generate(self, purpose, system, messages, schema) -> ChatResult:
        """purpose: 'plan' | 'answer' (생각 수준을 정한다). 결과는 JSON 텍스트."""
        contents = self._contents(messages)
        level = self.levels.get(purpose, "LOW")
        try:
            resp = self._call(contents, system, schema, level)
        except LLMCallError as e:                                  # call_with_retry 가 감싼 400 은 원인이 __cause__ 에 있다
            cause = e.__cause__
            if cause is not None and is_thinking_error(cause) and level != THINK_ORDER[-1]:
                level = THINK_ORDER[THINK_ORDER.index(level) + 1]
                self.levels[purpose] = level                       # 받아 준 수준을 기억한다
                resp = self._call(contents, system, schema, level)
            else:
                raise
        u = resp.usage_metadata
        cand = resp.candidates[0].content if resp.candidates and resp.candidates[0].content else None
        parts = (cand.parts or []) if cand else []
        text = "".join(p.text for p in parts if p.text and not p.thought)
        return ChatResult(text=text, input_tokens=getattr(u, "prompt_token_count", 0) or 0,
                          output_tokens=(getattr(u, "candidates_token_count", 0) or 0) + (getattr(u, "thoughts_token_count", 0) or 0),
                          model=getattr(resp, "model_version", None) or self.model, thinking=level)
