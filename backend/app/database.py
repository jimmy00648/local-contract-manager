"""SQLite 数据库连接（WAL + FTS5 + 外键约束）、建表初始化与审计日志工具。"""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from typing import Any, Iterator

import yaml

from app.config import RULES_DIR, SCHEMA_SQL_PATH, ensure_data_dirs, get_db_path

DEFAULT_LLM_CONFIG: dict[str, Any] = {
    "mode": "api",
    "base_url": "https://api.deepseek.com/v1",
    "model": "deepseek-chat",
    "api_key_enc": "",
    "temperature": 0.1,
    "timeout_sec": 90,
    "mask_pii": False,
}

DEFAULT_OCR_CONFIG: dict[str, Any] = {
    "engine": "rapidocr",
    "remove_red_stamp": True,
    "detect_seal": True,
    "vlm_base_url": "",
    "vlm_model": "",
    "vlm_api_key_enc": "",
}

DEFAULT_SECURITY_CONFIG: dict[str, Any] = {
    "password_enabled": False,
    "password_hash": "",
    "session_ttl_hours": 12,
}

DEFAULT_CUSTOM_PREFERENCES = (
    "1. 采购类合同：预付款原则上不超过 30%，尾款需绑定验收合格与增值税专用发票到齐。\n"
    "2. 销售类合同：交付验收期约定超过 15 个工作日视为默认验收通过。\n"
    "3. 争议解决：优先约定我方所在地人民法院诉讼管辖。\n"
    "4. 质保期：采购设备质保期不低于 12 个月，并留存 5%-10% 质保金。"
)


def load_builtin_redlines() -> list[dict[str, Any]]:
    rules_file = RULES_DIR / "default_redlines.yaml"
    if not rules_file.exists():
        return []
    raw = yaml.safe_load(rules_file.read_text(encoding="utf-8")) or {}
    return list(raw.get("rules", []))


def create_connection() -> sqlite3.Connection:
    ensure_data_dirs()
    conn = sqlite3.connect(str(get_db_path()), timeout=30.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA synchronous = NORMAL;")
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA busy_timeout = 5000;")
    conn.execute("PRAGMA temp_store = MEMORY;")
    return conn


@contextmanager
def db_session() -> Iterator[sqlite3.Connection]:
    conn = create_connection()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def get_db() -> Iterator[sqlite3.Connection]:
    """FastAPI 依赖注入用数据库连接。"""
    with db_session() as conn:
        yield conn


def get_setting(conn: sqlite3.Connection, key: str, default: dict[str, Any]) -> dict[str, Any]:
    row = conn.execute("SELECT value_json FROM app_settings WHERE key = ?", (key,)).fetchone()
    if not row:
        return dict(default)
    try:
        loaded = json.loads(row["value_json"])
        merged = dict(default)
        merged.update(loaded)
        return merged
    except Exception:
        return dict(default)


def set_setting(conn: sqlite3.Connection, key: str, value: dict[str, Any]) -> None:
    payload = json.dumps(value, ensure_ascii=False)
    conn.execute(
        """
        INSERT INTO app_settings (key, value_json, updated_at)
        VALUES (?, ?, strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
        ON CONFLICT(key) DO UPDATE SET
            value_json = excluded.value_json,
            updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
        """,
        (key, payload),
    )


def write_audit_log(
    conn: sqlite3.Connection,
    action: str,
    entity_type: str,
    entity_id: str | int,
    summary: str,
    detail: dict[str, Any] | None = None,
) -> None:
    conn.execute(
        """
        INSERT INTO audit_logs (action, entity_type, entity_id, summary, detail_json)
        VALUES (?, ?, ?, ?, ?)
        """,
        (
            action,
            entity_type,
            str(entity_id),
            summary,
            json.dumps(detail or {}, ensure_ascii=False),
        ),
    )


def init_db() -> None:
    """初始化数据库表结构与默认种子配置（幂等，可重复执行）。"""
    ensure_data_dirs()
    ddl = SCHEMA_SQL_PATH.read_text(encoding="utf-8")
    with db_session() as conn:
        conn.executescript(ddl)

        # 兼容已有旧数据库：幂等补充 contract_versions.review_meta_json 字段
        ver_cols = {row["name"] for row in conn.execute("PRAGMA table_info(contract_versions)").fetchall()}
        if "review_meta_json" not in ver_cols:
            conn.execute("ALTER TABLE contract_versions ADD COLUMN review_meta_json TEXT NOT NULL DEFAULT '{}'")

        # 初始化默认配置项（若尚不存在）
        builtin_rules = load_builtin_redlines()
        default_enabled_ids = [
            r["code"] for r in builtin_rules if r.get("enabled_by_default", True)
        ]
        default_review_rules = {
            "enabled_rule_ids": default_enabled_ids,
            "custom_preferences_text": DEFAULT_CUSTOM_PREFERENCES,
        }

        defaults = {
            "llm_config": DEFAULT_LLM_CONFIG,
            "ocr_config": DEFAULT_OCR_CONFIG,
            "review_rules": default_review_rules,
            "security_config": DEFAULT_SECURITY_CONFIG,
        }
        for key, val in defaults.items():
            exists = conn.execute("SELECT 1 FROM app_settings WHERE key = ?", (key,)).fetchone()
            if not exists:
                set_setting(conn, key, val)

        # 将上次服务异常退出残留的未完成后台任务标记为中断失败
        conn.execute(
            """
            UPDATE background_tasks
            SET status = 'failed',
                stage_message = '服务已重启，该后台任务已中断',
                error_message = '服务重启导致后台任务中断，请重新提交',
                updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now'),
                finished_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
            WHERE status IN ('queued', 'running')
            """
        )

        # 初始化默认我方主体（若为空）
        entity_count = conn.execute("SELECT COUNT(*) AS cnt FROM our_entities").fetchone()["cnt"]
        if entity_count == 0:
            conn.execute(
                """
                INSERT INTO our_entities (name, short_name, tax_id, is_default, is_active)
                VALUES (?, ?, ?, 1, 1)
                """,
                ("我的公司（请在设置中修改为本公司全称）", "主公司", ""),
            )
