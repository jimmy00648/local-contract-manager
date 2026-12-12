"""路径与运行时配置管理（支持通过环境变量 LCM_DATA_DIR 隔离测试目录）。"""

from __future__ import annotations

import os
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
BACKEND_DIR = APP_DIR.parent
PROJECT_ROOT = BACKEND_DIR.parent
PROMPTS_DIR = BACKEND_DIR / "prompts"
RULES_DIR = BACKEND_DIR / "rules"
FRONTEND_DIST_DIR = PROJECT_ROOT / "frontend" / "dist"
SCHEMA_SQL_PATH = APP_DIR / "schema_v1.sql"

DEFAULT_HOST = os.environ.get("LCM_HOST", "127.0.0.1")
DEFAULT_PORT = int(os.environ.get("LCM_PORT", "8000"))


def get_data_dir() -> Path:
    custom = os.environ.get("LCM_DATA_DIR")
    if custom:
        return Path(custom).expanduser().resolve()
    return (PROJECT_ROOT / "data").resolve()


def get_db_path() -> Path:
    return get_data_dir() / "contract.db"


def get_files_dir() -> Path:
    return get_data_dir() / "files"


def get_secret_key_path() -> Path:
    return get_data_dir() / ".secret.key"


def ensure_data_dirs() -> None:
    data_dir = get_data_dir()
    files_dir = get_files_dir()
    for sub in ("pre_seal", "post_seal", "payments", "staging"):
        (files_dir / sub).mkdir(parents=True, exist_ok=True)
    data_dir.mkdir(parents=True, exist_ok=True)
