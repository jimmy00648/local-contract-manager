"""Phase 2 合同归档（多文件扫描件上传 + async_mode 后台防篡改比对与要素抽取）与已归档合同查询路由。"""

from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, JSONResponse

from app.database import get_db
from app.routers._upload_utils import read_upload_files
from app.schemas.archive import (
    ArchiveCancelRequest,
    ArchiveCommitRequest,
    ArchivedContractDetail,
    ArchivedContractSummary,
    ArchiveExtractRequest,
    ArchiveInspectResponse,
    ArchiveRematchRequest,
)
from app.services import archive_svc, task_manager

router = APIRouter(prefix="/api/v1", tags=["archive"])


@router.post("/archive/inspect")
async def inspect_stamped_contract(
    file: UploadFile | None = File(default=None),
    files: list[UploadFile] | None = File(default=None),
    manual_pre_seal_contract_id: int | None = Form(default=None),
    async_mode: bool = Query(default=False),
):
    collected = await read_upload_files(file, files)
    if async_mode:
        label = (
            f"{collected[0][1]} 等 {len(collected)} 个扫描文件"
            if len(collected) > 1
            else collected[0][1]
        )

        async def _job(progress_cb):
            res = await archive_svc.inspect_stamped_contract(
                files=collected,
                manual_pre_seal_contract_id=manual_pre_seal_contract_id,
                progress_cb=progress_cb,
            )
            if res.diff_report and res.diff_report.has_substantive_diff:
                msg = f"比对完成：发现 {res.diff_report.substantive_count} 处实质差异，请立即核查！"
            elif res.matched_contract_id:
                msg = "比对完成：未检出实质篡改，可点击进入要素核对入账"
            elif res.unapproved_candidates:
                msg = f"识别完成：检测到盖章前有相似待审合同《{res.unapproved_candidates[0].title}》（尚未点通过审批），点击查看详情"
            else:
                msg = f"识别完成（共 {res.page_count} 页 / {res.ocr_char_count} 字）：未找到前置审批稿，可点击进入直接归档核对"
            return res.staging_id, res.model_dump(), msg

        task = task_manager.submit_background_task(
            task_type="archive_inspect",
            title=f"盖章件比对归档：{label}",
            result_nav="archive",
            coro_factory=_job,
        )
        return JSONResponse(status_code=202, content=task.model_dump())

    try:
        return await archive_svc.inspect_stamped_contract(
            files=collected,
            manual_pre_seal_contract_id=manual_pre_seal_contract_id,
        )
    except (ValueError, KeyError) as exc:
        raise HTTPException(status_code=400, detail={"error_code": "INSPECT_FAILED", "message": str(exc)}) from exc


@router.get("/archive/staging/{staging_id}", response_model=ArchiveInspectResponse)
async def get_staging_inspect(
    staging_id: str,
    trigger_prefetch: bool = Query(default=False),
) -> ArchiveInspectResponse:
    try:
        return archive_svc.get_staging_inspect(staging_id, trigger_prefetch=trigger_prefetch)
    except (KeyError, ValueError) as exc:
        raise HTTPException(status_code=404, detail={"error_code": "NOT_FOUND", "message": str(exc)}) from exc


@router.post("/archive/staging/{staging_id}/rematch", response_model=ArchiveInspectResponse)
async def rematch_staging(
    staging_id: str,
    payload: ArchiveRematchRequest,
) -> ArchiveInspectResponse:
    try:
        return await archive_svc.rematch_staging(staging_id, payload.pre_seal_contract_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail={"error_code": "NOT_FOUND", "message": str(exc)}) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail={"error_code": "REMATCH_FAILED", "message": str(exc)}) from exc


@router.post("/archive/staging/{staging_id}/cancel")
def cancel_staging(staging_id: str, payload: ArchiveCancelRequest | None = None) -> dict:
    try:
        return archive_svc.cancel_staging(staging_id, note=payload.note if payload else "")
    except KeyError as exc:
        raise HTTPException(status_code=404, detail={"error_code": "NOT_FOUND", "message": str(exc)}) from exc


