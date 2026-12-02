"""답변 문장에 키보드로 칠 수 없는 문자를 쓰지 않게 바꾼다 (프롬프트 지시만 믿지 않고 코드로도 변환).

적용 시점: 출처, 숫자 검사가 끝난 뒤 최종 문장에만 (검사는 바꾸기 전 원래 문장 기준).
적용 대상: 답변 문장, 안내 문구, 출처 라벨. 원문 인용(근거 문장)은 증거라서 바꾸지 않는다.
변환표의 특수문자는 소스에 직접 쓰지 않고 유니코드 이스케이프로만 쓴다 (tests/test_source_hygiene.py).
변환 후에도 허용 문자(ASCII 출력 가능 문자, 한글 음절, 한글 자모, 줄바꿈) 밖의 문자가 남으면 그대로 두고 경고 로그를 남긴다.
STRICT=True 이면 예외 (테스트에서 켠다).
"""
import logging
import re

log = logging.getLogger("agent.sanitize")
STRICT = False

_ZERO_WIDTH = re.compile("[\u200b\u200c\u200d\u2060\ufeff]")
_SPACES = re.compile("[\u00a0\u2000-\u200a\u202f\u205f\u3000]")
_ARROWS = {**{c: "->" for c in "\u2192\u21d2\u27a1\u27f6\u279c\u2794\u279e\u21e8\u27f9"},
           **{c: "<-" for c in "\u2190\u21d0\u2b05\u27f5\u27f8\u21e6"},
           **{c: "<->" for c in "\u2194\u21d4\u27f7\u27fa"}}
_ARROW_RE = re.compile("[" + "".join(_ARROWS) + "]")
_DOT_RE = re.compile("[ \t]*[\u00b7\u318d\u2027\u2219\u2022][ \t]*")
_DASH_RE = re.compile("[ \t]*[\u2014\u2013\u2015][ \t]*")
_SIMPLE = {"\u2018": "'", "\u2019": "'", "\u201a": "'", "\u201c": '"', "\u201d": '"', "\u201e": '"',
           "\u2026": "...", "\u00d7": "x", "\u203b": "*"}
_SIMPLE_RE = re.compile("[" + "".join(_SIMPLE) + "]")
_CIRCLED_RE = re.compile("[\u2460-\u2473]")


def _dot(m):
    return ", " if re.search(r"[ \t]", m.group(0)) else "/"


def convert(text: str) -> str:
    t = _ZERO_WIDTH.sub("", text or "")
    t = _SPACES.sub(" ", t)
    t = _ARROW_RE.sub(lambda m: _ARROWS[m.group(0)], t)
    t = _DOT_RE.sub(_dot, t)                                       # 앞뒤 공백이 없으면 "/", 있으면 ", "
    t = _DASH_RE.sub(" - ", t)
    t = _SIMPLE_RE.sub(lambda m: _SIMPLE[m.group(0)], t)
    t = _CIRCLED_RE.sub(lambda m: f"{ord(m.group(0)) - 0x245F}.", t)
    return re.sub(r"[ \t]{2,}", " ", t)


def allowed(ch: str) -> bool:
    o = ord(ch)
    return ch == "\n" or 0x20 <= o <= 0x7E or 0xAC00 <= o <= 0xD7A3 or 0x1100 <= o <= 0x11FF or 0x3130 <= o <= 0x318F


def leftovers(text: str) -> list:
    """허용 문자 밖의 문자 (중복 없이, 나온 순서)."""
    return list(dict.fromkeys(c for c in text if not allowed(c)))


def sanitize(text: str) -> str:
    out = convert(text)
    bad = leftovers(out)
    if bad:
        names = ", ".join(f"U+{ord(c):04X}" for c in bad)
        log.warning("변환표에 없는 문자가 남음: %s", names)
        if STRICT:
            raise ValueError(f"변환표에 없는 문자가 남음: {names}")
    return out
