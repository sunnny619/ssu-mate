"""챗봇용 LLM 호출: Gemini function calling (google-genai SDK).

설치된 버전: google-genai 3.6.1. 2026-12-01 에 확인한 출처 (기억이 아니라 설치된 소스와 공식 문서):
  - 함수 선언: types.FunctionDeclaration(name, description, parameters_json_schema) 를 types.Tool(function_declarations=[...])
    로 묶어 GenerateContentConfig(tools=[...]) 에 준다. parameters_json_schema 의 SDK 설명: "Describes the parameters to the
    function in JSON Schema format. The schema must describe an object" (google/genai/types.py, FunctionDeclaration).
    공식 문서: https://ai.google.dev/gemini-api/docs/function-calling
  - 호출 요청: response.function_calls (GenerateContentResponse.function_calls, 첫 후보의 function_call 파트 목록).
  - 자동 함수 호출은 끈다: AutomaticFunctionCallingConfig(disable=True). 루프(도구 호출 한도, 강제 검색, 출처 검사)를 우리가
    직접 돌리기 위해서다. 모드: ToolConfig(function_calling_config=FunctionCallingConfig(mode="AUTO")) (AUTO, ANY, NONE, VALIDATED).
  - 도구 결과 되돌리기: SDK 의 자동 호출 루프(google/genai/models.py generate_content, 6226~6245행 부근)가 하는 대로
    모델의 응답 content(response.candidates[0].content) 를 그대로 contents 에 이어 붙이고, 이어서
    types.Content(role="user", parts=[types.Part.from_function_response(name=..., response={...})]) 를 붙인다.
    모델 content 를 그대로 되돌려야 thought_signature (Part.thought_signature: "An opaque signature for the thought so it
    can be reused in subsequent requests") 가 보존된다 -> Message.raw 에 원본을 들고 있다.
  - 구조화 출력(response_mime_type, response_json_schema), usage_metadata, APIError: structuring/llm.py 머리말과 같음
    (https://googleapis.github.io/python-genai/).
  - temperature 는 설정하지 않는다 (Gemini 3.6 이후 무시됨, structuring/llm.py 머리말 참고).
도구 호출 단계와 최종 답변 단계는 호출을 나눈다 (한 호출에 도구와 JSON 스키마를 같이 주지 않음).

모델은 .env 의 CHAT_MODEL 만 쓴다. 없으면 GEMINI_MODEL (구조화 전용) 로 대체하지 않고 멈춘다.
무료 한도는 모델마다 따로라서 속도 제한(LLM_RPM)도 모델별 제한기를 따로 둔다 (구조화 모델과 섞이지 않음).
"""
import os
from dataclasses import dataclass, field

from ingest import config
from structuring.llm import DEFAULT_TIMEOUT_S, RateLimiter, call_with_retry

_LIMITERS: dict[str, RateLimiter] = {}


def limiter_for(model: str, rpm: int) -> RateLimiter:
    """모델마다 하나 (같은 프로세스에서 같은 모델을 쓰는 호출끼리만 간격을 공유한다)."""
    if model not in _LIMITERS:
        _LIMITERS[model] = RateLimiter(rpm)
    return _LIMITERS[model]


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).split("#")[0].strip()


@dataclass
class ToolCallReq:
    name: str
    args: dict


@dataclass
class Message:
    role: str                                   # "user" | "model" | "tool"
    text: str = ""
    calls: list = field(default_factory=list)   # role=model: [ToolCallReq]
    results: list = field(default_factory=list)  # role=tool: [(도구 이름, 결과 dict)]
    raw: object = None                          # role=model: 제공자의 원본 content (thought_signature 보존)


@dataclass
class ChatResult:
    text: str
    calls: list                                 # [ToolCallReq]
    input_tokens: int
    output_tokens: int                          # 답변 + 생각 토큰
    model: str
    raw: object = None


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

    # ── 변환 ──
    @staticmethod
    def _contents(messages):
        from google.genai import types

        out = []
        for m in messages:
            if m.role == "user":
                out.append(types.Content(role="user", parts=[types.Part(text=m.text)]))
            elif m.role == "model":
                out.append(m.raw if m.raw is not None else types.Content(
                    role="model", parts=[types.Part.from_function_call(name=c.name, args=c.args) for c in m.calls]
                    or [types.Part(text=m.text)]))
            else:
                out.append(types.Content(role="user", parts=[
                    types.Part.from_function_response(name=n, response=r) for n, r in m.results]))
        return out

    def generate(self, purpose, system, messages, tools=None, schema=None) -> ChatResult:
        """tools: [{name, description, schema}] (도구 호출 단계) 또는 schema: JSON 스키마 (JSON 답변 단계). 둘은 같이 쓰지 않는다."""
        from google.genai import types

        kw = {"system_instruction": system}
        if tools:
            kw["tools"] = [types.Tool(function_declarations=[
                types.FunctionDeclaration(name=t["name"], description=t["description"], parameters_json_schema=t["schema"])
                for t in tools])]
            kw["automatic_function_calling"] = types.AutomaticFunctionCallingConfig(disable=True)
            kw["tool_config"] = types.ToolConfig(function_calling_config=types.FunctionCallingConfig(mode="AUTO"))
        if schema:
            kw["response_mime_type"] = "application/json"
            kw["response_json_schema"] = schema
        cfg = types.GenerateContentConfig(**kw)
        contents = self._contents(messages)
        resp = call_with_retry(
            lambda: self.client.models.generate_content(model=self.model, contents=contents, config=cfg),
            self.limiter, on_retry=self.on_retry)
        u = resp.usage_metadata
        cand = resp.candidates[0].content if resp.candidates and resp.candidates[0].content else None
        parts = (cand.parts or []) if cand else []
        text = "".join(p.text for p in parts if p.text and not p.thought and not p.function_call)
        calls = [ToolCallReq(c.name, dict(c.args or {})) for c in (resp.function_calls or [])]
        return ChatResult(text=text, calls=calls, input_tokens=getattr(u, "prompt_token_count", 0) or 0,
                          output_tokens=(getattr(u, "candidates_token_count", 0) or 0) + (getattr(u, "thoughts_token_count", 0) or 0),
                          model=getattr(resp, "model_version", None) or self.model, raw=cand)