@router.post("/archive/staging/{staging_id}/extract")
async def extract_staging(
    staging_id: str,
    payload: ArchiveExtractRequest | None = None,
    async_mode: bool = Query(default=False),
):
    req = payload or ArchiveExtractRequest()
    if async_mode:
        # 同步先做差异强存前置门禁校验，不满足直接返回 409
        try:
            st = archive_svc._load_staging(staging_id)
            diff = st.get("diff_report")
            if diff and diff.get("has_substantive_diff"):
                if not req.override_diff or not req.override_reason.strip():
                    raise ValueError("检测到实质性盖章差异，必须勾选强制保存并填写说明原因才能继续归档")
        except KeyError as exc:
            raise HTTPException(status_code=404, detail={"error_code": "NOT_FOUND", "message": str(exc)}) from exc
        except ValueError as exc:
            raise HTTPException(
                status_code=409, detail={"error_code": "DIFF_OVERRIDE_REQUIRED", "message": str(exc)}
            ) from exc

        async def _job(progress_cb):
            res = await archive_svc.extract_staging_fields(
                staging_id,
                override_diff=req.override_diff,
                override_reason=req.override_reason,
                skip_ai=req.skip_ai,
                progress_cb=progress_cb,
            )
            return staging_id, res.model_dump(), f"《{res.title}》关键要素抽取完成，请核对入账"

        task = task_manager.submit_background_task(
            task_type="archive_extract",
            title=f"归档要素 AI 抽取：{st.get('filename', staging_id[:8])}",
            result_nav="archive",
            coro_factory=_job,
        )
        return JSONResponse(status_code=202, content=task.model_dump())

    try:
        return await archive_svc.extract_staging_fields(
            staging_id,
            override_diff=req.override_diff,
            override_reason=req.override_reason,
            skip_ai=req.skip_ai,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail={"error_code": "NOT_FOUND", "message": str(exc)}) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=409,
            detail={"error_code": "DIFF_OVERRIDE_REQUIRED", "message": str(exc)},
        ) from exc


@router.post("/archive/staging/{staging_id}/commit", response_model=ArchivedContractDetail, status_code=201)
def commit_staging(staging_id: str, payload: ArchiveCommitRequest) -> ArchivedContractDetail:
    try:
        return archive_svc.commit_archive(staging_id, payload)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail={"error_code": "NOT_FOUND", "message": str(exc)}) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail={"error_code": "COMMIT_FAILED", "message": str(exc)}) from exc


@router.get("/contracts", response_model=list[ArchivedContractSummary])
def list_archived_contracts(
    our_entity_id: int | None = Query(default=None),
    direction: str | None = Query(default=None),
    category: str | None = Query(default=None),
    keyword: str | None = Query(default=None),
    conn: sqlite3.Connection = Depends(get_db),
) -> list[ArchivedContractSummary]:
    return archive_svc.list_archived_contracts(
        conn,
        our_entity_id=our_entity_id,
        direction=direction,
        category=category,
        keyword=keyword,
    )


@router.get("/contracts/{contract_id}", response_model=ArchivedContractDetail)
def get_contract_detail(
    contract_id: int,
    conn: sqlite3.Connection = Depends(get_db),
) -> ArchivedContractDetail:
    try:
        return archive_svc.get_archived_contract_detail(conn, contract_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail={"error_code": "NOT_FOUND", "message": str(exc)}) from exc


@router.get("/contracts/{contract_id}/versions/{version_id}/file")
def download_version_file(
    contract_id: int,
    version_id: int,
    conn: sqlite3.Connection = Depends(get_db),
) -> FileResponse:
    try:
        abs_path, filename = archive_svc.get_version_file_path(conn, contract_id, version_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail={"error_code": "NOT_FOUND", "message": str(exc)}) from exc
    return FileResponse(path=str(abs_path), filename=filename)
