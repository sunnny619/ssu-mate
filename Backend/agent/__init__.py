"""챗봇 에이전트 코어 (프레임워크 없이 직접 구현).

    python -m agent ask "질문" [--json]

구성: tools(도구 레지스트리, 출처 id), llm(Gemini function calling), loop(에이전트 루프), answer(답변 형식),
check(서버 검사), cache(같은 질문, 같은 도구 결과 캐시). structuring 은 건드리지 않고 속도 제한, 재시도만 가져다 쓴다.

원칙 (CLAUDE.md): 숫자는 도구가 SQL 로 계산한다 (LLM 이 계산하지 않는다), 모든 문장에 원문 출처가 붙는다,
가상 데이터만, LLM 에는 DB 의 마스킹된 값만 보낸다.
"""

PROMPT_VERSION = "chat-v1"      # 프롬프트를 바꾸면 올린다 (캐시 키에 들어감)
