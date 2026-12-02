"""답변 형식: LLM 은 {sentences: [{text, source_ids}], abstained} 만 낸다. tag 는 LLM 이 고르지 않고 코드가 정한다 (assign_tags).

tag 는 문장이 인용한 source_ids 의 문서 종류로 결정한다 (Item.kind, tools.py).
  동아리: 동아리 활동보고서, 회의록 근거
  내부: 창업지원단 내부 문서 (결과보고서, 만족도 조사)
  메모: 담당자 메모
  일반: 출처 없음 (인사, 안내, 자료에 없다는 말). 숫자도 없어야 한다.
출처가 여러 종류면 동아리 > 내부 > 메모 순으로 첫 번째. LLM 응답에 tag 가 있어도 무시한다.
"""
from dataclasses import dataclass, field

TAGS = ("동아리", "내부", "메모", "제안", "일반")
TAG_PRIORITY = ("동아리", "내부", "메모")
MAX_SHOWN_SOURCES = 3                       # 문장마다 화면에 보이는 대표 출처 수 (나머지는 total_sources 로 "외 N건")
SCHEMA = {
    "type": "object", "required": ["sentences", "abstained"],
    "properties": {
        "sentences": {"type": "array", "items": {
            "type": "object", "required": ["text", "source_ids"],
            "properties": {"text": {"type": "string"},
                           "source_ids": {"type": "array", "items": {"type": "string"}},
                           "proposal": {"type": "boolean"}}}},
        "abstained": {"type": "boolean"}},
}


@dataclass
class Sentence:
    text: str
    tag: str
    source_ids: list = field(default_factory=list)
    proposal: bool = False                      # 추천 유형의 제안 문장 (LLM 이 표시, 태그 "제안" 은 코드가 붙인다)

    def to_dict(self):
        return {"text": self.text, "tag": self.tag, "source_ids": list(self.source_ids), "proposal": self.proposal,
                "shown_source_ids": list(self.source_ids[:MAX_SHOWN_SOURCES]), "total_sources": len(self.source_ids)}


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
        ids = s.get("source_ids", [])
        if not isinstance(ids, list) or not all(isinstance(x, str) for x in ids):
            raise ValueError(f"sentences[{i}].source_ids 는 문자열 목록이어야 함")
        out.append(Sentence(s["text"].strip(), "", ids, s.get("proposal") is True))      # LLM 이 tag 를 보내도 무시: 코드가 정한다
    return Answer(out, bool(obj.get("abstained", False)))


def assign_tags(sentences, items_by_id: dict) -> None:
    """문장의 tag 를 인용한 항목의 문서 종류로 정한다 (동아리 > 내부 > 메모, 출처 없으면 일반)."""
    for s in sentences:
        if s.proposal:
            s.tag = "제안"
            continue
        kinds = {items_by_id[x].kind for x in s.source_ids if x in items_by_id}
        s.tag = next((k for k in TAG_PRIORITY if k in kinds), "일반")
