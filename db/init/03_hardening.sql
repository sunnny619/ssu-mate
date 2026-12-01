-- =====================================================================
-- 03. 경계 조건 보강
--   01_schema.sql, 02_projects_and_seed.sql 다음에 실행된다.
--   각 항목의 [T번호]는 경계 조건 테스트에서 실제로 통과돼 버린 사례.
-- =====================================================================

-- ---------------------------------------------------------------------
-- [T12] DB 시간대를 한국 시간으로
--   Docker 공식 postgres 이미지는 기본이 UTC라서, 한국 시간 12월 1일 새벽에도
--   now() 기준 "이번 달"이 11월로 계산된다. 월 단위 집계가 모두 영향받는다.
-- ---------------------------------------------------------------------
DO $$
BEGIN
    EXECUTE format('ALTER DATABASE %I SET timezone TO %L', current_database(), 'Asia/Seoul');
END $$;


-- ---------------------------------------------------------------------
-- [T9] 활동보고서는 소속 동아리가 반드시 있어야 한다
--      (연합회 대표자회의록처럼 특정 동아리 것이 아닌 문서는 org_id 없이 허용)
-- [T3] "월" 컬럼은 항상 1일로 저장 (월별 GROUP BY가 어긋나지 않게)
-- ---------------------------------------------------------------------
ALTER TABLE documents
    ADD CONSTRAINT documents_report_has_org
        CHECK (doc_type <> 'activity_report' OR org_id IS NOT NULL),
    ADD CONSTRAINT documents_report_month_first_day
        CHECK (report_month IS NULL OR extract(day FROM report_month) = 1);


-- ---------------------------------------------------------------------
-- [T10] 문서 버전 관리: 같은 원문 URL에서 "현재 버전"은 하나만
--   내용이 바뀌어 재수집되면 이전 행은 is_current = FALSE로 내린다.
--   조회·집계는 항상 is_current = TRUE 문서 기준 (아래 뷰 사용)
-- ---------------------------------------------------------------------
ALTER TABLE documents
    ADD COLUMN is_current    BOOLEAN NOT NULL DEFAULT TRUE,
    ADD COLUMN superseded_by BIGINT REFERENCES documents(id);

CREATE UNIQUE INDEX one_current_version_per_url
    ON documents (original_url)
    WHERE is_current AND original_url IS NOT NULL;


-- ---------------------------------------------------------------------
-- 추출 실패 추적: 실패 사유와 재시도 횟수, 처리 중 멈춘 작업 찾기
-- ---------------------------------------------------------------------
ALTER TABLE documents DROP CONSTRAINT documents_extraction_status_check;
ALTER TABLE documents
    ADD CONSTRAINT documents_extraction_status_check
        CHECK (extraction_status IN ('pending', 'processing', 'done', 'failed', 'skipped')),
    ADD COLUMN extraction_error       TEXT,          -- 마지막 실패 사유
    ADD COLUMN extraction_attempts    INT NOT NULL DEFAULT 0,
    ADD COLUMN processing_started_at  TIMESTAMPTZ,   -- 오래 'processing'이면 작업이 죽은 것
    ADD CONSTRAINT documents_failed_has_reason
        CHECK (extraction_status <> 'failed' OR extraction_error IS NOT NULL);


-- ---------------------------------------------------------------------
-- [T1] 활동의 동아리 = 그 활동이 나온 문서의 동아리
--   (document_id, org_id) 복합 외래키로 DB가 직접 보장한다.
-- ---------------------------------------------------------------------
ALTER TABLE documents ADD CONSTRAINT documents_id_org_unique UNIQUE (id, org_id);

ALTER TABLE activities DROP CONSTRAINT activities_document_id_fkey;
ALTER TABLE activities
    ADD CONSTRAINT activities_document_org_fkey
        FOREIGN KEY (document_id, org_id) REFERENCES documents (id, org_id)
        ON DELETE CASCADE;


