"""FastAPI 单进程应用入口：路由挂载、可选本地密码锁中间件、生命周期初始化与前端静态托管。"""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.config import FRONTEND_DIST_DIR
from app.database import DEFAULT_SECURITY_CONFIG, db_session, get_setting, init_db
from app.routers import archive, backup, finance, health, reports, reviews, settings, tasks
from app.services import archive_svc
from app.services.security import SESSION_COOKIE_NAME, verify_session_token

PUBLIC_API_PATHS = {
    "/api/v1/health",
    "/api/v1/auth/status",
    "/api/v1/auth/login",
    "/api/v1/auth/logout",
}


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    try:
        yield
    finally:
        archive_svc.cancel_all_prefetch_tasks()


app = FastAPI(
    title="契盾 · 本地智能合同管理系统",
    version="1.4.0",
    lifespan=lifespan,
)

# 开发模式允许 Vite 端口跨域
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://127.0.0.1:5173", "http://localhost:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def local_password_lock_middleware(request: Request, call_next):
    path = request.url.path
    response = None
    if path.startswith("/api/v1/") and path not in PUBLIC_API_PATHS:
        with db_session() as conn:
            sec_cfg = get_setting(conn, "security_config", DEFAULT_SECURITY_CONFIG)
        if sec_cfg.get("password_enabled", False):
            token = request.cookies.get(SESSION_COOKIE_NAME)
            if not verify_session_token(token):
                response = JSONResponse(
                    status_code=401,
                    content={
                        "error_code": "AUTH_REQUIRED",
                        "message": "系统已启用本地访问密码，请先解锁登录",
                    },
                )
    if response is None:
        response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    return response


app.include_router(health.router)
app.include_router(settings.router)
app.include_router(backup.router)
app.include_router(reviews.router)
app.include_router(archive.router)
app.include_router(finance.router)
app.include_router(reports.router)
app.include_router(tasks.router)


# 单进程模式：托管 Vite 构建后的前端静态资源与 SPA Fallback
if FRONTEND_DIST_DIR.exists() and (FRONTEND_DIST_DIR / "index.html").exists():
    assets_dir = FRONTEND_DIST_DIR / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    def serve_spa(full_path: str):
        candidate = (FRONTEND_DIST_DIR / full_path).resolve()
        if full_path and candidate.is_file() and FRONTEND_DIST_DIR.resolve() in candidate.parents:
            return FileResponse(str(candidate))
        return FileResponse(
            str(FRONTEND_DIST_DIR / "index.html"),
            headers={
                "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
                "Pragma": "no-cache",
                "Expires": "0",
            },
        )
