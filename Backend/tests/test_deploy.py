"""배포(Vercel + Supabase) 준비 테스트: DB 접속 설정, 캐시 위치, 배포용 패키지 목록, vercel.json. 네트워크와 실제 DB 없음."""
import json
import logging
import re
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api.cache import SafeCache, build_cache, cache_dir
from api.db import HOSTED_POOL_MAX, LOCAL_POOL_MAX, PoolSettings, is_hosted, pool_settings
from api.main import create_app
from api.settings import Settings

BACKEND = Path(__file__).resolve().parents[1]
POOLER = "postgresql://ssu_mate_api.projref:S3cretPass_word-123@aws-0-ap-northeast-2.pooler.supabase.com:6543/postgres"
LOCAL = "postgresql://ssumate:localpw@localhost:5432/ssumate"


# ── DB 접속 설정 ──
def test_local_docker_connection_is_unchanged_read_only_by_startup_option():
    s = pool_settings(LOCAL)
    assert not s.hosted and s.max_size == LOCAL_POOL_MAX and s.min_size == 1
    assert s.kwargs == {"autocommit": True, "options": "-c default_transaction_read_only=on"}
    assert s.conninfo == LOCAL
    assert pool_settings("postgresql+psycopg://u:p@127.0.0.1:5432/x").conninfo == "postgresql://u:p@127.0.0.1:5432/x"   # SQLAlchemy 형식도 받는다


def test_supabase_pooler_gets_serverless_settings():
    s = pool_settings(POOLER)
    assert s.hosted and is_hosted(POOLER)
    assert s.kwargs == {"autocommit": True, "prepare_threshold": None, "sslmode": "require"}     # 시작 옵션(options)은 보내지 않는다
    assert "options" not in s.kwargs
    assert s.max_size == HOSTED_POOL_MAX == 2 and s.min_size == 1
    assert pool_settings(POOLER, max_size=3).max_size == 3
    assert pool_settings(POOLER + "?sslmode=verify-full").kwargs.get("sslmode") is None         # URL 에 있으면 덮어쓰지 않는다
    assert is_hosted("postgresql://u:p@db.abcd.supabase.co:5432/postgres") and not is_hosted(LOCAL)


def test_connection_string_is_never_in_repr_or_logs(caplog):
    s = pool_settings(POOLER)
    assert isinstance(s, PoolSettings) and "S3cretPass" not in repr(s) and "S3cretPass" not in str(s)


# ── 캐시 위치 ──
def test_cache_location_follows_the_environment(tmp_path):
    assert cache_dir({}) is None                                                     # 로컬: 기본 agent/.cache
    assert cache_dir({"VERCEL": "1"}).replace("\\", "/").endswith("/ssu-mate-cache")  # 배포: 임시 폴더
    assert cache_dir({"VERCEL": "1", "CHAT_CACHE_DIR": str(tmp_path)}) == str(tmp_path)
    assert build_cache({"CHAT_CACHE": "off"}).enabled is False
    assert build_cache({"CHAT_CACHE": "off", "CHAT_CACHE_DIR": str(tmp_path)}).enabled is False
    c = build_cache({"CHAT_CACHE_DIR": str(tmp_path)})
    c.put("k", {"a": 1})
    assert c.get("k") == {"a": 1}


def test_cache_on_a_read_only_filesystem_does_not_crash(tmp_path, caplog):
    blocker = tmp_path / "file_not_dir"
    blocker.write_text("x", encoding="utf-8")                                      # 이 경로 아래에는 폴더를 만들 수 없다 (읽기 전용과 같은 OSError)
    c = SafeCache(blocker / "cache")
    logging.getLogger("api").disabled = False
    with caplog.at_level(logging.WARNING, logger="api"):
        c.put("k", {"a": 1})                                                       # 예외 없이
        c.put("k2", {"a": 2})
    assert c.enabled is False and c.get("k") is None
    assert caplog.text.count("캐시를 쓸 수 없어") == 1                              # 경고는 한 번만


# ── DATABASE_URL 없이도 서버는 뜬다 ──
def test_server_starts_without_database_url_and_reports_it(monkeypatch):
    import api.main as m

    def no_url():
        raise SystemExit("DATABASE_URL 이 없습니다")
    monkeypatch.setattr(m.config, "database_url", no_url)
    app = create_app(Settings(["http://localhost:3000"], None), None, lambda: None)
    with TestClient(app, raise_server_exceptions=False) as c:
        h = c.get("/api/health").json()
        assert h["db"] is False and h["status"] == "degraded"
        r = c.post("/api/chat", json={"question": "q"})
        assert r.status_code == 500 and r.json()["error"] == "db_error"


# ── 배포용 패키지, 설정 파일 ──
def _names(lines):
    out = set()
    for ln in lines:
        ln = ln.split("#")[0].strip()
        if ln:
            out.add(re.sub(r"\s+", "", ln).lower().replace("_", "-"))
    return out


def test_api_requirements_match_pyproject_and_stay_minimal():
    req = _names((BACKEND / "requirements-api.txt").read_text(encoding="utf-8").splitlines())
    py = tomllib.loads((BACKEND / "pyproject.toml").read_text(encoding="utf-8"))
    assert req == _names(py["project"]["dependencies"])
    assert py["tool"]["uv"]["package"] is False
    for heavy in ("pdfplumber", "hwp", "docx", "openpyxl", "alembic", "sqlalchemy", "uvicorn", "pytest"):
        assert not any(heavy in r for r in req), heavy
    full = (BACKEND / "requirements.txt").read_text(encoding="utf-8")
    assert "pdfplumber" in full and "fastapi" in full                              # 로컬 개발용 전체 목록은 그대로


def test_importing_the_api_does_not_pull_in_ingest_only_packages():
    code = ("import sys, api.main; bad = [m for m in ('pdfplumber','docx','openpyxl','sqlalchemy','alembic','hwp_hwpx_parser','pdfminer') "
            "if m in sys.modules]; print(','.join(bad))")
    r = subprocess.run([sys.executable, "-c", code], cwd=BACKEND, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr[-300:]
    assert r.stdout.strip() == ""                                                  # API 는 적재용 패키지 없이 뜬다


def test_vercel_config_and_entrypoint():
    cfg = json.loads((BACKEND / "vercel.json").read_text(encoding="utf-8"))
    fn = cfg["functions"]["index.py"]
    assert fn["maxDuration"] == 120 and fn["maxDuration"] <= 300                   # Hobby 최대 300초
    assert "tests/**" in fn["excludeFiles"] and "samples/**" in fn["excludeFiles"]
    assert (BACKEND / ".python-version").read_text(encoding="utf-8").strip() == "3.12"
    import index
    from fastapi import FastAPI
    assert isinstance(index.app, FastAPI)                                          # Vercel 이 찾는 변수 이름: app


def test_tmp_work_folder_is_gitignored():
    ignore = (BACKEND.parent / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert ".tmp/" in [ln.strip() for ln in ignore]
