"""organizations.intro, contact_email: 동아리 프로필(Frontend 동아리 탐색)에 쓰는 공식 소개와 연락처

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-01

intro: 동아리가 공식으로 낸 한두 문장 소개 (LLM 이 만들지 않는다). 없으면 NULL.
contact_email: 공식 연락처 메일(동아리 대표 메일 등). 개인 이름, 전화번호는 저장하지 않는다 (CLAUDE.md 원칙 5). 없으면 NULL.
"""
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE organizations ADD COLUMN intro TEXT")
    op.execute("ALTER TABLE organizations ADD COLUMN contact_email TEXT")
    op.execute("""ALTER TABLE organizations ADD CONSTRAINT organizations_contact_email_format
                  CHECK (contact_email IS NULL OR contact_email ~ '^[^@\\s]+@[^@\\s]+\\.[^@\\s]+$')""")


def downgrade() -> None:
    op.execute("ALTER TABLE organizations DROP CONSTRAINT organizations_contact_email_format")
    op.execute("ALTER TABLE organizations DROP COLUMN contact_email")
    op.execute("ALTER TABLE organizations DROP COLUMN intro")
