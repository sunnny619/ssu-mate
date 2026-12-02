# ssu-mate

## 챗봇 API 실행 (FastAPI)

```bash
docker compose up -d                       # DB
cd Backend && pip install -r requirements.txt
uvicorn api.main:app --reload              # http://127.0.0.1:8000  (문서: /docs)
```

.env 설정 (저장소 루트 또는 Backend):

| 변수 | 설명 |
|---|---|
| `CHAT_MODEL`, `GEMINI_API_KEY` | 챗봇 모델과 키 (없으면 /api/chat 이 502, /api/health 가 알려 줌) |
| `ALLOWED_ORIGINS` | CORS 허용 주소, 쉼표로 구분. 기본 `http://localhost:3000,https://ssu-mate.vercel.app` |
| `API_TOKEN` | 있으면 `X-SSU-MATE-TOKEN` 헤더를 검사 (/api/health 는 제외). 없으면 모두 통과하고 시작할 때 경고 |

```bash
curl -s localhost:8000/api/health
curl -s -X POST localhost:8000/api/chat -H "Content-Type: application/json" -H "X-SSU-MATE-TOKEN: $API_TOKEN"      -d '{"question": "요즘 관심이 늘어난 분야는?", "history": []}'
curl -s "localhost:8000/api/sources/trend:ai:change" -H "X-SSU-MATE-TOKEN: $API_TOKEN"
```

- `GET /api/stats` (읽기 전용, 토큰 검사는 같음): 동아리 수, 문서 수, 데이터 기간(월 범위), 창업지원단 자료 목록(파일명만), 최근 활동 브리핑, 추천 질문 4개.
  프론트의 홈과 마이페이지가 쓴다. 숫자는 모두 SQL 로 센다.
- 고정 질문(추천 질문 칩, 퀵카드)은 완성된 답변을 캐시한다: 키는 원문 질문 + 데이터 지문 + 모델 + 프롬프트 버전이라 같은 질문이면 LLM 을 부르지 않고(`usage.llm_calls: 0, cache_hit: true`),
  데이터가 바뀌면 새로 만든다. 저장 위치는 챗봇 캐시와 같다 (배포에서는 `/tmp`, 인스턴스마다 따로). 질문 목록은 `Backend/api/fixed.py` 한 곳에 있다.

오류는 `{"error": 코드, "message": 설명}`: 401 unauthorized, 422 invalid_request, 404 not_found, 500 db_error / internal,
502 llm_error, 503 daily_quota (하루 한도). DB 연결은 읽기 전용 풀이다.

## 배포 (Vercel + Supabase)

구성: 프론트(Next.js, `Frontend/`)는 기존 Vercel 프로젝트, 챗봇 API(FastAPI, `Backend/`)는 새 Vercel 프로젝트, DB 는 Supabase.
브라우저는 Next 서버만 부르고, Next 서버가 FastAPI 를 부른다 (주소와 토큰은 서버 환경변수에만).

### 1. Supabase (한 번만, 가상 데이터만)
- 확장: `vector` 는 `public` 스키마에 있어야 한다 (덤프가 `public.vector` 를 쓴다). 대시보드 Database > Extensions 에서 켜거나 `DROP EXTENSION vector; CREATE EXTENSION vector WITH SCHEMA public;`.
- 복원: 로컬 Docker 에서 `pg_dump -U ssumate -d ssumate --schema=public --no-owner --no-privileges` 로 덤프하고 (`.tmp/` 는 gitignore), `CREATE SCHEMA public;` 줄만 빼고 `psql --single-transaction -v ON_ERROR_STOP=1` 로 복원한다. 끝나면 덤프를 지운다.
  테이블별 행 수와 `alembic current` (0010) 가 로컬과 같은지 확인했다.
- 권한: Supabase 는 `public` 의 새 테이블에 `anon`, `authenticated` 기본 권한을 붙이므로 복원 뒤 반드시 회수한다
  (`REVOKE ALL ON ALL TABLES/SEQUENCES/FUNCTIONS IN SCHEMA public FROM anon, authenticated` + `ALTER DEFAULT PRIVILEGES FOR ROLE postgres [IN SCHEMA public] REVOKE ALL ...`).
  vector 확장 함수 118개의 EXECUTE 는 소유자(`supabase_admin`)가 부여한 것이라 `postgres` 로 회수되지 않고 PUBLIC 에도 열려 있다 (벡터 계산 함수일 뿐, 데이터 접근 권한 없음).
- API 전용 읽기 전용 역할 `ssu_mate_api`: LOGIN, 비슈퍼유저, `public` 의 USAGE 와 모든 테이블, 뷰 SELECT 만 (앞으로 만들 테이블에도 SELECT 기본 권한),
  `default_transaction_read_only=on`, `statement_timeout=20s`. 비밀번호는 `.env` 의 `SUPABASE_API_PASSWORD` 에만 있다.
