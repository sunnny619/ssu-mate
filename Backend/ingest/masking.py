"""저장 전 개인정보 마스킹.

가리는 것
  - 이름 목록에 있는 이름: 회의록 파서의 _pii.names (참석자, 작성자) → '[이름]'
  - 전화번호, 이메일, 학번 패턴 → '[전화번호]' '[이메일]' '[학번]' (internal_doc.PII_PATTERNS 와 같은 규칙)

한계 (이 단계에서 해결하지 않음)
  - 이름 목록이 없는 자유 텍스트 속 이름은 가리지 못한다.
    예: 활동보고서 본문의 "김OO 학생이 발표", 만족도 서술형, 담당자 메모 속 이름.
    활동보고서, 만족도, 담당자 메모는 파서가 이름 목록을 주지 않으므로 패턴만 가린다.
  - 성 없이 이름만 쓴 경우("민준이가")나 띄어 쓴 이름("김 민준")은 목록과 달라 가려지지 않는다.
  - 다음 단계(LLM, 임베딩)로 보내기 전에 이름 인식기(NER) 등으로 한 번 더 걸러야 한다.
"""
from parsers.internal_doc import PII_PATTERNS

NAME_TOKEN = "[이름]"


def mask_text(text, names=()):
    """text 가 None 이면 None. 이름은 긴 것부터 바꿔 '김민준' 안의 '민준' 같은 부분 일치가 먼저 먹히지 않게 한다."""
    if text is None:
        return None
    for n in sorted({n.strip() for n in names if n and len(n.strip()) >= 2}, key=len, reverse=True):
        text = text.replace(n, NAME_TOKEN)
    for pat, rep in PII_PATTERNS:
        text = pat.sub(rep, text)
    return text


def mask_dict(d, names=()):
    return {k: mask_text(v, names) if isinstance(v, str) else v for k, v in (d or {}).items()}
