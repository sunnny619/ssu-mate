# SSU MATE

창업지원단 담당자가 새 프로그램을 기획할 때 근거(동아리 활동, 내부 사업 자료, 외부 자료)를 모아
분석 리포트와 기획안 초안을 만들어 주는 사내 챗봇. 설계안: "SSU MATE 설계안 v2" (Claude 문서).

## 구조

```
Backend/
  parsers/          PDF·HWP·HWPX·DOCX·CSV·XLSX → { doc_type, records[], failures[] }
    activity_report.py   동아리 활동보고서 (1페이지 = 활동 1건)
    meeting_minutes.py   동아리 정기회의록 (1파일 = 회의 1건)
    internal_doc.py      창업지원단 결과보고서·운영계획서·사업계획서
    survey.py            만족도 응답
    loaders.py           형식별 읽기 → 문단/표 블록
  ingest/           파서 출력 → DB 적재 (LLM 없이, LLM 칸은 NULL). python -m ingest ...
  structuring/     LLM 구조화 (사실 -> 해석), 평가, 프로젝트 묶기 (python -m structuring run | eval | restore | group-projects ...)
  tools/            담당자용 분석: trend_overview, pain_point_stats, startup_watchlist (SQL 로만 계산), report (HTML 한 장)
                    club_profiles + export_clubs: 동아리 탐색 탭용 프로필을 Frontend/src/data/clubs.generated.json 으로 내보냄 (정적, 1단계)
  agent/            챗봇 에이전트 코어 (프레임워크 없이): tools(도구 레지스트리, 인자 검증, 출처 id), llm(Gemini JSON 출력, CHAT_MODEL, 생각 수준),
                    loop(계획 1회 + 답변 1회, 검색 강제, 도구 3회 제한, abstain), answer, check(출처, 숫자 검사), cache, runs(질문 여러 개)
  api/              챗봇 HTTP API (FastAPI): agent/ 를 감싸기만 함. uvicorn api.main:app --reload (Backend 에서). 설정은 .env 의 ALLOWED_ORIGINS, API_TOKEN
  reports/          python -m tools.report 가 만든 리포트 (Backend 에서 실행하면 Backend/reports/)
  migrations/       Alembic (versions/0001~, sql/ 는 0001_baseline 이 실행하는 01~04 사본)
  alembic.ini       접속 정보는 .env 의 DATABASE_URL (이 파일은 ASCII 만: Windows 가 cp949 로 읽음)
  tests/            pytest, tests/fixtures 는 가상 데이터. DB 테스트는 임시 DB 를 만들어 쓰고 지움
  samples/          실제 문서 (커밋 금지, .gitignore)
  storage/          업로드 원본 (커밋 금지, .gitignore)
db/init/            Alembic 이전 기록 (DB 에 자동 적용하지 않음)
data/fake/          가상 데이터 v2 + manifest.csv(업로드 맥락) + eval/labels.json(정답) + eval/expected_stats.json(기대 집계)
  generator/        생성기, dataset_check.py(파서 ↔ 정답 대조), check_pipeline.py
docker-compose.yml  PostgreSQL 16 + pgvector (서비스명 db, DB·유저 ssumate, 비밀번호는 .env 의 DB_PASSWORD)
```

## 원칙 (모든 작업에 적용)

1. **사실과 해석을 나눈다.** 파서가 읽은 값(일시·장소·인원·본문)과 LLM이 해석한 값(유형·분야·신호·애로사항)은
   다른 칸·테이블에 둔다. LLM 칸에는 모델명·프롬프트 버전·검수 상태를 함께 저장한다.
2. **숫자는 SQL이, 문장은 LLM이.** 집계·평균·건수는 코드와 SQL로 계산한다. LLM이 숫자를 만들지 않는다.
3. **모든 해석에는 원문 인용이 붙는다.** 인용은 본문에 실제로 있어야 한다 (DB CHECK가 확인함).
4. **정해진 목록만 저장한다.** 분야(topics), 활동 유형(activity_types), 역할, 창업 신호 5종, 애로사항 8종.
5. **개인정보.** 이름·학번·연락처는 저장하지 않는다 (회의 참석자는 인원 수만). 마스킹 전 텍스트는 LLM·임베딩에 보내지 않는다.
6. **실제 데이터.** 학교 보안 협의 전까지 개발·테스트는 data/fake 로만 한다. 실제 문서를 무료 API 키로 보내지 않는다.
7. **수요는 페이지 수로 세지 않는다.** 같은 스터디가 회차마다 1페이지씩 나온다. count(DISTINCT project_id) 등 활동 단위로 센다.

## 규칙