-- ---------------------------------------------------------------------
-- [T2] 같은 문서를 다시 처리해도 활동이 중복되지 않게
--   문서 안에서의 순번(item_index)을 두고 (문서, 순번)을 유일하게.
--   재처리 시에는 해당 문서의 활동을 지우고 다시 넣는다 (한 트랜잭션).
-- ---------------------------------------------------------------------
ALTER TABLE activities
    ADD COLUMN source_page INT CHECK (source_page >= 1),   -- 원문 페이지 (출처 표시)
    ADD COLUMN item_index  INT NOT NULL DEFAULT 0 CHECK (item_index >= 0),
    ADD CONSTRAINT activities_document_item_unique UNIQUE (document_id, item_index);


-- ---------------------------------------------------------------------
-- [T3] 활동 월도 항상 1일, 말이 안 되는 과거 날짜 차단
-- ---------------------------------------------------------------------
ALTER TABLE activities
    ADD CONSTRAINT activities_month_first_day
        CHECK (extract(day FROM activity_month) = 1),
    ADD CONSTRAINT activities_month_sane
        CHECK (activity_month >= DATE '2015-01-01');   -- [확인 필요] 수집 대상 시작 시점


-- ---------------------------------------------------------------------
-- [T4] 역할은 정해진 단어만 (표기가 제각각이면 Q3 검색이 0건이 됨)
--   [확인 필요] 역할 목록
-- ---------------------------------------------------------------------
ALTER TABLE activities
    ADD CONSTRAINT activities_roles_vocab
        CHECK (roles IS NULL OR roles <@ ARRAY['기획', '디자인', '개발', '데이터', '마케팅', '운영']::TEXT[]);


-- ---------------------------------------------------------------------
-- [T7] 프로젝트 ↔ 활동: 같은 동아리끼리만 연결
--   프로젝트의 처음/마지막 등장 월은 저장하지 않고 활동 기록에서 계산한다.
--   (파생 값을 따로 저장하면 원본과 어긋난다)
-- ---------------------------------------------------------------------
ALTER TABLE club_projects
    DROP CONSTRAINT club_projects_check,
    DROP COLUMN first_seen_month,
    DROP COLUMN last_seen_month,
    ADD CONSTRAINT club_projects_id_org_unique UNIQUE (id, org_id);

ALTER TABLE activities DROP CONSTRAINT activities_project_id_fkey;
ALTER TABLE activities
    ADD CONSTRAINT activities_project_org_fkey
        FOREIGN KEY (project_id, org_id) REFERENCES club_projects (id, org_id)
        ON DELETE SET NULL (project_id);

-- 조회용 뷰: 현재 버전 문서의 활동만. 조회 도구는 activities 대신 이 뷰를 쓴다.
CREATE VIEW current_activities AS
SELECT a.*
FROM activities a
JOIN documents d ON d.id = a.document_id
WHERE d.is_current;

-- 프로젝트별 처음/마지막 등장 월 (현재 버전 문서 기준으로 계산)
CREATE VIEW club_project_spans AS
SELECT p.id,
       p.org_id,
       p.title,
       p.activity_type,
       p.status,
       min(a.activity_month)        AS first_seen_month,
       max(a.activity_month)        AS last_seen_month,
       count(a.id)                  AS record_count
FROM club_projects p
LEFT JOIN current_activities a ON a.project_id = p.id
GROUP BY p.id;


-- ---------------------------------------------------------------------
-- [T5] 약칭은 한 동아리만 가리키도록
-- ---------------------------------------------------------------------
ALTER TABLE organization_aliases
    ADD CONSTRAINT organization_aliases_alias_unique UNIQUE (alias);


