"""서버 검사: LLM 이 만든 문장이 이번 턴의 도구 결과로 뒷받침되는지.

1. source_ids 는 모두 이번 턴 도구 결과에 있는 id 여야 한다. 출처가 필요한 답(require_sources)이면 문장마다 source_ids 가 있어야 한다.
   출처(refs)가 없는 항목(설명용 trend:note, pain:total@all 등)은 인용할 수 없다. (태그는 코드가 정하므로 여기서 보지 않는다)
2. 문장 속 숫자는 인용한 항목의 문장 또는 질문에 실제로 있어야 한다 (숫자는 도구 출력 그대로, LLM 이 계산하지 않는다).
   일반 문장은 인용이 없으므로 질문에 있던 숫자 말고는 숫자를 쓸 수 없다.
"""
import re

NUM = re.compile(r"\d[\d,]*(?:\.\d+)?")


def numbers(text: str) -> set:
    """문장 속 숫자 -> 정규화한 문자열 집합 (쉼표 제거, 앞의 0 제거: '09' == '9')."""
    out = set()
    for tok in NUM.findall(text or ""):
        tok = tok.replace(",", "").rstrip(".")
        out.add(str(int(tok)) if tok.isdigit() else tok)
    return out


def check_sentences(sentences, items_by_id: dict, question_text: str = "", require_sources: bool = True) -> list:
    """-> [(문장 인덱스, 이유)]. 비어 있으면 모두 통과.
    require_sources=False: 출처 없는 문장을 허용한다 (일반 질문, 자료에 없다는 안내). 그래도 숫자는 쓸 수 없다."""
    allowed_q = numbers(question_text)
    # 제안 문장: 근거 id 를 1개 이상 인용해야 하고, 숫자는 인용한 근거에 있는 것만 (질문에 있던 숫자도 허용하지 않는다)
    fails = []
    for i, s in enumerate(sentences):
        reasons = []
        if s.proposal and not s.source_ids:
            reasons.append("제안 문장은 이번 턴 근거 id 를 1개 이상 인용해야 함")
        if s.source_ids or require_sources:
            if require_sources and not s.source_ids:
                reasons.append("source_ids 가 없음 (근거 id 가 필요함)")
            unknown = [x for x in s.source_ids if x not in items_by_id]
            if unknown:
                reasons.append(f"이번 턴 도구 결과에 없는 source_ids: {unknown}")
            no_src = [x for x in s.source_ids if x in items_by_id and not items_by_id[x].refs]
            if no_src:
                reasons.append(f"출처(문서, 페이지)가 없는 항목은 인용할 수 없음: {no_src}")
        cited = numbers(" ".join(items_by_id[x].text for x in s.source_ids if x in items_by_id))
        bad = sorted(numbers(s.text) - cited - (set() if s.proposal else allowed_q))
        if bad:
            reasons.append(f"인용한 도구 결과에 없는 숫자: {bad} (숫자는 도구 결과에 있는 그대로만 쓰고 계산하지 말 것)")
        if reasons:
            fails.append((i, "; ".join(reasons)))
    return fails
