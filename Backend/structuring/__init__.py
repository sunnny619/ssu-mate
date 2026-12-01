"""LLM 구조화: ingest 가 넣은 사실(activities, meetings, survey_responses, staff_notes)을 해석해
LLM 칸과 해석 테이블(activity_topics, startup_signals, pain_points)을 채운다.

    python -m structuring run  [--target activities|meetings|surveys|notes|all] [--limit N] [--dry-run] [--redo]
    python -m structuring eval [--labels ../data/fake/eval/labels.json]

원칙 (CLAUDE.md): 마스킹된 텍스트만 보낸다, 실제 데이터는 명시적으로 허용할 때만, 사람이 검수한 행은 건드리지 않는다,
LLM 출력은 코드로 검증한다(목록 밖 값, 본문에 없는 인용은 거부).
"""

PROMPT_VERSION = "v2"     # 프롬프트를 바꾸면 prompts/v<n+1> 을 새로 만들고 여기를 바꾼다 (이전 버전 파일은 수정하지 않는다)
                          # v2: prompts/DEFINITIONS.md (2026-12-01) 반영
