"""llm_runs.run_label: 반복 실행의 회차 구분

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-01

같은 프롬프트, 같은 모델이라도 실행마다 답이 달라진다 (Gemini 3.6+ 는 temperature 를 무시).
`python -m structuring eval --repeat N` 은 같은 설정으로 N번 처리하고 회차마다 run_label 을 남긴다
(예: v2-rep-20261201T2010-r1). 보통 실행(run)은 NULL.
"""
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE llm_runs ADD COLUMN run_label TEXT")
    op.execute("CREATE INDEX idx_llm_runs_run_label ON llm_runs (run_label) WHERE run_label IS NOT NULL")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_llm_runs_run_label")
    op.execute("ALTER TABLE llm_runs DROP COLUMN run_label")
