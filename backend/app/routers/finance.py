"""Phase 3 付款申请（多文件扫描识别 + async_mode 后台处理 / 四重风控 / 打款核销）与轻量收款登记路由。"""

from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import JSONResponse

from app.database import get_db
from app.routers._upload_utils import read_upload_files
from app.schemas.finance import (
    PaymentApplicationOut,
    PaymentCreateRequest,
    PaymentGuardrailCheckRequest,
    PaymentGuardrailResult,
    PaymentStatusUpdateRequest,
    ReceiptCreateRequest,
    ReceiptRecordOut,
)
from app.services import payment_svc, task_manager

router = APIRouter(prefix="/api/v1", tags=["finance"])


@router.post("/payments/scan")
async def scan_payment(
    file: UploadFile | None = File(default=None),
    files: list[UploadFile] | None = File(default=None),
    async_mode: bool = Query(default=False),
):
    collected = await read_upload_files(file, files)
    if async_mode:
        label = (
            f"{collected[0][1]} 等 {len(collected)} 个附件"
            if len(collected) > 1
            else collected[0][1]
        )

        async def _job(progress_cb):
            res = await payment_svc.scan_payment_application(
                files=collected,
                progress_cb=progress_cb,
            )
            if res.guardrail and res.guardrail.has_risk_alert:
                msg = f"付款单识别完成：触发 {len(res.guardrail.alerts)} 项风控预警，请立即核查！"
            else:
                msg = f"付款单识别完成（¥{res.amount_cents / 100:,.2f}），点击核对提交"
            return res.scan_file_sha256[:12], res.model_dump(), msg

        task = task_manager.submit_background_task(
            task_type="payment_scan",
            title=f"付款申请单扫描识别：{label}",
            result_nav="finance",
            coro_factory=_job,
        )
        return JSONResponse(status_code=202, content=task.model_dump())

    try:
        return await payment_svc.scan_payment_application(files=collected)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail={"error_code": "SCAN_FAILED", "message": str(exc)}) from exc


@router.post("/payments/check-guardrails", response_model=PaymentGuardrailResult)
def check_guardrails(
    payload: PaymentGuardrailCheckRequest,
    conn: sqlite3.Connection = Depends(get_db),
) -> PaymentGuardrailResult:
    try:
        return payment_svc.evaluate_payment_guardrails(conn, payload)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail={"error_code": "NOT_FOUND", "message": str(exc)}) from exc
    except payment_svc.ScheduleOwnershipError as exc:
        raise HTTPException(
            status_code=400,
            detail={"error_code": "SCHEDULE_CONTRACT_MISMATCH", "message": str(exc)},
        ) from exc


@router.post("/payments", response_model=PaymentApplicationOut, status_code=201)
def create_payment(
    payload: PaymentCreateRequest,
    conn: sqlite3.Connection = Depends(get_db),
) -> PaymentApplicationOut:
    try:
        return payment_svc.create_payment_application(conn, payload)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail={"error_code": "NOT_FOUND", "message": str(exc)}) from exc
    except payment_svc.ScheduleOwnershipError as exc:
        raise HTTPException(
            status_code=400,
            detail={"error_code": "SCHEDULE_CONTRACT_MISMATCH", "message": str(exc)},
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=409,
            detail={"error_code": "PAYMENT_OVERRIDE_REQUIRED", "message": str(exc)},
        ) from exc


@router.get("/payments", response_model=list[PaymentApplicationOut])
def list_payments(
    status: str | None = Query(default=None),
    contract_id: int | None = Query(default=None),
    has_alert: bool | None = Query(default=None),
    keyword: str | None = Query(default=None),
    conn: sqlite3.Connection = Depends(get_db),
) -> list[PaymentApplicationOut]:
    return payment_svc.list_payment_applications(
        conn,
        status=status,
        contract_id=contract_id,
        has_alert=has_alert,
        keyword=keyword,
    )


@router.patch("/payments/{payment_id}/status", response_model=PaymentApplicationOut)
def update_payment_status(
    payment_id: int,
    payload: PaymentStatusUpdateRequest,
    conn: sqlite3.Connection = Depends(get_db),
) -> PaymentApplicationOut:
    try:
        return payment_svc.update_payment_status(
            conn,
            payment_id=payment_id,
            status=payload.status,
            paid_at=payload.paid_at,
            note=payload.note,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail={"error_code": "NOT_FOUND", "message": str(exc)}) from exc


@router.post("/receipts", response_model=ReceiptRecordOut, status_code=201)
def create_receipt(
    payload: ReceiptCreateRequest,
    conn: sqlite3.Connection = Depends(get_db),
) -> ReceiptRecordOut:
    try:
        return payment_svc.create_receipt_record(conn, payload)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail={"error_code": "NOT_FOUND", "message": str(exc)}) from exc
    except payment_svc.ScheduleOwnershipError as exc:
        raise HTTPException(
            status_code=400,
            detail={"error_code": "SCHEDULE_CONTRACT_MISMATCH", "message": str(exc)},
        ) from exc


@router.get("/receipts", response_model=list[ReceiptRecordOut])
def list_receipts(
    contract_id: int | None = Query(default=None),
    keyword: str | None = Query(default=None),
    conn: sqlite3.Connection = Depends(get_db),
) -> list[ReceiptRecordOut]:
    return payment_svc.list_receipt_records(conn, contract_id=contract_id, keyword=keyword)
