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

오류는 `{"error": 코드, "message": 설명}`: 401 unauthorized, 422 invalid_request, 404 not_found, 500 db_error / internal,
502 llm_error, 503 daily_quota (하루 한도). DB 연결은 읽기 전용 풀이다.

