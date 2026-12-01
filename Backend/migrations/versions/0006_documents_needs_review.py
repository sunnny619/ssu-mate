"""documents.needs_review: 사람이 확인해야 하는 문서 표시

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-01

같은 동아리, 같은 보고 월의 활동보고서가 게시글 URL 이 다르게 또 들어오면 ingest 는 자동으로 대체하지 않는다.
(수정 제출본인지, 다른 달 보고서를 잘못 올린 것인지, 같은 내용을 두 번 올린 것인지 코드로 알 수 없다)
새 문서는 현재 버전으로 올리지 않고(is_current=false) needs_review=true 와 이유를 남긴다.
같은 URL 이면 수정본으로 보고 예전처럼 대체한다.
"""
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE documents
            ADD COLUMN needs_review  BOOLEAN NOT NULL DEFAULT false,
            ADD COLUMN review_reason TEXT,
            ADD CONSTRAINT documents_review_reason_needs_flag
                CHECK (review_reason IS NULL OR needs_review)
    """)
    op.execute("CREATE INDEX idx_documents_needs_review ON documents (id) WHERE needs_review")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_documents_needs_review")
    op.execute("""
        ALTER TABLE documents
            DROP CONSTRAINT IF EXISTS documents_review_reason_needs_flag,
            DROP COLUMN IF EXISTS review_reason,
            DROP COLUMN IF EXISTS needs_review
    """)
