-- =====================================================================
-- SSU MATE 데이터베이스 스키마 초안 (PostgreSQL 15+ / pgvector)
--
-- 설계 원칙
--   1) 원문(documents)  : 모든 답변의 출처. 다른 모든 데이터는 여기로 연결된다.
--   2) 청크(document_chunks) : RAG 검색용 (의미 검색 + 키워드 검색)
--   3) 구조화 데이터(activities, programs) : SQL 조회·집계용.
--      "몇 개", "증가했나", "최근 1년" 같은 질문은 반드시 여기서 SQL로 계산한다.
--      LLM이 숫자를 세게 하지 않는다.
--   4) 분류 체계(topics, activity_types) : 자유 텍스트가 아닌 정해진 목록.
--      '웹 서비스 제작', '앱 개발'이 같은 코드로 묶여야 집계가 맞는다.
--
-- [확인 필요] 표시는 창업지원단·동아리연합회와 합의해야 하는 항목.
-- =====================================================================

CREATE EXTENSION IF NOT EXISTS vector;     -- pgvector (임베딩 저장·검색)

-- ---------------------------------------------------------------------
-- 0. 공통 코드: 접근 등급
--    검색 단계에서 사용자 권한으로 필터링하기 위해 처음부터 둔다.
--    (부서-부서 확장 시 필수)  [확인 필요] 등급 구분 기준
-- ---------------------------------------------------------------------
CREATE TYPE access_level AS ENUM ('public', 'internal', 'restricted');


-- ---------------------------------------------------------------------
-- 1. 조직: 동아리와 교내 부서를 한 테이블로 관리
-- ---------------------------------------------------------------------
CREATE TABLE organizations (
    id              BIGSERIAL PRIMARY KEY,
    name            TEXT        NOT NULL,                 -- 공식 명칭
    org_type        TEXT        NOT NULL
                    CHECK (org_type IN ('club', 'department')),
    division        TEXT,                                 -- 동아리 분과 (학술, 공연, 봉사…) [확인 필요]
    description     TEXT,
    is_active       BOOLEAN     NOT NULL DEFAULT TRUE,    -- 해체·휴면 동아리 구분
    registered_on   DATE,                                 -- 중앙동아리 등록일
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (name, org_type)
);

-- 약칭·옛 이름: "멋사", 개명 전 이름으로 물어도 찾을 수 있게
CREATE TABLE organization_aliases (
    org_id          BIGINT NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    alias           TEXT   NOT NULL,
    PRIMARY KEY (org_id, alias)
);


-- ---------------------------------------------------------------------
-- 2. 원문 문서: 동아리 활동보고서·회의록 + 창업지원단 사업자료
--    모든 답변의 출처는 결국 이 테이블의 한 행이다.
-- ---------------------------------------------------------------------
CREATE TABLE documents (
    id                BIGSERIAL PRIMARY KEY,
    source            TEXT        NOT NULL
                      CHECK (source IN ('club_union', 'startup_center')),
    org_id            BIGINT      REFERENCES organizations(id),   -- 작성 조직
    doc_type          TEXT        NOT NULL
                      CHECK (doc_type IN (
                          'activity_report',   -- 동아리 월별 활동보고서
                          'meeting_minutes',   -- 동아리 회의록
                          'business_plan',     -- 사업계획서
                          'operation_plan',    -- 운영안
                          'result_report',     -- 결과보고서
                          'survey_result'      -- 만족도조사
                      )),
    title             TEXT        NOT NULL,
    report_month      DATE,                 -- 보고 대상 월 (해당 월 1일로 저장). 동아리 문서 필수
    submitted_at      TIMESTAMPTZ,          -- 게시·제출 시각
    original_url      TEXT,                 -- 게시판 원문 링크 (출처 표시용)
    file_path         TEXT,                 -- 저장된 원본 파일 위치
    content_hash      TEXT        NOT NULL UNIQUE,   -- 같은 문서 중복 수집 방지
    raw_text          TEXT,                 -- 파싱 결과 (개인정보 마스킹 후)
    pii_masked        BOOLEAN     NOT NULL DEFAULT FALSE,   -- 마스킹 전에는 LLM으로 보내지 않는다
    access            access_level NOT NULL DEFAULT 'internal',
    parser_version    TEXT,                 -- 파서를 바꿨을 때 재처리 대상 찾기용
    extraction_status TEXT        NOT NULL DEFAULT 'pending'
                      CHECK (extraction_status IN ('pending', 'done', 'failed', 'skipped')),
    collected_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (source <> 'club_union' OR report_month IS NOT NULL)
);

CREATE INDEX idx_documents_org_month ON documents (org_id, report_month);
CREATE INDEX idx_documents_type      ON documents (source, doc_type);