-- ---------------------------------------------------------------------
-- [T6] 사업 데이터 상식 검사 + 같은 해 같은 이름의 여러 기수 허용
-- ---------------------------------------------------------------------
ALTER TABLE programs DROP CONSTRAINT programs_name_program_year_key;
ALTER TABLE programs
    ADD COLUMN cohort INT NOT NULL DEFAULT 1 CHECK (cohort >= 1),   -- 1기, 2기 …
    ADD CONSTRAINT programs_name_year_cohort_unique UNIQUE (name, program_year, cohort),
    ADD CONSTRAINT programs_period_order
        CHECK (started_on IS NULL OR ended_on IS NULL OR started_on <= ended_on),
    ADD CONSTRAINT programs_participants_nonneg
        CHECK ((planned_participants IS NULL OR planned_participants >= 0)
           AND (actual_participants  IS NULL OR actual_participants  >= 0)),
    ADD CONSTRAINT programs_satisfaction_in_scale
        CHECK (satisfaction_score IS NULL
               OR (satisfaction_scale > 0 AND satisfaction_score BETWEEN 0 AND satisfaction_scale));


-- ---------------------------------------------------------------------
-- 임베딩과 모델명은 함께 있거나 함께 없어야 한다
--   (모델이 다른 벡터가 섞이면 유사도 비교가 무의미해짐)
-- ---------------------------------------------------------------------
ALTER TABLE document_chunks
    ADD CONSTRAINT chunks_embedding_has_model
        CHECK ((embedding IS NULL) = (embedding_model IS NULL));



-- =====================================================================
-- 예시 쿼리 수정본 (01_schema.sql 하단 예시를 대체)
--   1) activities 대신 current_activities (옛 버전 문서의 활동 제외)
--   2) [T11] "최근 1년"이 13개월이 되던 문제 수정
--   3) 월별 보고서는 익월에 제출되므로, 아직 안 들어온 이번 달은 비교에서 제외
-- =====================================================================

-- Q1. 최근 12개월(이번 달 제외, 완료된 달 기준) AI 프로젝트 동아리
-- SELECT o.name, count(DISTINCT a.project_id) AS projects,
--        max(a.activity_month) AS last_active,
--        array_agg(DISTINCT a.document_id) AS source_docs
-- FROM current_activities a
-- JOIN organizations o    ON o.id = a.org_id
-- JOIN activity_topics at ON at.activity_id = a.id
-- JOIN topics t           ON t.id = at.topic_id
-- WHERE t.code = 'ai'
--   AND a.activity_type = 'project'
--   AND a.activity_month >= date_trunc('month', now())::date - interval '12 months'
--   AND a.activity_month <  date_trunc('month', now())::date
-- GROUP BY o.name
-- ORDER BY projects DESC;

-- Q2. 작년 대비: 올해 1월 ~ 지난달 vs 작년 같은 기간
--   증가율은 앱 코드에서 계산하되, 작년이 0건이면 나누지 말고 "신규"로 표시한다.
-- WITH ai AS (
--     SELECT a.activity_month, a.org_id, a.project_id
--     FROM current_activities a
--     JOIN activity_topics at ON at.activity_id = a.id
--     JOIN topics t           ON t.id = at.topic_id
--     WHERE t.code = 'ai'
-- ), bounds AS (
--     SELECT extract(month FROM date_trunc('month', now()) - interval '1 month')::int AS last_full_month
-- )
-- SELECT y.yr,
--        count(DISTINCT ai.project_id) AS projects,
--        count(DISTINCT ai.org_id)     AS clubs
-- FROM bounds b
-- CROSS JOIN (VALUES (extract(year FROM now())::int - 1),
--                    (extract(year FROM now())::int)) AS y(yr)
-- LEFT JOIN ai
--        ON extract(year  FROM ai.activity_month) = y.yr
--       AND extract(month FROM ai.activity_month) <= b.last_full_month
-- GROUP BY y.yr
-- ORDER BY y.yr;
--   주의: 1월에 실행하면 last_full_month가 12가 되어 "작년 전체 vs 재작년 전체"가 아니라
--         잘못된 비교가 된다. 1월에는 비교 연도를 한 해씩 당겨야 한다 (앱 코드에서 처리).