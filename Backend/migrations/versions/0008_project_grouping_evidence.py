"""club_projects.grouping_evidence: 왜 같은 프로젝트로 묶었는지 (규칙, 점수)

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-01

group-projects 는 제목 말고 구조 단서(같은 달, 같은 장소, 같은 인원, 7일 간격, 따옴표 이름, 영문 키)를 점수로 합산한다.
묶은 근거는 [{"pages": [활동 id, 활동 id], "score": 점수, "rules": [규칙 이름]}] 로 남겨 검수할 때 볼 수 있게 한다.
규칙으로 만든 프로젝트만 값이 있고, 사람이 만든 프로젝트는 NULL.
"""
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE club_projects ADD COLUMN grouping_evidence JSONB")
    op.execute("ALTER TABLE club_projects ADD COLUMN grouping_version TEXT")


def downgrade() -> None:
    op.execute("ALTER TABLE club_projects DROP COLUMN grouping_version")
    op.execute("ALTER TABLE club_projects DROP COLUMN grouping_evidence")
