"""Phase 1 盖章前合同审批 REST 路由（支持多文件上传与 async_mode 后台异步任务）。"""

from __future__ import annotations

import sqlite3
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile
from fastapi.responses import JSONResponse

from app.database import get_db
from app.routers._upload_utils import read_upload_files
from app.schemas.review import (
    ApprovePreSealRequest,
    ReviewDetailResponse,
    ReviewQueueItem,
    RiskActionUpdateRequest,
)
from app.services import review_svc, task_manager

router = APIRouter(prefix="/api/v1/reviews", tags=["reviews"])


@router.get("", response_model=list[ReviewQueueItem])
def list_reviews(
    status: str | None = Query(default=None),
    our_entity_id: int | None = Query(default=None),
    conn: sqlite3.Connection = Depends(get_db),
) -> list[ReviewQueueItem]:
    return review_svc.list_reviews(conn, status=status, our_entity_id=our_entity_id)


@router.post("/upload", status_code=201)
async def upload_review_contract(
    file: UploadFile | None = File(default=None),
    files: list[UploadFile] | None = File(default=None),
    our_entity_id: int | None = Form(default=None),
    direction_hint: str | None = Form(default=None),
    title_hint: str | None = Form(default=None),
    async_mode: bool = Query(default=False),
):
    collected = await read_upload_files(file, files)
    if async_mode:
        label = title_hint or collected[0][1]
        if len(collected) > 1:
            label = f"{label} 等 {len(collected)} 个文件"

        async def _job(progress_cb):
            res = await review_svc.upload_new_review(
                files=collected,
                our_entity_id=our_entity_id,
                direction_hint=direction_hint,
                title_hint=title_hint,
                progress_cb=progress_cb,
            )
            return (
                str(res.contract_id),
                {"contract_id": res.contract_id, "title": res.title, "risk_count": len(res.risks)},
                f"《{res.title}》审查完成，识别 {len(res.risks)} 条风险",
            )

        task = task_manager.submit_background_task(
            task_type="review_upload",
            title=f"盖章前审阅：{label}",
            result_nav="review",
            coro_factory=_job,
        )
        return JSONResponse(status_code=202, content=task.model_dump())

    try:
        return await review_svc.upload_new_review(
            files=collected,
            our_entity_id=our_entity_id,
            direction_hint=direction_hint,
            title_hint=title_hint,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail={"error_code": "REVIEW_UPLOAD_FAILED", "message": str(exc)},
        ) from exc


@router.get("/{contract_id}", response_model=ReviewDetailResponse)
def get_review_detail(
    contract_id: int,
    conn: sqlite3.Connection = Depends(get_db),
) -> ReviewDetailResponse:
    try:
        return review_svc.get_review_detail(conn, contract_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail={"error_code": "NOT_FOUND", "message": str(exc)}) from exc


@router.patch("/{contract_id}/risks/{risk_id}", response_model=ReviewDetailResponse)
def update_risk_action(
    contract_id: int,
    risk_id: int,
    payload: RiskActionUpdateRequest,
    conn: sqlite3.Connection = Depends(get_db),
) -> ReviewDetailResponse:
    try:
        return review_svc.update_risk_action(
            conn,
            contract_id=contract_id,
            risk_id=risk_id,
            user_action=payload.user_action,
            ignore_reason=payload.ignore_reason,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail={"error_code": "NOT_FOUND", "message": str(exc)}) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail={"error_code": "INVALID_ACTION", "message": str(exc)}) from exc


@router.post("/{contract_id}/revisions")
async def upload_contract_revision(
    contract_id: int,
    file: UploadFile | None = File(default=None),
    files: list[UploadFile] | None = File(default=None),
    async_mode: bool = Query(default=False),
):
    collected = await read_upload_files(file, files)
    if async_mode:
        label = f"#{contract_id} 修订版（{len(collected)} 个文件）" if len(collected) > 1 else f"#{contract_id} 修订版 {collected[0][1]}"

        async def _job(progress_cb):
            res = await review_svc.upload_revision(
                contract_id=contract_id,
                files=collected,
                progress_cb=progress_cb,
            )
            changed = res.latest_diff.changed_clause_count if res.latest_diff else 0
            return (
                str(res.contract_id),
                {"contract_id": res.contract_id, "title": res.title, "version_no": res.latest_version_no},
                f"《{res.title}》v{res.latest_version_no} 比对复核完成（{changed} 处变更）",
            )

        task = task_manager.submit_background_task(
            task_type="review_revision",
            title=f"修订版比对复核：{label}",
            result_nav="review",
            coro_factory=_job,
        )
        return JSONResponse(status_code=202, content=task.model_dump())

    try:
        return await review_svc.upload_revision(
            contract_id=contract_id,
            files=collected,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail={"error_code": "NOT_FOUND", "message": str(exc)}) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail={"error_code": "REVISION_FAILED", "message": str(exc)}) from exc


@router.get("/{contract_id}/export-comments")
def export_comments(
    contract_id: int,
    format: str = Query(default="docx", pattern="^(docx|markdown)$"),
    conn: sqlite3.Connection = Depends(get_db),
) -> Response:
    try:
        data, filename, media_type = review_svc.export_review_comments(
            conn, contract_id=contract_id, fmt=format
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail={"error_code": "NOT_FOUND", "message": str(exc)}) from exc
    encoded = quote(filename)
    return Response(
        content=data,
        media_type=media_type,
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{encoded}"},
    )


@router.post("/{contract_id}/approve", response_model=ReviewDetailResponse)
def approve_review(
    contract_id: int,
    payload: ApprovePreSealRequest | None = None,
    conn: sqlite3.Connection = Depends(get_db),
) -> ReviewDetailResponse:
    try:
        return review_svc.approve_pre_seal(
            conn,
            contract_id=contract_id,
            confirm_note=payload.confirm_note if payload else "",
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail={"error_code": "NOT_FOUND", "message": str(exc)}) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=409,
            detail={"error_code": "UNRESOLVED_RISKS", "message": str(exc)},
        ) from exc
