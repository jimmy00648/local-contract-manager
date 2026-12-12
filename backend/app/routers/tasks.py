"""后台处理任务队列查询、已读确认与清理路由。"""

from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends, HTTPException, Query

from app.database import get_db
from app.services import task_manager
from app.services.task_manager import TaskOut

router = APIRouter(prefix="/api/v1/tasks", tags=["tasks"])


@router.get("", response_model=list[TaskOut])
def list_background_tasks(
    limit: int = Query(default=30, ge=1, le=100),
    conn: sqlite3.Connection = Depends(get_db),
) -> list[TaskOut]:
    return task_manager.list_tasks(conn, limit=limit)


@router.get("/{task_id}", response_model=TaskOut)
def get_background_task(
    task_id: str,
    conn: sqlite3.Connection = Depends(get_db),
) -> TaskOut:
    try:
        return task_manager.get_task(conn, task_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail={"error_code": "NOT_FOUND", "message": str(exc)}) from exc


@router.post("/{task_id}/ack", response_model=TaskOut)
def ack_background_task(
    task_id: str,
    conn: sqlite3.Connection = Depends(get_db),
) -> TaskOut:
    try:
        return task_manager.ack_task(conn, task_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail={"error_code": "NOT_FOUND", "message": str(exc)}) from exc


@router.delete("/{task_id}")
def delete_background_task(
    task_id: str,
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    task_manager.delete_task(conn, task_id)
    return {"ok": True}
