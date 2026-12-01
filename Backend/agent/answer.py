"""답변 형식: {sentences: [{text, tag, source_ids}], abstained}.

tag 는 동아리 / 내부 / 메모 / 일반 중 하나. 일반 외에는 source_ids 필수 (check.py 가 검사한다).
  동아리: 동아리 활동보고서, 회의록에서 나온 근거 (act:, meet:, sig:, 회의록 인용)
  내부: 창업지원단이 집계한 통계, 내부 자료 (trend:, pain: 요약)
  메모: 담당자 메모 (note:)
  일반: 자료 없이 하는 말 (인사, 안내, 자료에 없다는 말). 출처도 숫자도 없어야 한다.
"""
from dataclasses import dataclass, field

TAGS = ("동아리", "내부", "메모", "일반")
SCHEMA = {
    "type": "object", "required": ["sentences", "abstained"],
    "properties": {
        "sentences": {"type": "array", "items": {
            "type": "object", "required": ["text", "tag", "source_ids"],
            "properties": {"text": {"type": "string"}, "tag": {"type": "string", "enum": list(TAGS)},
                           "source_ids": {"type": "array", "items": {"type": "string"}}}}},
        "abstained": {"type": "boolean"}},
}


@dataclass
class Sentence:
    text: str
    tag: str
    source_ids: list = field(default_factory=list)

    def to_dict(self):
        return {"text": self.text, "tag": self.tag, "source_ids": list(self.source_ids)}


@dataclass
class Answer:
    sentences: list
    abstained: bool = False

    def to_dict(self):
        return {"sentences": [s.to_dict() for s in self.sentences], "abstained": self.abstained}


def parse(obj) -> Answer:
    """LLM 의 JSON -> Answer. 형식이 틀리면 ValueError (검증 실패로 다루어 다시 요청)."""
    if not isinstance(obj, dict) or not isinstance(obj.get("sentences"), list):
        raise ValueError("답변이 {sentences: [...], abstained: 불리언} 형식이 아님")
    out = []
    for i, s in enumerate(obj["sentences"]):
        if not isinstance(s, dict) or not isinstance(s.get("text"), str) or not s["text"].strip():
            raise ValueError(f"sentences[{i}] 에 text 가 없음")
        if s.get("tag") not in TAGS:
            raise ValueError(f"sentences[{i}].tag 는 {', '.join(TAGS)} 중 하나여야 함: {s.get('tag')!r}")
        ids = s.get("source_ids", [])
        if not isinstance(ids, list) or not all(isinstance(x, str) for x in ids):
            raise ValueError(f"sentences[{i}].source_ids 는 문자열 목록이어야 함")
        out.append(Sentence(s["text"].strip(), s["tag"], ids))
    return Answer(out, bool(obj.get("abstained", False)))
