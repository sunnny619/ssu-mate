-- =====================================================================
-- 04_align_real_docs.sql
-- 실제 연합회 문서 구조(파서 출력)에 스키마를 맞춘다. 01 → 02 → 03 다음에 실행.
--
-- 실제 문서에서 확인한 것
--   · 활동보고서: PDF 1개 = 활동 여러 건, 1페이지 = 활동 1건.
--     칸은 일시 / 소속(동아리명·대표자) / 활동장소 / 참여인원 / 활동내용 / 자료첨부 뿐.
--     활동명·활동구분·결과물·보고 월 칸은 없다 → LLM이 본문에서 채우거나 계산한다.
--   · 회의록: 동아리 자체 정기회의 ("'동아리명' 제N차 회의록"), 활동보고서에 첨부.
--     제목의 동아리명이 양식 그대로인 경우가 있어 동아리는 업로드 맥락으로 정한다.
--     안건은 보고안건 / 단위보고 / 논의안건 / 기타안건 + 일정공유.
-- =====================================================================

BEGIN;

-- ---------------------------------------------------------------------
-- 1. 동아리 문서는 반드시 동아리가 있다 (03의 완화를 되돌림)
--    회의록도 동아리 단위라는 것을 실제 파일로 확인했다.
--    문서 안의 동아리명과 업로드 맥락 중 어디서 정했는지 남겨 검수에 쓴다.
-- ---------------------------------------------------------------------
ALTER TABLE documents DROP CONSTRAINT IF EXISTS documents_report_has_org;
ALTER TABLE documents DROP CONSTRAINT IF EXISTS documents_club_has_org;
ALTER TABLE documents
    ADD COLUMN org_name_raw    TEXT,   -- 문서에 적힌 동아리명 (양식 그대로면 NULL)
    ADD COLUMN org_resolved_by TEXT
        CHECK (org_resolved_by IN ('document', 'upload_context', 'manual')),
    ADD CONSTRAINT documents_club_has_org
        CHECK (source <> 'club_union' OR org_id IS NOT NULL),
    ADD CONSTRAINT documents_org_has_resolution
        CHECK (org_id IS NULL OR org_resolved_by IS NOT NULL);


-- ---------------------------------------------------------------------
-- 2. 활동 = 활동보고서 1페이지. 파서가 채우는 칸과 LLM이 채우는 칸을 나눈다.
--    파싱만 끝난 상태(LLM 전)도 저장할 수 있어야 재처리가 쉽다.
-- ---------------------------------------------------------------------
ALTER TABLE activities
    ADD COLUMN activity_date     DATE,
    ADD COLUMN activity_end_date DATE,
    ADD COLUMN location          TEXT,          -- '미래관 201호(PM)' 같은 줄에서 역할을 읽을 수 있다
    ADD COLUMN participant_raw   TEXT,          -- '10여 명', '-' 같은 원문
    ADD COLUMN body              TEXT,          -- 활동 내용 (개인정보 마스킹 후)
    ADD COLUMN structured_at     TIMESTAMPTZ;   -- LLM 구조화를 마친 시각

-- 파서 칸: 필수
ALTER TABLE activities
    ALTER COLUMN activity_date SET NOT NULL,
    ALTER COLUMN body          SET NOT NULL,
    ALTER COLUMN source_page   SET NOT NULL;

-- LLM 칸: 구조화 전에는 비어 있다
ALTER TABLE activities
    ALTER COLUMN activity_type    DROP NOT NULL,
    ALTER COLUMN title            DROP NOT NULL,
    ALTER COLUMN evidence_quote   DROP NOT NULL,
    ALTER COLUMN extraction_model DROP NOT NULL,
    ALTER COLUMN prompt_version   DROP NOT NULL,
    ALTER COLUMN extracted_at     DROP NOT NULL,
    ALTER COLUMN extracted_at     DROP DEFAULT;

