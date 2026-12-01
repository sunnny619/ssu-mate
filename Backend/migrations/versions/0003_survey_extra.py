"""survey_extra: 만족도 응답의 나머지 열(사업명·연도·기수 등)

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-01

survey 파서가 점수·서술형으로 쓰지 않는 열을 extra {열 이름: 값} 로 넘긴다.
program_id 를 정하지 못한 응답을 나중에 사업에 연결할 근거로 남긴다. 개인정보 열은 파서가 읽지 않는다.
"""
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE survey_responses
            ADD COLUMN extra JSONB NOT NULL DEFAULT '{}'::jsonb
                CONSTRAINT survey_responses_extra_object CHECK (jsonb_typeof(extra) = 'object')
    """)


def downgrade() -> None:
    op.execute("ALTER TABLE survey_responses DROP COLUMN extra")
