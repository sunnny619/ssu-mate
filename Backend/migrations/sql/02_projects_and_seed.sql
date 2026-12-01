-- =====================================================================
-- 02. 프로젝트 층 추가 + 분류 목록 초기값
--   01_schema.sql 다음에 실행된다 (파일 이름 순서).
-- =====================================================================

-- ---------------------------------------------------------------------
-- 프로젝트: 여러 달 보고서에 반복 등장하는 같은 활동을 하나로 묶는다.
--   "AI 프로젝트가 몇 개?"는 activities가 아니라 여기서 센다.
--   (activities는 '어느 달 보고서에 등장한 기록' 단위라서 중복이 생김)
-- ---------------------------------------------------------------------
CREATE TABLE club_projects (
    id                BIGSERIAL PRIMARY KEY,
    org_id            BIGINT      NOT NULL REFERENCES organizations(id),
    title             TEXT        NOT NULL,      -- 대표 제목 (예: "교내 중고거래 앱")
    activity_type     TEXT        NOT NULL REFERENCES activity_types(code),
    first_seen_month  DATE        NOT NULL,      -- 처음 등장한 달 (지속성 판단)
    last_seen_month   DATE        NOT NULL,      -- 마지막 등장한 달
    status            TEXT        NOT NULL DEFAULT 'ongoing'
                      CHECK (status IN ('ongoing', 'completed', 'unknown')),
    review_status     TEXT        NOT NULL DEFAULT 'auto'
                      CHECK (review_status IN ('auto', 'verified', 'corrected')),
                      -- 같은 프로젝트로 묶은 판단을 관리자가 확인했는지
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (first_seen_month <= last_seen_month)
);

CREATE INDEX idx_club_projects_org ON club_projects (org_id);

CREATE TABLE club_project_topics (
    project_id BIGINT NOT NULL REFERENCES club_projects(id) ON DELETE CASCADE,
    topic_id   INT    NOT NULL REFERENCES topics(id),
    PRIMARY KEY (project_id, topic_id)
);

-- 월별 활동 기록 → 프로젝트 연결 (일회성 행사 등은 NULL 가능)
ALTER TABLE activities
    ADD COLUMN project_id BIGINT REFERENCES club_projects(id) ON DELETE SET NULL;

CREATE INDEX idx_activities_project ON activities (project_id);


-- ---------------------------------------------------------------------
-- 분류 목록 초기값  [확인 필요] 창업지원단과 합의 후 수정
--   description은 LLM 추출 프롬프트에 그대로 들어가는 분류 기준이다.
--   기준이 모호하면 추출 결과도 흔들리므로, 경계 사례를 구체적으로 적는다.
-- ---------------------------------------------------------------------
INSERT INTO topics (code, name, description) VALUES
 ('ai',          'AI·데이터',   '머신러닝, 딥러닝, LLM, 데이터 분석·시각화를 주제로 하거나 핵심 기능으로 쓰는 활동. 단순히 AI 도구(ChatGPT 등)로 자료를 찾은 것은 제외'),
 ('web_app',     '웹·앱 개발',  '웹사이트, 모바일 앱, 서비스를 실제로 만들거나 배포하는 활동. 기획만 하고 구현하지 않은 경우는 제외'),
 ('design',      '디자인',      'UI/UX, 그래픽, 영상, 브랜딩 디자인 활동'),
 ('startup',     '창업',        '창업 아이템 발굴, 사업계획서 작성, 창업 경진대회·해커톤 참가, 실제 사업자 운영'),
 ('hardware',    '하드웨어·IoT', '로봇, 임베디드, 아두이노, 드론 등 하드웨어 제작'),
 ('security',    '보안',        '정보보안, 해킹 방어 대회(CTF), 보안 스터디'),
 ('academic_etc','기타 학술',   '위 분야에 속하지 않는 학술·연구 활동'),
 ('non_tech',    '비기술',      '공연, 봉사, 체육, 종교, 친목 등 기술과 무관한 활동');

INSERT INTO activity_types (code, name, description) VALUES
 ('project',     '프로젝트',     '결과물(서비스, 작품, 보고서 등)을 만드는 것이 목표인 여러 회차의 팀 활동'),
 ('study',       '스터디',       '함께 학습하는 것이 목표인 정기 모임. 결과물이 없거나 부수적인 경우'),
 ('event',       '행사',         '동아리가 주최하거나 운영한 일회성 행사, 세미나, 특강, 전시'),
 ('competition', '대회 참가',    '외부·교내 대회, 공모전, 해커톤 참가'),
 ('meeting',     '정기 회의',    '운영·행정 목적의 회의 (활동 내용이 아닌 동아리 운영)'),
 ('other',       '기타',         '위 유형에 해당하지 않는 활동');