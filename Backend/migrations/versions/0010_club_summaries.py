"""club_summaries: 동아리별 AI 활동 요약 (구조화된 데이터만 입력, 출처 문서, 프롬프트 버전, 입력 해시)

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-01

LLM 해석이라 모델명, 프롬프트 버전, 검수 상태를 함께 둔다 (CLAUDE.md 원칙 1).
같은 입력(input_hash)과 같은 프롬프트 버전이면 다시 부르지 않고 재사용한다.
source_docs: 요약 입력에 쓴 문서 [{"doc": 파일 경로, "page": 페이지 또는 null}]. 화면에서 출처로 보여 준다.
동아리마다 현재 요약은 1행 (org_id 가 PK), 입력이 바뀌어 다시 만들면 덮어쓴다.
"""
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE club_summaries (
            org_id         BIGINT PRIMARY KEY REFERENCES organizations(id) ON DELETE CASCADE,
            summary        TEXT   NOT NULL,
            source_docs    JSONB  NOT NULL,
            input_hash     TEXT   NOT NULL,
            model          TEXT   NOT NULL,
            prompt_version TEXT   NOT NULL,
            review_status  TEXT   NOT NULL DEFAULT 'auto'
                           CHECK (review_status IN ('auto', 'verified', 'corrected', 'rejected')),
            created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT club_summaries_has_sources CHECK (jsonb_array_length(source_docs) >= 1)
        )""")


def downgrade() -> None:
    op.execute("DROP TABLE club_summaries")
