"""llm_runs: LLM 호출 기록 + staff_notes.pii_masked

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-01

llm_runs: 대상 1건마다 1행 (어떤 프롬프트·모델로, 어떤 입력을 보내, 무엇을 받았고 통과했는지).
  - 같은 (target_table, target_id, prompt_version, input_hash) 가 ok 면 다시 부르지 않는다.
  - 여러 대상을 한 번에 보낸 호출은 같은 call_id 를 갖고, 토큰은 그 호출의 첫 행에만 적는다
    (SUM 이 이중으로 세지 않게). 비용: SELECT sum(input_tokens), sum(output_tokens) FROM llm_runs
  - model 은 응답이 알려 준 실제 모델 버전(model_version), 없으면 요청한 모델 ID.

staff_notes.pii_masked: LLM 에 보내기 전에 마스킹 여부를 확인하기 위한 칸.
  지금까지 staff_notes 에 쓴 것은 마스킹을 거치는 `ingest staff-notes` 뿐이라 기존 행은 true 로 채운다.
"""
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE llm_runs (
            id             BIGSERIAL PRIMARY KEY,
            call_id        UUID   NOT NULL,
            target_table   TEXT   NOT NULL
                           CHECK (target_table IN ('activities', 'meetings', 'survey_responses', 'staff_notes')),
            target_id      BIGINT NOT NULL,
            prompt_version TEXT   NOT NULL,
            model          TEXT   NOT NULL,
            input_hash     TEXT   NOT NULL,
            status         TEXT   NOT NULL CHECK (status IN ('ok', 'invalid', 'error')),
            error          TEXT,                       -- invalid: 검증 실패 내용, error: API 오류
            output         JSONB,                      -- 이 대상에 해당하는 LLM 출력 (검증 전 원본)
            attempts       INT    NOT NULL DEFAULT 1 CHECK (attempts >= 1),   -- 검증 실패 후 다시 요청했으면 2
            input_tokens   INT    CHECK (input_tokens >= 0),
            output_tokens  INT    CHECK (output_tokens >= 0),   -- 답변 + 생각(thinking) 토큰
            created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT llm_runs_failure_has_reason CHECK (status = 'ok' OR error IS NOT NULL)
        )
    """)
    op.execute("CREATE INDEX idx_llm_runs_target ON llm_runs (target_table, target_id, prompt_version, input_hash)")
    op.execute("CREATE INDEX idx_llm_runs_call ON llm_runs (call_id)")
    op.execute("ALTER TABLE staff_notes ADD COLUMN pii_masked BOOLEAN NOT NULL DEFAULT false")
    op.execute("UPDATE staff_notes SET pii_masked = true")


def downgrade() -> None:
    op.execute("ALTER TABLE staff_notes DROP COLUMN pii_masked")
    op.execute("DROP TABLE llm_runs")
