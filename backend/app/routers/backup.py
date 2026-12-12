"""一键热备份与安全恢复路由。"""

from __future__ import annotations

from fastapi import APIRouter, File, HTTPException, Response, UploadFile

from app.schemas.settings import BackupRestoreResponse
from app.services.backup_svc import create_backup_zip_bytes, restore_backup_zip_bytes

router = APIRouter(prefix="/api/v1/backup", tags=["backup"])


@router.post("/export")
def export_backup() -> Response:
    zip_bytes, filename = create_backup_zip_bytes()
    return Response(
        content=zip_bytes,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


MAX_BACKUP_UPLOAD_BYTES = 500 * 1024 * 1024  # 备份包上传上限 500 MB


@router.post("/restore", response_model=BackupRestoreResponse)
async def restore_backup(file: UploadFile = File(...)) -> BackupRestoreResponse:
    content = await file.read(MAX_BACKUP_UPLOAD_BYTES + 1)
    if not content:
        raise HTTPException(status_code=400, detail={"error_code": "EMPTY_FILE", "message": "请上传有效的备份 ZIP 文件"})
    if len(content) > MAX_BACKUP_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail={"error_code": "BACKUP_TOO_LARGE", "message": "备份包大小超过 500 MB 上限"})
    try:
        res = restore_backup_zip_bytes(content)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail={"error_code": "RESTORE_FAILED", "message": str(exc)}) from exc
    return BackupRestoreResponse(**res)
