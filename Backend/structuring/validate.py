"""LLM 출력 검증 도구. LLM 출력은 믿지 않는다: 목록 밖 값, 원문에 없는 인용은 거부한다."""
import re

_WS = re.compile(r"\s+")


def squash(s) -> str:
    """공백, 줄바꿈 제거. DB CHECK activities_quote_in_body 의 regexp_replace(x, '\\s+', '', 'g') 와 같은 비교."""
    return _WS.sub("", s or "")


def quote_in(quote, text) -> bool:
    q = squash(quote)
    return bool(q) and q in squash(text)


def check_enum(value, allowed, field) -> list:
    return [] if value in allowed else [f"{field} 값 {value!r} 는 목록에 없음 (가능: {', '.join(allowed)})"]


def check_list(values, allowed, field) -> list:
    if not isinstance(values, list):
        return [f"{field} 는 배열이어야 함"]
    bad = [v for v in values if v not in allowed]
    return [f"{field} 의 {bad} 는 목록에 없음 (가능: {', '.join(allowed)})"] if bad else []


def check_quote(quote, text, field, where="본문") -> list:
    if not isinstance(quote, str) or not quote.strip():
        return [f"{field} 가 비어 있음"]
    return [] if quote_in(quote, text) else [f"{field} {quote[:40]!r} 는 {where}에 그대로 있는 문장이 아님"]


def dedupe(items, keys):
    seen, out = set(), []
    for it in items:
        k = tuple(squash(str(it.get(x))) for x in keys)
        if k not in seen:
            seen.add(k)
            out.append(it)
    return out