-- ---------------------------------------------------------------------
-- 3. 청크: RAG 검색용 (4장)
--    의미 검색(embedding) + 키워드 검색(search_tokens)을 함께 지원 → 하이브리드
-- ---------------------------------------------------------------------
CREATE TABLE document_chunks (
    id              BIGSERIAL PRIMARY KEY,
    document_id     BIGINT      NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    chunk_index     INT         NOT NULL,
    section_path    TEXT,                   -- "2026년 5월 활동보고서 > 프로젝트 진행" 같은 제목 경로
    content         TEXT        NOT NULL,
    -- 한국어는 PostgreSQL 기본 전문검색이 조사를 처리하지 못하므로
    -- 앱에서 형태소 분석기(Kiwi 등)로 토큰화한 결과를 공백으로 이어 저장한다.
    search_tokens   TEXT,
    search_tsv      TSVECTOR GENERATED ALWAYS AS
                    (to_tsvector('simple', coalesce(search_tokens, ''))) STORED,
    embedding       VECTOR(768),            -- 차원은 사용하는 임베딩 모델에 맞출 것
    embedding_model TEXT,                   -- 모델을 바꾸면 전체 재임베딩 대상 식별
    UNIQUE (document_id, chunk_index)
);

CREATE INDEX idx_chunks_embedding ON document_chunks
    USING hnsw (embedding vector_cosine_ops);          -- 근사 최근접 이웃(ANN) 검색
CREATE INDEX idx_chunks_tsv ON document_chunks USING gin (search_tsv);


-- ---------------------------------------------------------------------
-- 4. 분류 체계 (통제된 어휘)
--    LLM 추출 시 이 목록 안에서만 고르게 한다 (2-6 구조화 출력의 Literal).
-- ---------------------------------------------------------------------

-- 활동 분야: AI, 웹/앱, 디자인, 창업 … (계층 가능)  [확인 필요] 최종 목록
CREATE TABLE topics (
    id          SERIAL PRIMARY KEY,
    code        TEXT NOT NULL UNIQUE,       -- 'ai', 'web_app', 'design', 'startup' …
    name        TEXT NOT NULL,              -- 화면 표시용 한글명
    parent_id   INT  REFERENCES topics(id),
    description TEXT                        -- 추출 프롬프트에 넣을 분류 기준 설명
);

-- 활동 유형: 프로젝트, 스터디, 행사, 대회 참가 …  [확인 필요] 최종 목록
CREATE TABLE activity_types (
    code        TEXT PRIMARY KEY,           -- 'project', 'study', 'event', 'competition', 'seminar', 'other'
    name        TEXT NOT NULL,
    description TEXT
);