ALTER TABLE activities
    -- LLM 칸은 한꺼번에 채워지거나 한꺼번에 비어 있다
    ADD CONSTRAINT activities_structured_all_or_none CHECK (
        (structured_at IS NULL AND activity_type IS NULL AND title IS NULL
         AND evidence_quote IS NULL AND extraction_model IS NULL
         AND prompt_version IS NULL AND extracted_at IS NULL)
        OR
        (structured_at IS NOT NULL AND activity_type IS NOT NULL AND title IS NOT NULL
         AND evidence_quote IS NOT NULL AND extraction_model IS NOT NULL
         AND prompt_version IS NOT NULL AND extracted_at IS NOT NULL)),
    -- 근거 문장은 본문에 실제로 있어야 한다 (지어낸 인용 차단).
    -- PDF는 셀 너비에서 문장을 줄바꿈하므로 공백·줄바꿈을 빼고 비교한다.
    ADD CONSTRAINT activities_quote_in_body
        CHECK (evidence_quote IS NULL
               OR strpos(regexp_replace(body, '\s+', '', 'g'),
                         regexp_replace(evidence_quote, '\s+', '', 'g')) > 0),
    ADD CONSTRAINT activities_date_order
        CHECK (activity_end_date IS NULL OR activity_end_date >= activity_date),
    -- 월 집계 칸은 일시에서 나온다 (따로 놀지 않게)
    ADD CONSTRAINT activities_month_from_date
        CHECK (activity_month = date_trunc('month', activity_date::timestamp)::date),
    ADD CONSTRAINT activities_participant_nonneg
        CHECK (participant_count IS NULL OR participant_count >= 0);


-- ---------------------------------------------------------------------
-- 3. 회의록 1건 = meetings 1행. 이름(작성자·참석자)은 저장하지 않고 인원 수만.
-- ---------------------------------------------------------------------
CREATE TABLE meetings (
    id                BIGSERIAL PRIMARY KEY,
    document_id       BIGINT  NOT NULL UNIQUE,
    org_id            BIGINT  NOT NULL,
    meeting_date      DATE    NOT NULL,
    meeting_month     DATE    GENERATED ALWAYS AS (date_trunc('month', meeting_date::timestamp)::date) STORED,
    session_no        INT     CHECK (session_no >= 1),          -- 제N차
    location          TEXT,
    attendee_count    INT     NOT NULL CHECK (attendee_count >= 0),
    agenda_report     TEXT,   -- 1. 보고안건
    agenda_unit       TEXT,   -- 2. 단위보고
    agenda_discussion TEXT,   -- 3. 논의안건  (애로사항·창업 신호가 주로 나오는 곳)
    agenda_other      TEXT,   -- 4. 기타안건
    schedule_body     TEXT,   -- 일정공유
    FOREIGN KEY (document_id, org_id) REFERENCES documents (id, org_id) ON DELETE CASCADE,
    CHECK (num_nonnulls(agenda_report, agenda_unit, agenda_discussion, agenda_other) >= 1)
);
CREATE INDEX idx_meetings_org_month ON meetings (org_id, meeting_month);


-- ---------------------------------------------------------------------
-- 4. 담당자 메모 (설계안 4절) — 연합회 회의에서 들은 이야기 등 기록 없는 경로의 정보
-- ---------------------------------------------------------------------
CREATE TABLE staff_notes (
    id           BIGSERIAL PRIMARY KEY,
    noted_on     DATE        NOT NULL,
    source_type  TEXT        NOT NULL,   -- 교수, 창업기업, 학생 상담, 타 부서, 동아리연합회 회의 …
    content      TEXT        NOT NULL,
    org_id       BIGINT      REFERENCES organizations(id),   -- 특정 동아리 이야기일 때만
    access       access_level NOT NULL DEFAULT 'internal',
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);


