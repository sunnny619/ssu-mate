"""Vercel 진입점 (Root Directory 를 Backend 로 두면 Vercel 이 이 파일에서 `app` 을 찾는다). 로컬은 uvicorn api.main:app."""
from api.main import app  # noqa: F401