-- ---------------------------------------------------------------------
-- 5. 동아리 활동 (구조화 추출 결과)
--    활동보고서 1건에서 여러 활동이 나올 수 있으므로 문서와 1:N.
--    "최근 1년 AI 프로젝트", "작년 대비 증가" 같은 질문은 이 테이블을 SQL로 집계한다.
-- ---------------------------------------------------------------------
CREATE TABLE activities (
    id                 BIGSERIAL PRIMARY KEY,
    document_id        BIGINT      NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    org_id             BIGINT      NOT NULL REFERENCES organizations(id),
    activity_month     DATE        NOT NULL,   -- 활동 시점(월 단위). 보통 문서의 report_month
    activity_type      TEXT        NOT NULL REFERENCES activity_types(code),
    title              TEXT        NOT NULL,   -- "교내 중고거래 앱 개발"
    summary            TEXT,
    deliverable        TEXT,                   -- 결과물 형태: 웹, 앱, 논문, 공연 … (있을 때만)
    roles              TEXT[],                 -- 참여 역할: {'기획','디자인','개발'}
    participant_count  INT CHECK (participant_count >= 0),
                                               -- 문서에 숫자가 없으면 NULL. LLM이 추정해서 채우지 않는다.
    is_ongoing         BOOLEAN,                -- 진행 중 여부 (지속성 판단용)
    evidence_quote     TEXT        NOT NULL,   -- 추출 근거가 된 원문 문장 (출처 100% 목표)
    extraction_model   TEXT        NOT NULL,   -- 어떤 모델·프롬프트 버전으로 뽑았는지
    prompt_version     TEXT        NOT NULL,
    review_status      TEXT        NOT NULL DEFAULT 'auto'
                       CHECK (review_status IN ('auto', 'verified', 'corrected')),
                                               -- 사람이 검수한 행 = 추출 정확도 평가셋
    extracted_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX idx_activities_org_month ON activities (org_id, activity_month);
CREATE INDEX idx_activities_month     ON activities (activity_month);
CREATE INDEX idx_activities_roles     ON activities USING gin (roles);

-- 활동 ↔ 분야 (한 활동이 AI이면서 창업일 수 있음)
CREATE TABLE activity_topics (
    activity_id BIGINT NOT NULL REFERENCES activities(id) ON DELETE CASCADE,
    topic_id    INT    NOT NULL REFERENCES topics(id),
    PRIMARY KEY (activity_id, topic_id)
);


-- ---------------------------------------------------------------------
-- 6. 창업지원단 사업 (구조화 추출 결과)
--    "AI 관련해서 기존에 운영했던 사업이 있었어?", 예산·만족도 비교용
-- ---------------------------------------------------------------------
CREATE TABLE programs (
    id                  BIGSERIAL PRIMARY KEY,
    name                TEXT        NOT NULL,      -- "2025 유니톤"
    program_year        INT         NOT NULL,
    purpose             TEXT,
    target_audience     TEXT,
    started_on          DATE,
    ended_on            DATE,
    budget_krw          BIGINT CHECK (budget_krw >= 0),
    planned_participants INT,
    actual_participants  INT,
    satisfaction_score  NUMERIC(4,2),              -- [확인 필요] 만족도 척도 (5점? 100점?)
    satisfaction_scale  NUMERIC(5,2),              -- 척도 최대값을 함께 저장해 비교 가능하게
    improvements        TEXT,                      -- 결과보고서의 개선사항
    access              access_level NOT NULL DEFAULT 'internal',
    review_status       TEXT        NOT NULL DEFAULT 'auto'
                        CHECK (review_status IN ('auto', 'verified', 'corrected')),
    UNIQUE (name, program_year)
);

-- 사업 ↔ 문서 (계획서, 운영안, 결과보고서가 한 사업에 연결)
CREATE TABLE program_documents (
    program_id  BIGINT NOT NULL REFERENCES programs(id) ON DELETE CASCADE,
    document_id BIGINT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    PRIMARY KEY (program_id, document_id)
);

CREATE TABLE program_topics (
    program_id BIGINT NOT NULL REFERENCES programs(id) ON DELETE CASCADE,
    topic_id   INT    NOT NULL REFERENCES topics(id),
    PRIMARY KEY (program_id, topic_id)
);


-- =====================================================================
-- 7. PRD 예시 질문 → SQL 예시
--    에이전트의 "SQL 도구"는 자유 SQL 생성보다 아래 같은 정해진 쿼리를
--    파라미터만 바꿔 실행하는 함수로 시작하는 것이 안전하다 (6-6 최소 권한).
-- =====================================================================

-- Q1. "최근 1년 동안 AI 프로젝트를 수행한 동아리를 찾아줘"
--     → 동아리별 건수 + 근거 문서 ID를 함께 반환 (출처 표시)
-- SELECT o.name,
--        count(*)                       AS project_count,
--        max(a.activity_month)          AS last_active,
--        array_agg(DISTINCT a.document_id) AS source_docs
-- FROM activities a
-- JOIN organizations o    ON o.id = a.org_id
-- JOIN activity_topics at ON at.activity_id = a.id
-- JOIN topics t           ON t.id = at.topic_id
-- WHERE t.code = 'ai'
--   AND a.activity_type = 'project'
--   AND a.activity_month >= date_trunc('month', now()) - interval '12 months'
-- GROUP BY o.name
-- ORDER BY project_count DESC;

-- Q2. "AI 관련 학생 활동은 작년보다 증가하고 있어?"
--     → 올해 1월~이번 달 vs 작년 같은 기간. 기간을 맞춰야 공정한 비교가 된다.
--       (올해 11개월과 작년 12개월을 비교하면 실제보다 줄어든 것처럼 보임)
--       활동이 0건인 해도 0으로 나오도록 연도 목록을 먼저 만들고 LEFT JOIN.
--       증감률은 이 숫자로 코드가 계산한다.
-- WITH ai AS (
--     SELECT a.activity_month, a.org_id
--     FROM activities a
--     JOIN activity_topics at ON at.activity_id = a.id
--     JOIN topics t           ON t.id = at.topic_id
--     WHERE t.code = 'ai'
-- )
-- SELECT y.yr,
--        count(ai.org_id)          AS activities,
--        count(DISTINCT ai.org_id) AS clubs
-- FROM (VALUES (extract(year FROM now())::int - 1),
--              (extract(year FROM now())::int)) AS y(yr)
-- LEFT JOIN ai
--        ON extract(year  FROM ai.activity_month) = y.yr
--       AND extract(month FROM ai.activity_month) <= extract(month FROM now())
-- GROUP BY y.yr
-- ORDER BY y.yr;

-- Q3. "기획자, 디자이너, 개발자가 함께 프로젝트를 진행하는 학생 조직이 있어?"
--     → roles를 추출해 두었다면 의미 검색 없이도 SQL로 답할 수 있다.
--       추출이 안 된 표현은 RAG 검색으로 보완.
-- SELECT o.name, a.title, a.activity_month, a.document_id
-- FROM activities a
-- JOIN organizations o ON o.id = a.org_id
-- WHERE a.roles @> ARRAY['기획', '디자인', '개발']
-- ORDER BY a.activity_month DESC;

-- Q4. "AI 관련해서 창업지원단에서 기존에 운영했던 사업이 있었어?"
-- SELECT p.name, p.program_year, p.budget_krw, p.satisfaction_score,
--        p.satisfaction_scale, array_agg(pd.document_id) AS source_docs
-- FROM programs p
-- JOIN program_topics pt   ON pt.program_id = p.id
-- JOIN topics t            ON t.id = pt.topic_id
-- LEFT JOIN program_documents pd ON pd.program_id = p.id
-- WHERE t.code = 'ai'
-- GROUP BY p.id
-- ORDER BY p.program_year DESC;