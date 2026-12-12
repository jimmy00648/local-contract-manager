"""健康检查与本地密码锁鉴权路由。"""

from __future__ import annotations

import sqlite3
import time

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from app.config import get_data_dir, get_db_path
from app.database import (
    DEFAULT_LLM_CONFIG,
    DEFAULT_OCR_CONFIG,
    DEFAULT_SECURITY_CONFIG,
    get_db,
    get_setting,
)
from app.schemas.settings import AuthStatusResponse, HealthResponse, LoginRequest
from app.services.security import (
    SESSION_COOKIE_NAME,
    create_session_token,
    verify_password,
    verify_session_token,
)

router = APIRouter(prefix="/api/v1", tags=["system"])

# 轻量内存防暴力破解限流：同一来源 60 秒内最多 5 次错误密码尝试
_LOGIN_FAILURES: dict[str, list[float]] = {}
_LOGIN_WINDOW_SEC = 60.0
_LOGIN_MAX_ATTEMPTS = 5


def _check_login_rate_limit(client_key: str) -> None:
    now = time.monotonic()
    recent = [ts for ts in _LOGIN_FAILURES.get(client_key, []) if now - ts < _LOGIN_WINDOW_SEC]
    _LOGIN_FAILURES[client_key] = recent
    if len(recent) >= _LOGIN_MAX_ATTEMPTS:
        raise HTTPException(
            status_code=429,
            detail={
                "error_code": "TOO_MANY_ATTEMPTS",
                "message": "密码连续错误次数过多，请 60 秒后再试",
            },
        )


def _record_login_failure(client_key: str) -> None:
    now = time.monotonic()
    recent = [ts for ts in _LOGIN_FAILURES.get(client_key, []) if now - ts < _LOGIN_WINDOW_SEC]
    recent.append(now)
    _LOGIN_FAILURES[client_key] = recent


def _clear_login_failures(client_key: str) -> None:
    _LOGIN_FAILURES.pop(client_key, None)


@router.get("/health", response_model=HealthResponse)
def get_health(request: Request, conn: sqlite3.Connection = Depends(get_db)) -> HealthResponse:
    db_ok = conn.execute("SELECT 1").fetchone() is not None
    llm_cfg = get_setting(conn, "llm_config", DEFAULT_LLM_CONFIG)
    ocr_cfg = get_setting(conn, "ocr_config", DEFAULT_OCR_CONFIG)
    sec_cfg = get_setting(conn, "security_config", DEFAULT_SECURITY_CONFIG)
    pwd_enabled = bool(sec_cfg.get("password_enabled", False))
    authed = (not pwd_enabled) or verify_session_token(request.cookies.get(SESSION_COOKIE_NAME))
    db_path = get_db_path()
    db_size = db_path.stat().st_size if db_path.exists() else 0

    return HealthResponse(
        status="ok",
        db_ok=db_ok,
        llm_mode=llm_cfg.get("mode", "api") if authed else "",
        llm_model=llm_cfg.get("model", "") if authed else "",
        ocr_engine=ocr_cfg.get("engine", "rapidocr") if authed else "",
        password_enabled=pwd_enabled,
        authenticated=authed,
        data_dir=str(get_data_dir()) if authed else "",
        db_size_bytes=db_size if authed else 0,
    )


@router.get("/auth/status", response_model=AuthStatusResponse)
def get_auth_status(request: Request, conn: sqlite3.Connection = Depends(get_db)) -> AuthStatusResponse:
    sec_cfg = get_setting(conn, "security_config", DEFAULT_SECURITY_CONFIG)
    pwd_enabled = bool(sec_cfg.get("password_enabled", False))
    authed = (not pwd_enabled) or verify_session_token(request.cookies.get(SESSION_COOKIE_NAME))
    return AuthStatusResponse(password_enabled=pwd_enabled, authenticated=authed)


@router.post("/auth/login", response_model=AuthStatusResponse)
def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    conn: sqlite3.Connection = Depends(get_db),
) -> AuthStatusResponse:
    client_key = request.client.host if request.client else "local"
    _check_login_rate_limit(client_key)
    sec_cfg = get_setting(conn, "security_config", DEFAULT_SECURITY_CONFIG)
    if not sec_cfg.get("password_enabled", False):
        return AuthStatusResponse(password_enabled=False, authenticated=True)
    if not verify_password(payload.password, sec_cfg.get("password_hash", "")):
        _record_login_failure(client_key)
        raise HTTPException(
            status_code=401,
            detail={"error_code": "INVALID_PASSWORD", "message": "本地访问密码错误"},
        )
    _clear_login_failures(client_key)
    ttl = int(sec_cfg.get("session_ttl_hours", 12))
    token = create_session_token(ttl_hours=ttl)
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="lax",
        max_age=ttl * 3600,
    )
    return AuthStatusResponse(password_enabled=True, authenticated=True)


@router.post("/auth/logout", response_model=AuthStatusResponse)
def logout(response: Response, conn: sqlite3.Connection = Depends(get_db)) -> AuthStatusResponse:
    response.delete_cookie(SESSION_COOKIE_NAME)
    sec_cfg = get_setting(conn, "security_config", DEFAULT_SECURITY_CONFIG)
    pwd_enabled = bool(sec_cfg.get("password_enabled", False))
    return AuthStatusResponse(password_enabled=pwd_enabled, authenticated=not pwd_enabled)
