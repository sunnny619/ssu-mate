"""LLM 호출: 속도 제한, 재시도, 사용량 기록.

google-genai SDK (google-genai 3.6.1 에서 확인). 2026-12-01 에 확인한 공식 문서:
  - 구조화 출력, usage_metadata, APIError:  https://googleapis.github.io/python-genai/
      generate_content(config={'response_mime_type': 'application/json', 'response_json_schema': <dict>})
      response.usage_metadata.prompt_token_count / candidates_token_count / thoughts_token_count
      errors.APIError: .code (HTTP 상태), .message
      response.model_version: 응답한 실제 모델 버전 (GenerateContentResponse 필드)
  - JSON 스키마 지원 범위: https://ai.google.dev/gemini-api/docs/structured-output
      enum, required, minItems/maxItems 는 지키고 minLength 등은 무시한다 -> 출력은 항상 코드로 다시 검증한다
  - 모델: https://ai.google.dev/gemini-api/docs/models  (-latest 별칭은 예고 후 바뀜 -> 고정 ID 를 쓴다)
  - 속도 제한: https://ai.google.dev/gemini-api/docs/rate-limits  (한도 초과 시 오류, "Wait and retry")

seed: GenerateContentConfig.seed 가 있다 (SDK 설명: "the model makes a best effort to provide the same response
  for repeated requests. By default, a random number is used."). API 레퍼런스(ai.google.dev/api/generate-content):
  "Seed used in decoding. If not set, the request uses a randomly generated seed." Gemini 3.x 에서 무시되는지는
  문서에 없다. 기본은 쓰지 않고, eval 에서만 --seed 로 고정할 수 있다.

temperature 는 설정하지 않는다. https://ai.google.dev/gemini-api/docs/gemini-3 (Gemini 3.6 변경 사항):
  "temperature, top_p, and top_k are deprecated and ignored. In future model generations, supplying these
  parameters returns an HTTP 400 error." Gemini 3.6 Flash 이후 모든 모델에 적용된다 (3.8 Flash 포함).
  결과를 일정하게 하려면 시스템 지시에 규칙을 구체적으로 쓴다 (같은 문서의 권고).

재시도는 여기(call_with_retry) 한 곳에서만 한다. SDK 재시도는 HttpRetryOptions(attempts=1) 로 명시해서 끈다.
  - 문서 https://ai.google.dev/gemini-api/docs/troubleshooting "Retry strategy": "the Python SDK automatically
    retries transient errors up to four times with an initial delay of approximately 1 second and a maximum delay
    of 60 seconds" (429, 5xx). 그대로라면 우리 재시도와 겹쳐 한 호출이 최대 25번까지 불린다.
  - 실제 코드 (google-genai 3.6.1, google/genai/_api_client.py retry_args): retry_options 가 None 이면
    stop_after_attempt(1), 즉 재시도하지 않는다. 기본 Client() 도 retry_options=None 이라 지금 버전은 재시도 안 함.
    "4번 재시도" 는 retry_options 를 줬을 때의 기본값(_RETRY_ATTEMPTS=5, 첫 호출 포함)이다.
  - 문서와 코드가 다르고 버전에 따라 바뀔 수 있으므로 attempts=1 로 못 박는다 (tests/test_structuring.py 가 확인).
요청 제한 시간: types.HttpOptions(timeout=<밀리초>) (SDK 필드 설명 "Timeout for the request in milliseconds").
  제한 시간이 없으면 응답 없는 요청에서 무한히 멈춘다 (2026-12-01 시험 실행에서 9분 넘게 멈춘 일이 있었음).
  제한 시간 초과, 연결 오류도 429, 5xx 처럼 다시 시도한다.
"""
import json
import os
import random
import time
from dataclasses import dataclass

from ingest import config

RETRY_CODES = {429, 500, 502, 503, 504}
DEFAULT_TIMEOUT_S = 120


def _transient(e) -> bool:
    """APIError 가 아닌 전송 오류 중 다시 시도할 것: 제한 시간 초과, 연결 실패 (httpx 계열 예외 이름으로 판단)."""
    name = type(e).__name__
    return name.endswith("Timeout") or name.endswith("TimeoutException") or name in ("ConnectError", "ReadError",
                                                                                   "RemoteProtocolError")


