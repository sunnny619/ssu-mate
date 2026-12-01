"""서버 검사: LLM 이 만든 문장이 이번 턴의 도구 결과로 뒷받침되는지.

1. 일반이 아닌 문장은 source_ids 가 있어야 하고, 모두 이번 턴 도구 결과에 있는 id 여야 한다. 메모 문장은 note: id 만.
   출처(refs)가 없는 항목(설명용 trend:note, pain:total 등)은 인용할 수 없다.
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


def check_sentences(sentences, items_by_id: dict, question_text: str = "") -> list:
    """-> [(문장 인덱스, 이유)]. 비어 있으면 모두 통과."""
    allowed_q = numbers(question_text)
    fails = []
    for i, s in enumerate(sentences):
        reasons = []
        if s.tag != "일반":
            if not s.source_ids:
                reasons.append("일반이 아닌 문장에 source_ids 가 없음")
            unknown = [x for x in s.source_ids if x not in items_by_id]
            if unknown:
                reasons.append(f"이번 턴 도구 결과에 없는 source_ids: {unknown}")
            no_src = [x for x in s.source_ids if x in items_by_id and not items_by_id[x].refs]
            if no_src:
                reasons.append(f"출처(문서, 페이지)가 없는 항목은 인용할 수 없음: {no_src}")
            if s.tag == "메모" and not all(x.startswith("note:") for x in s.source_ids):
                reasons.append("메모 문장은 note: 로 시작하는 source_ids 만 인용해야 함")
        cited = numbers(" ".join(items_by_id[x].text for x in s.source_ids if x in items_by_id))
        bad = sorted(numbers(s.text) - cited - allowed_q)
        if bad:
            reasons.append(f"인용한 도구 결과에 없는 숫자: {bad} (숫자는 도구 결과에 있는 그대로만 쓰고 계산하지 말 것)")
        if reasons:
            fails.append((i, "; ".join(reasons)))
    return fails
