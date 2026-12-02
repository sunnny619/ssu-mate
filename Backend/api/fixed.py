"""고정 질문(칩, 퀵카드): 완성된 답변 전체를 캐시해서 같은 질문이면 LLM 을 부르지 않는다.

키: 원문 질문(공백 정리) + 데이터 지문(문서, 활동, 메모, 해석 수 등) + 모델 + 프롬프트 버전. 데이터가 바뀌면 키가 달라져 새로 만든다.
저장 위치는 챗봇 캐시와 같다 (api/cache.py: 배포에서는 /tmp, 인스턴스마다 따로). 질문 목록이 이 파일 한 곳에 있고 프론트는 /api/stats 로 받는다.
"""
from agent import PROMPT_VERSION
from agent.cache import key_of
from agent.llm import env as llm_env
from agent.loop import Agent

# 프론트의 퀵카드와 칩이 보내는 질문. 추천 유형이 잘 받는 질문 문장.
SUGGESTIONS = (
    {"id": "plan", "title": "이번 학기 기획 거리", "desc": "추세, 애로, 창업 신호로 제안", "question": "이번 학기 기획 거리 보여줘"},
    {"id": "trend", "title": "관심이 늘어난 분야", "desc": "분야별 활동 동아리 증감", "question": "요즘 관심이 늘어난 분야는?"},
    {"id": "pain", "title": "반복되는 애로사항", "desc": "애로사항 상위 3가지", "question": "반복되는 애로사항 TOP 3"},
    {"id": "startup", "title": "창업 가능성 있는 동아리", "desc": "창업 신호가 기록된 동아리", "question": "창업 가능성 있는 동아리는?"},
)


def normalize(question: str) -> str:
    return " ".join((question or "").split())


FIXED = {normalize(s["question"]) for s in SUGGESTIONS}


def is_fixed(question: str) -> bool:
    return normalize(question) in FIXED


def fixed_key(conn, question: str) -> str:
    fingerprint = Agent(conn, None)._fingerprint()          # 데이터 지문 (Agent 가 캐시 키에 쓰는 것과 같은 값). LLM 클라이언트는 필요 없다
    return key_of("fixed", llm_env("CHAT_MODEL") or "unset", PROMPT_VERSION, normalize(question), fingerprint)


def cacheable(response: dict) -> bool:
    """완성된 정상 답변만 저장한다 (자료 없음 안내나 빈 답은 저장하지 않는다)."""
    return bool(response.get("sentences")) and not response.get("abstained")


def replay(stored: dict) -> dict:
    """저장된 답변을 돌려준다. LLM 호출 0회, 캐시 적중을 usage 에 표시한다."""
    out = dict(stored)
    out["usage"] = {"llm_calls": 0, "input_tokens": 0, "output_tokens": 0, "cache_hit": True}
    return out