@dataclass
class LLMResult:
    text: str
    input_tokens: int
    output_tokens: int          # 답변 + 생각(thinking) 토큰 (둘 다 출력 요금)
    model: str                  # 응답의 model_version, 없으면 요청한 모델 ID


class RateLimiter:
    """분당 호출 수 제한: 호출 사이에 60/RPM 초 간격을 둔다."""

    def __init__(self, rpm: int, clock=time.monotonic, sleep=time.sleep):
        self.interval = 60.0 / rpm if rpm and rpm > 0 else 0.0
        self.clock, self.sleep = clock, sleep
        self.last = None

    def wait(self):
        if self.last is not None and self.interval:
            delay = self.last + self.interval - self.clock()
            if delay > 0:
                self.sleep(delay)
        self.last = self.clock()


class LLMCallError(Exception):
    """재시도 후에도 실패한 API 호출 (llm_runs.status='error')."""


def call_with_retry(fn, limiter: RateLimiter, attempts=5, base_delay=2.0, sleep=time.sleep, on_retry=None):
    """429, 5xx 는 지수 백오프(2, 4, 8, 16초 + 지터)로 다시 부른다. 그 밖의 오류는 바로 실패."""
    from google.genai import errors

    for i in range(attempts):
        limiter.wait()
        try:
            return fn()
        except errors.APIError as e:
            code = getattr(e, "code", None)
            if code not in RETRY_CODES or i == attempts - 1:
                raise LLMCallError(f"API 오류 {code}: {getattr(e, 'message', None) or e}") from e
        except Exception as e:
            if not _transient(e):
                raise
            code = type(e).__name__
            if i == attempts - 1:
                raise LLMCallError(f"전송 오류 {code}: {e}") from e
        delay = base_delay * (2 ** i) + random.uniform(0, 1)
        if on_retry:
            on_retry(code, delay)
        sleep(delay)
    raise LLMCallError("재시도 횟수 초과")


class GeminiClient:
    def __init__(self, model=None, rpm=None, api_key=None, on_retry=None, timeout_s=None, seed=None):
        from google import genai
        from google.genai import types

        config.load_env()
        self.model = model or os.environ.get("GEMINI_MODEL", "").split("#")[0].strip()
        if not self.model:
            raise SystemExit("GEMINI_MODEL 이 없습니다 (.env)")
        key = api_key or os.environ.get("GEMINI_API_KEY")
        if not key:
            raise SystemExit("GEMINI_API_KEY 가 없습니다 (.env)")
        rpm = rpm if rpm is not None else int(os.environ.get("LLM_RPM", "10").split("#")[0].strip() or 10)
        self.limiter = RateLimiter(rpm)
        timeout_s = timeout_s or int(os.environ.get("LLM_TIMEOUT_S", str(DEFAULT_TIMEOUT_S)).split("#")[0].strip())
        self.timeout_s = timeout_s
        # 키를 명시: GOOGLE_API_KEY 가 따로 있어도 그쪽이 쓰이지 않게
        self.client = genai.Client(api_key=key, http_options=types.HttpOptions(
            timeout=timeout_s * 1000,
            retry_options=types.HttpRetryOptions(attempts=1)))     # SDK 재시도 끔: call_with_retry 한 곳에서만
        self.on_retry = on_retry
        self.seed = seed                    # None 이면 보내지 않음 (실행마다 무작위)

    def generate(self, system: str, user: str, schema: dict) -> LLMResult:
        from google.genai import types

        cfg = types.GenerateContentConfig(system_instruction=system, response_mime_type="application/json",
                                          response_json_schema=schema, seed=self.seed)
        resp = call_with_retry(
            lambda: self.client.models.generate_content(model=self.model, contents=user, config=cfg),
            self.limiter, on_retry=self.on_retry)
        u = resp.usage_metadata
        out_tokens = (getattr(u, "candidates_token_count", 0) or 0) + (getattr(u, "thoughts_token_count", 0) or 0)
        return LLMResult(text=resp.text or "", input_tokens=getattr(u, "prompt_token_count", 0) or 0,
                         output_tokens=out_tokens, model=getattr(resp, "model_version", None) or self.model)


def parse_json(text: str):
    """응답 텍스트 → JSON. 실패하면 ValueError (검증 실패와 같이 취급해 한 번 다시 요청)."""
    try:
        return json.loads(text)
    except json.JSONDecodeError as e:
        raise ValueError(f"JSON 이 아님: {e.msg} (위치 {e.pos})")