- 접속: 배포에서는 **Transaction pooler (포트 6543)** + 사용자 `ssu_mate_api.<프로젝트 ref>`. 코드가 호스트로 알아보고
  `prepare_threshold=None`, `sslmode=require`, 풀 크기 2 로 연결한다 (`Backend/api/db.py`). 로컬 Docker 연결은 그대로.

### 2. Vercel 프로젝트 (FastAPI)
- 새 프로젝트를 만들고 같은 저장소를 연결, **Root Directory = `Backend`**. Framework Preset 은 FastAPI (자동 감지).
- 진입점은 `Backend/index.py` (`app` 을 가져옴). Python 3.12 (`.python-version`). 함수 최대 실행 시간은 `Backend/vercel.json` 의 `maxDuration` 120초 (Hobby 최대 300초).
- 의존성: `Backend/pyproject.toml` 과 `Backend/requirements-api.txt` 는 같은 최소 목록이다 (적재, 파서 패키지 제외, `tests/test_deploy.py` 가 일치를 확인).
  Vercel 이 두 파일 중 무엇을 우선하는지는 문서에 없다. 어느 쪽이든 배포는 된다 (`requirements.txt` 가 쓰이면 번들만 커진다).
- 환경변수 (Vercel > Settings > Environment Variables, 값은 여기에 적지 않는다):

| 이름 | 설명 |
|---|---|
| `DATABASE_URL` | Supabase Transaction pooler(6543) + `ssu_mate_api.<ref>` 접속 문자열 |
| `GEMINI_API_KEY` | LLM 키 |
| `CHAT_MODEL` | 챗봇 모델 ID |
| `LLM_RPM` | 분당 호출 수 제한 |
| `API_TOKEN` | 있으면 `X-SSU-MATE-TOKEN` 검사 (프론트의 `SSU_MATE_API_TOKEN` 과 같은 값) |
| `ALLOWED_ORIGINS` | CORS 허용 주소 (프론트가 서버에서 부르므로 필수는 아님) |
| `API_POOL_MAX` | (선택) 풀 크기, 기본 2 |
| `CHAT_CACHE` / `CHAT_CACHE_DIR` | (선택) `off` 로 캐시 끄기 / 캐시 폴더. Vercel 에서는 자동으로 `/tmp` 를 쓴다 |

- 프론트 Vercel 프로젝트에는 서버 환경변수 `SSU_MATE_API_URL` (위 API 프로젝트의 주소), `SSU_MATE_API_TOKEN` 을 넣고 다시 배포한다 (`NEXT_PUBLIC_` 을 붙이지 않는다).

### 3. 로컬에서 배포 설정 그대로 실행해 보기
`DATABASE_URL` 만 Supabase(6543, `ssu_mate_api`)로 바꾸고 `VERCEL=1` 을 주면 캐시가 `/tmp` 로 간다.
```bash
cd Backend && DATABASE_URL="<pooler URL>" VERCEL=1 API_TOKEN=... uvicorn api.main:app
```

### 알려진 한계
- 분당 호출 수 제한(`LLM_RPM`)은 프로세스 메모리 안에서만 세므로 서버리스에서는 인스턴스마다 따로 센다 (데모에서는 허용). 하루 한도(무료 키 20회 안팎)는 모델별로 따로이고, 넘으면 503 `daily_quota` 안내가 나온다.
- 캐시는 인스턴스마다 `/tmp` 에 따로 있고 인스턴스가 멈추면 사라진다 (같은 질문이 다른 인스턴스에서는 LLM 을 다시 부른다).
- 처음 호출(콜드 스타트)은 느릴 수 있다. DB 와 서버가 같은 지역이 아니면 쿼리마다 지연이 붙는다.
- 종료(lifespan shutdown)는 SIGTERM 뒤 500ms 안에 끝나야 해서 풀은 닫기만 한다.

### 참고한 Vercel 공식 문서 (2026-12 확인)
- FastAPI 진입점과 `app` 변수, lifespan, 종료 500ms: https://vercel.com/docs/frameworks/backend/fastapi
- Python 런타임 (진입점 파일 이름, 의존성 파일 종류, Python 버전 3.12 기본, 번들 500MB, `excludeFiles`): https://vercel.com/docs/functions/runtimes/python
- 함수 최대 실행 시간 (Hobby 기본, 최대 300초, Pro 800초, Fluid compute 기본): https://vercel.com/docs/functions/configuring-functions/duration
- 읽기 전용 파일시스템과 쓰기 가능한 `/tmp`(500MB, 인스턴스별): https://vercel.com/docs/functions/runtimes
- `.vercelignore`: https://vercel.com/docs/deployments/vercel-ignore
- Root Directory: https://vercel.com/docs/builds/configure-a-build

