"""소스 위생: 문자열 리터럴 안에 특수문자를 실제 문자로 쓰지 않는다 (CLAUDE.md 규칙).

이유: 복사·도구를 거치며 둥근 따옴표가 곧은 따옴표로 바뀌거나(파서가 조용히 틀림),
반대로 이스케이프가 실제 문자로 바뀐 사고가 여러 번 있었다. 문자열 안에서는 이스케이프(백슬래시 u + 코드)로 쓴다.

검사 대상: Backend 의 parsers/, ingest/, structuring/, agent/ 아래 .py
  - 문자열 리터럴(일반 문자열, f-string 조각)만 본다. 주석과 docstring 은 사람이 읽는 설명이라 제외한다.
  - 이 파일은 같은 사고를 피하려고 특수문자를 chr(코드값) 으로만 만든다 (실제 문자도, 이스케이프도 쓰지 않음).
예외가 필요하면 ALLOW 에 (파일, 줄): 이유 로 적는다.
"""
import ast
import io
import tokenize
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
DIRS = ("parsers", "ingest", "structuring", "agent")

# 막을 문자: 코드값 → 이름
BANNED = {
    0x2018: "왼쪽 작은따옴표", 0x2019: "오른쪽 작은따옴표", 0x201C: "왼쪽 큰따옴표", 0x201D: "오른쪽 큰따옴표",
    0x00B7: "가운뎃점", 0x2022: "글머리 점", 0x203B: "참고표(쌀표)", 0x00A0: "줄바꿈 없는 공백",
    0x25CB: "흰 원", 0x25CF: "검은 원", 0x25E6: "작은 흰 원", 0x25A1: "흰 네모", 0x25A0: "검은 네모",
    0x25AA: "작은 검은 네모", 0x25B6: "검은 오른쪽 세모", 0x25B7: "흰 오른쪽 세모",
    0x25C6: "검은 마름모", 0x25C7: "흰 마름모",
    **{cp: f"원문자 {cp - 0x245F}" for cp in range(0x2460, 0x2474)},          # 원문자 1~20
    **{cp: f"로마 숫자 {cp - 0x215F}" for cp in range(0x2160, 0x216C)},       # 로마 숫자 1~12
}

# 허용 예외: (Backend 기준 경로, 줄 번호) → 이유
ALLOW = {}


def _docstring_starts(source):
    """docstring 문자열 토큰의 시작 위치 (줄, 칸)."""
    starts = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
                starts.add((first.value.lineno, first.value.col_offset))
    return starts


def find_banned(source):
    """[(줄, 문자 이름, 줄 내용)] — 문자열 리터럴 안의 금지 문자."""
    docs = _docstring_starts(source)
    hits = []
    string_types = {tokenize.STRING}
    if hasattr(tokenize, "FSTRING_MIDDLE"):          # Python 3.12+: f-string 은 조각 토큰으로 나뉜다
        string_types.add(tokenize.FSTRING_MIDDLE)
    for tok in tokenize.generate_tokens(io.StringIO(source).readline):
        if tok.type not in string_types or tok.start in docs:
            continue
        for offset, ch in enumerate(tok.string):
            if ord(ch) in BANNED:
                line = tok.start[0] + tok.string[:offset].count("\n")
                hits.append((line, BANNED[ord(ch)], source.splitlines()[line - 1].strip()))
    return hits


def _files():
    return sorted(p for d in DIRS for p in (BACKEND / d).rglob("*.py"))


@pytest.mark.parametrize("path", _files(), ids=lambda p: p.relative_to(BACKEND).as_posix())
def test_no_banned_chars_in_string_literals(path):
    rel = path.relative_to(BACKEND).as_posix()
    hits = [h for h in find_banned(path.read_text(encoding="utf-8")) if (rel, h[0]) not in ALLOW]
    assert not hits, "문자열 안의 특수문자는 이스케이프로 쓰세요:\n" + "\n".join(
        f"  {rel}:{line} {name}: {text[:100]}" for line, name, text in hits)


def test_checker_catches_and_skips_correctly():
    """검사기 자체 확인: 문자열 안은 잡고, 주석, docstring, 이스케이프는 통과."""
    q, dot = chr(0x2018), chr(0x00B7)
    bs = chr(92)
    src = (f'"""모듈 설명 {dot} 괜찮음"""\n'
           f'# 주석 {q} 괜찮음\n'
           f'A = "이스케이프 {bs}u2018 괜찮음"\n'
           f'B = "실제 문자 {q}"\n'
           f'def f():\n    """함수 설명 {dot}"""\n    return f"조각 {{1}} {dot}"\n')
    hits = find_banned(src)
    assert [(line, name) for line, name, _ in hits] == [(4, "왼쪽 작은따옴표"), (7, "가운뎃점")]
