"""单机后台异步任务引擎：SQLite 状态持久化、实时进度回调、不阻塞主事件循环。"""

from __future__ import annotations

import asyncio
import json
import sqlite3
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from pydantic import BaseModel

from app.database import db_session

ProgressCallback = Callable[[int, str], None]

_ACTIVE_TASKS: set[asyncio.Task[Any]] = set()


class TaskOut(BaseModel):
    id: str
    task_type: str
    title: str
    status: str
    progress: int
    stage_message: str
    result_nav: str = ""
    result_ref_id: str = ""
    result_data: dict[str, Any] = {}
    error_message: str = ""
    is_read: bool = False
    created_at: str
    updated_at: str
    finished_at: str | None = None


def _row_to_task_out(row: sqlite3.Row, include_result: bool = True) -> TaskOut:
    res_data: dict[str, Any] = {}
    if include_result and row["result_json"]:
        try:
            res_data = json.loads(row["result_json"])
        except Exception:
            res_data = {}
    return TaskOut(
        id=row["id"],
        task_type=row["task_type"],
        title=row["title"],
        status=row["status"],
        progress=int(row["progress"]),
        stage_message=row["stage_message"] or "",
        result_nav=row["result_nav"] or "",
        result_ref_id=row["result_ref_id"] or "",
        result_data=res_data,
        error_message=row["error_message"] or "",
        is_read=bool(row["is_read"]),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        finished_at=row["finished_at"],
    )


def create_task_record(task_type: str, title: str, result_nav: str = "") -> TaskOut:
    task_id = uuid.uuid4().hex
    with db_session() as conn:
        conn.execute(
            """
            INSERT INTO background_tasks (id, task_type, title, status, progress, stage_message, result_nav)
            VALUES (?, ?, ?, 'queued', 2, '已加入后台处理队列...', ?)
            """,
            (task_id, task_type, title[:180], result_nav),
        )
        row = conn.execute("SELECT * FROM background_tasks WHERE id = ?", (task_id,)).fetchone()
    return _row_to_task_out(row, include_result=False)


def update_task_progress(task_id: str, progress: int, stage_message: str) -> None:
    clamped = max(0, min(99, int(progress)))
    with db_session() as conn:
        conn.execute(
            """
            UPDATE background_tasks
            SET status = 'running',
                progress = ?,
                stage_message = ?,
                updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
            WHERE id = ? AND status IN ('queued', 'running')
            """,
            (clamped, stage_message[:200], task_id),
        )


def complete_task(
    task_id: str,
    *,
    result_nav: str,
    result_ref_id: str,
    result_data: dict[str, Any],
    stage_message: str = "处理完成，点击查看结果",
) -> None:
    with db_session() as conn:
        conn.execute(
            """
            UPDATE background_tasks
            SET status = 'completed',
                progress = 100,
                stage_message = ?,
                result_nav = ?,
                result_ref_id = ?,
                result_json = ?,
                updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now'),
                finished_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
            WHERE id = ?
            """,
            (
                stage_message[:200],
                result_nav,
                str(result_ref_id),
                json.dumps(result_data, ensure_ascii=False, default=str),
                task_id,
            ),
        )


def fail_task(task_id: str, error_message: str) -> None:
    with db_session() as conn:
        conn.execute(
            """
            UPDATE background_tasks
            SET status = 'failed',
                stage_message = '处理失败',
                error_message = ?,
                updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now'),
                finished_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
            WHERE id = ?
            """,
            (str(error_message)[:1000], task_id),
        )


def list_tasks(conn: sqlite3.Connection, limit: int = 30) -> list[TaskOut]:
    rows = conn.execute(
        "SELECT * FROM background_tasks ORDER BY created_at DESC, rowid DESC LIMIT ?",
        (limit,),
    ).fetchall()
    # 列表返回轻量结果摘要即可，详细大 JSON 由 GET /tasks/{id} 拉取（但对 staging/payment 保留关键字段）
    return [_row_to_task_out(r, include_result=False) for r in rows]


def get_task(conn: sqlite3.Connection, task_id: str) -> TaskOut:
    row = conn.execute("SELECT * FROM background_tasks WHERE id = ?", (task_id,)).fetchone()
    if not row:
        raise KeyError("后台任务不存在")
    return _row_to_task_out(row, include_result=True)


def ack_task(conn: sqlite3.Connection, task_id: str) -> TaskOut:
    conn.execute("UPDATE background_tasks SET is_read = 1 WHERE id = ?", (task_id,))
    return get_task(conn, task_id)


def delete_task(conn: sqlite3.Connection, task_id: str) -> None:
    conn.execute("DELETE FROM background_tasks WHERE id = ? AND status IN ('completed', 'failed')", (task_id,))


def submit_background_task(
    *,
    task_type: str,
    title: str,
    result_nav: str,
    coro_factory: Callable[[ProgressCallback], Awaitable[tuple[str, dict[str, Any], str]]],
) -> TaskOut:
    """
    提交一个异步后台任务并立即返回 TaskOut：
    coro_factory 接收 progress_cb(progress, msg)，返回 (result_ref_id, result_data_dict, done_message)。
    """
    task_out = create_task_record(task_type=task_type, title=title, result_nav=result_nav)
    task_id = task_out.id

    def _progress(pct: int, msg: str) -> None:
        update_task_progress(task_id, pct, msg)

    async def _runner() -> None:
        try:
            update_task_progress(task_id, 5, "正在启动处理任务...")
            ref_id, result_data, done_msg = await coro_factory(_progress)
            complete_task(
                task_id,
                result_nav=result_nav,
                result_ref_id=ref_id,
                result_data=result_data,
                stage_message=done_msg,
            )
        except Exception as exc:
            fail_task(task_id, str(exc))

    bg = asyncio.create_task(_runner())
    _ACTIVE_TASKS.add(bg)
    bg.add_done_callback(_ACTIVE_TASKS.discard)
    return task_out