-- ---------------------------------------------------------------------
-- 5. 창업 신호 — 활동 페이지 또는 회의록에서 나온다 (설계안의 activity_signals를 이 이름으로)
-- ---------------------------------------------------------------------
CREATE TABLE startup_signals (
    id               BIGSERIAL PRIMARY KEY,
    org_id           BIGINT NOT NULL REFERENCES organizations(id),
    activity_id      BIGINT REFERENCES activities(id) ON DELETE CASCADE,
    meeting_id       BIGINT REFERENCES meetings(id)   ON DELETE CASCADE,
    signal_type      TEXT   NOT NULL CHECK (signal_type IN
                         ('launch', 'real_users', 'revenue_model', 'startup_competition', 'business_entity')),
    signal_month     DATE   NOT NULL CHECK (extract(day FROM signal_month) = 1),
    evidence_quote   TEXT   NOT NULL,
    extraction_model TEXT   NOT NULL,
    prompt_version   TEXT   NOT NULL,
    review_status    TEXT   NOT NULL DEFAULT 'auto'
                     CHECK (review_status IN ('auto', 'verified', 'corrected', 'rejected')),
    CHECK (num_nonnulls(activity_id, meeting_id) = 1)
);
CREATE INDEX idx_signals_org ON startup_signals (org_id, signal_month);


-- ---------------------------------------------------------------------
-- 6. 애로사항·요청 — 회의록, 만족도 응답, 담당자 메모에서 나온다
-- ---------------------------------------------------------------------
CREATE TABLE pain_points (
    id               BIGSERIAL PRIMARY KEY,
    document_id      BIGINT REFERENCES documents(id)   ON DELETE CASCADE,  -- 회의록·만족도 파일
    meeting_id       BIGINT REFERENCES meetings(id)    ON DELETE CASCADE,
    staff_note_id    BIGINT REFERENCES staff_notes(id) ON DELETE CASCADE,
    source_ref       TEXT,                 -- 만족도 응답 ID 등 문서 안 위치
    org_id           BIGINT REFERENCES organizations(id),   -- 특정 동아리일 때만
    program_id       BIGINT REFERENCES programs(id),        -- 사업 만족도 응답일 때
    category         TEXT   NOT NULL CHECK (category IN
                         ('people', 'space', 'funding', 'mentoring', 'tech', 'promotion', 'admin', 'other')),
    mentioned_month  DATE   NOT NULL CHECK (extract(day FROM mentioned_month) = 1),
    quote            TEXT   NOT NULL,
    extraction_model TEXT   NOT NULL,
    prompt_version   TEXT   NOT NULL,
    review_status    TEXT   NOT NULL DEFAULT 'auto'
                     CHECK (review_status IN ('auto', 'verified', 'corrected', 'rejected')),
    CHECK (num_nonnulls(document_id, staff_note_id) = 1),
    CHECK (meeting_id IS NULL OR document_id IS NOT NULL)
);
CREATE INDEX idx_pain_points_cat_month ON pain_points (category, mentioned_month);


-- ---------------------------------------------------------------------
-- 7. 뷰 다시 만들기 (activities에 칸이 늘어 a.* 를 다시 펼쳐야 함)
--    집계는 구조화가 끝난 활동만 센다.
-- ---------------------------------------------------------------------
DROP VIEW club_project_spans;
DROP VIEW current_activities;

CREATE VIEW current_activities AS
SELECT a.*
FROM activities a
JOIN documents d ON d.id = a.document_id
WHERE d.is_current;

CREATE VIEW club_project_spans AS
SELECT p.id,
       p.org_id,
       p.title,
       p.activity_type,
       p.status,
       min(a.activity_month) AS first_seen_month,
       max(a.activity_month) AS last_seen_month,
       count(a.id)           AS record_count
FROM club_projects p
LEFT JOIN current_activities a ON a.project_id = p.id
GROUP BY p.id;

CREATE VIEW current_meetings AS
SELECT m.*
FROM meetings m
JOIN documents d ON d.id = m.document_id
WHERE d.is_current;

-- 주의: 실제 보고서는 같은 스터디를 회차마다 1페이지씩 낸다 ("파트별 2주차 세션", "3주차 세션").
--       "활동 수"를 페이지 수로 세면 스터디를 많이 한 동아리가 부풀려진다.
--       수요 집계는 count(DISTINCT project_id) 또는 count(DISTINCT (org_id, activity_month)) 로 센다.

COMMIT;