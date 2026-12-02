"""챗봇 HTTP API (FastAPI). agent/ 는 감싸기만 하고 바꾸지 않는다.

    cd Backend && uvicorn api.main:app --reload

엔드포인트: POST /api/chat, GET /api/sources/{source_id}, GET /api/health. 설정은 .env (ALLOWED_ORIGINS, API_TOKEN).
"""
