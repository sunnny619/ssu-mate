"""internal_docs: 내부 문서 파서가 뽑지만 담을 칸이 없던 것

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-01

- programs: 집행액·팀 수·기수 표기·만족도 응답자 수 (internal_doc 파서)
- survey_responses: 만족도 응답 1행 = 1행 (survey 파서). 자유 서술은 마스킹 후 값만.
- participant_stats: 학년별·단과대학별 참여 인원. 명단이 아니라 집계값만 저장한다.
- pain_points.survey_response_id: 애로사항이 나온 만족도 응답
"""
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def run_sql(sql: str) -> None:
    """psycopg 연결에서 SQL 을 그대로 실행 (0001_baseline.run_sql 과 같은 이유)."""
    op.get_bind().connection.driver_connection.execute(sql)


UPGRADE = r"""
-- ---------------------------------------------------------------------
-- 1. programs: 결과보고서에서 읽는 값
-- ---------------------------------------------------------------------
ALTER TABLE programs
    ADD COLUMN spent_krw                BIGINT,   -- 집행액
    ADD COLUMN team_count               INT,      -- 참여 팀 수
    ADD COLUMN cohort_label             TEXT,     -- 제목의 기수 표기 원문 ('2기', '제3기')
    ADD COLUMN satisfaction_respondents INT,      -- 만족도 응답자 수 (satisfaction_score 의 표본 수)
    ADD CONSTRAINT programs_spent_nonneg
        CHECK (spent_krw IS NULL OR spent_krw >= 0),
    ADD CONSTRAINT programs_spent_within_budget
        CHECK (spent_krw IS NULL OR budget_krw IS NULL OR spent_krw <= budget_krw),
    ADD CONSTRAINT programs_team_count_nonneg
        CHECK (team_count IS NULL OR team_count >= 0),
    ADD CONSTRAINT programs_satisfaction_respondents_nonneg
        CHECK (satisfaction_respondents IS NULL OR satisfaction_respondents >= 0);


-- ---------------------------------------------------------------------
-- 2. 만족도 응답: 파일의 응답 1행 = 1행
--    이름·학번·연락처 열은 파서가 버린다. free_texts 는 마스킹 후 텍스트만.
--    한 파일에 여러 사업 응답이 섞이면 group_key 로 나누고 program_id 를 각각 붙인다.
-- ---------------------------------------------------------------------
CREATE TABLE survey_responses (
    id           BIGSERIAL PRIMARY KEY,
    document_id  BIGINT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    program_id   BIGINT REFERENCES programs(id) ON DELETE SET NULL,   -- 사업을 아직 못 정했으면 NULL
    row_no       INT    NOT NULL CHECK (row_no >= 1),   -- 원본 행 번호 (출처 표시)
    response_id  TEXT,                                  -- 파일의 응답 ID (없으면 'row{행}')
    group_key    TEXT,                                  -- 파일 안 사업 구분 열 값
    scores       JSONB  NOT NULL DEFAULT '{}'::jsonb
                 CHECK (jsonb_typeof(scores) = 'object'),       -- {문항: 점수}
    free_texts   JSONB  NOT NULL DEFAULT '{}'::jsonb
                 CHECK (jsonb_typeof(free_texts) = 'object'),   -- {문항: 서술 (마스킹 후)}
    CONSTRAINT survey_responses_document_row_unique UNIQUE (document_id, row_no)
);
CREATE INDEX idx_survey_responses_program ON survey_responses (program_id);


-- ---------------------------------------------------------------------
-- 3. 참여자 분포: 결과보고서의 학년별·단과대학별 인원 표 (집계값만)
-- ---------------------------------------------------------------------
CREATE TABLE participant_stats (
    program_id  BIGINT NOT NULL REFERENCES programs(id)  ON DELETE CASCADE,
    document_id BIGINT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,   -- 근거 문서
    dimension   TEXT   NOT NULL CHECK (dimension IN ('grade', 'college')),
    label       TEXT   NOT NULL,                        -- '1학년', 'IT대학' (표의 표기 그대로)
    count       INT    NOT NULL CHECK (count >= 0),
    PRIMARY KEY (program_id, dimension, label)
);


-- ---------------------------------------------------------------------
-- 4. 애로사항 ← 만족도 응답 (meeting_id 처럼, 응답에서 나왔으면 문서도 있어야 한다)
-- ---------------------------------------------------------------------
ALTER TABLE pain_points
    ADD COLUMN survey_response_id BIGINT REFERENCES survey_responses(id) ON DELETE CASCADE,
    ADD CONSTRAINT pain_points_survey_response_has_document
        CHECK (survey_response_id IS NULL OR document_id IS NOT NULL);
CREATE INDEX idx_pain_points_survey_response ON pain_points (survey_response_id);
"""

DOWNGRADE = r"""
DROP INDEX IF EXISTS idx_pain_points_survey_response;
ALTER TABLE pain_points
    DROP CONSTRAINT IF EXISTS pain_points_survey_response_has_document,
    DROP COLUMN IF EXISTS survey_response_id;

DROP TABLE IF EXISTS participant_stats;
DROP TABLE IF EXISTS survey_responses;

ALTER TABLE programs
    DROP CONSTRAINT IF EXISTS programs_satisfaction_respondents_nonneg,
    DROP CONSTRAINT IF EXISTS programs_team_count_nonneg,
    DROP CONSTRAINT IF EXISTS programs_spent_within_budget,
    DROP CONSTRAINT IF EXISTS programs_spent_nonneg,
    DROP COLUMN IF EXISTS satisfaction_respondents,
    DROP COLUMN IF EXISTS cohort_label,
    DROP COLUMN IF EXISTS team_count,
    DROP COLUMN IF EXISTS spent_krw;
"""


def upgrade() -> None:
    run_sql(UPGRADE)


def downgrade() -> None:
    run_sql(DOWNGRADE)
