"""프롬프트 읽기와 렌더링.

prompts/<버전>/<이름>.md 의 {{TOPICS}} {{ACTIVITY_TYPES}} {{ROLES}} {{SIGNALS}} {{PAIN}} 를 채운다.
  - 분야, 활동 유형: DB(topics, activity_types)의 코드, 이름, 설명
  - 역할: vocab.ROLES (DB CHECK 와 같은 값)
  - 창업 신호, 애로사항: 코드는 vocab 상수, 설명은 prompts/<버전>/vocab.json (프롬프트의 일부라 버전 폴더에 둔다)
버전 폴더의 파일은 수정하지 않는다. 바꿀 때는 새 버전 폴더를 만든다.
"""
import json
from pathlib import Path

from .. import vocab

DIR = Path(__file__).resolve().parent
NAMES = ("activity", "meeting", "survey", "note")


def _lines(rows):
    return "\n".join(f"- {code} ({name}): {desc}" if desc else f"- {code} ({name})" for code, name, desc in rows)


def render(version: str, name: str, taxonomy: dict) -> str:
    text = (DIR / version / f"{name}.md").read_text(encoding="utf-8")
    desc = json.loads((DIR / version / "vocab.json").read_text(encoding="utf-8"))
    missing_desc = (set(vocab.SIGNALS) - set(desc["signals"])) | (set(vocab.PAIN_CATEGORIES) - set(desc["pain"]))
    if missing_desc:
        raise ValueError(f"prompts/{version}/vocab.json 에 설명이 없는 코드: {sorted(missing_desc)}")
    fill = {
        "TOPICS": _lines(taxonomy["topics"]),
        "ACTIVITY_TYPES": _lines(taxonomy["activity_types"]),
        "ROLES": ", ".join(vocab.ROLES),
        "SIGNALS": "\n".join(f"- {c}: {desc['signals'][c]}" for c in vocab.SIGNALS),
        "PAIN": "\n".join(f"- {c}: {desc['pain'][c]}" for c in vocab.PAIN_CATEGORIES),
    }
    for k, v in fill.items():
        text = text.replace("{{" + k + "}}", v)
    if "{{" in text:
        raise ValueError(f"채우지 못한 자리표시가 남음: prompts/{version}/{name}.md")
    return text