- 파서 반환 형식 `{ doc_type, records[], failures[] }` 를 바꾸지 않는다. 실패는 예외가 아니라 failures 로.
- 파서를 고치면 tests/ 에 재현 테스트를 먼저 추가한다. `pytest -q` 가 항상 통과해야 한다.
- 경로·접속 정보는 코드에 박지 않고 `.env` 에서 읽는다 (DATABASE_URL, DATA_DIR).
- 한글 특수문자(‘ ’ “ ” 등)는 소스에서 `\u2018` 같은 이스케이프로 쓴다 (복사 중 곧은 따옴표로 바뀐 사고가 있었음).
  `tests/test_source_hygiene.py` 가 parsers/, ingest/, structuring/ 의 문자열 리터럴을 검사한다 (주석, docstring 제외).
- 주석·커밋 메시지는 한국어. 커밋은 작은 단위로, `feat(ingest): ...` 형식.
- `samples/`, `storage/`, `.env` 는 절대 커밋하지 않는다. 커밋 전에 `git status` 로 확인한다.

## 명령

```bash
docker compose up -d                      # DB (빈 상태로 뜬다)
git config core.hooksPath .githooks       # 처음 한 번: 커밋 전에 pytest -m "not slow" 실행 (실패하면 커밋 막힘)
cd Backend && pip install -r requirements.txt pytest
python -m alembic upgrade head            # 스키마 만들기·올리기 (alembic 명령이 PATH 에 없을 수 있음)
python -m alembic downgrade -1            # 한 단계 되돌리기

# 테스트 (Backend 에서)
pytest -q -m "not slow"                   # 평소: 파서·마이그레이션·적재 (DB 필요)
pytest -q                                 # 전체: + data/fake 66개 문서 정답 대조 (slow)
SSU_MATE_SKIP_DB_TESTS=1 pytest -q        # DB 없이 (DB 테스트만 skip, 기본은 DB 없으면 실패)

# 파싱·대조
python -m parsers <파일>                   # 파일 하나 파싱 결과 보기
python ../data/fake/generator/check_pipeline.py . ../data/fake   # 가상 데이터 대조 (총 문제: 0, 알려진 문제는 따로 출력)

# 적재 (DATA_DIR 기준 상대경로로 file_path 저장)
python -m ingest seed-orgs ../data/fake/eval/labels.json           # 개발용 가상 동아리·별칭
python -m ingest files ../data/fake/club_union --manifest ../data/fake/manifest.csv
python -m ingest files <파일> --org 동아리명 --url <게시글 URL>       # manifest 없이 한 건
python -m ingest files <만족도.csv> --program "사업명:연도:기수"      # 응답을 사업에 연결
python -m ingest files <파일> --reprocess [--force] [--dry-run]     # 다시 넣기 (LLM·검수 결과 있으면 --force 필요)
python -m ingest staff-notes ../data/fake/startup_center/staff_notes.csv

# 구조화 결과 되돌리기 (API 호출 없음): llm_runs 에 남은 그 회차의 출력을 다시 씀. 리포트는 평가한 해석 버전 하나로만 만든다
python -m structuring restore --prompt-version v1 --run-label <llm_runs.run_label> [--dry-run]   # 대상별 prompt_version 분포도 출력
python -m structuring rescore --prompt-version v1 --run-label <r1> --run-label <r2> --run-label <r3> --labels 이름=<정답>   # 새 정답으로 다시 채점

# 담당자용 탐색, 발굴 리포트 (Backend 에서). 해석 버전이 섞여 있으면 정확도를 싣지 않는다. 가상 데이터에서는 정답과 다른 신호를 *_check.md 로 뺀다
python -m tools.report --out reports/explore_<날짜>.html [--no-labels]

# 챗봇 에이전트 (Backend 에서). 모델은 .env 의 CHAT_MODEL 만 쓴다 (없으면 GEMINI_MODEL 로 대체하지 않고 멈춤). 속도 제한(LLM_RPM)도 모델별로 따로 센다
python -m agent ask "질문" [--json] [--no-cache]   # 답변 + 출처 + 도구 호출 기록 + 토큰. 실제 API 테스트: RUN_LLM_TESTS=1 pytest -m slow tests/test_agent.py
python -m agent run-questions [--out 경로.json]   # 기본 질문 5개를 순서대로 실제 API 로. 429 가 나면 남은 질문은 건너뛰고 거기까지 저장 (agent/runs/)

# 동아리 탐색 탭 데이터 (Backend 에서). DB -> 정적 JSON, Frontend 의 CLUBS 가 이 파일을 읽는다. 바꾸면 Frontend 에서 npm run build 로 확인
python -m tools.export_clubs --out ../Frontend/src/data/clubs.generated.json
python -m structuring summarize-clubs [--dry-run] [--redo]   # aiSummary: 구조화 데이터만 입력, club_summaries 에 저장 (LLM 호출, 한도 주의)

# 프로젝트 묶기 (LLM 없이 규칙만, 같은 동아리 안에서 title 의 꼬리를 떼고 비교. 다시 실행해도 같은 결과)
python -m structuring group-projects [--dry-run]   # 정답 대비 지표와 검수 필요 목록도 출력
```
