"""多文件上传通用读取辅助函数（兼容单文件 `file` 与多文件 `files`，内置文件数与体积安全上限）。"""

from __future__ import annotations

from fastapi import HTTPException, UploadFile

MAX_FILES_PER_REQUEST = 50
MAX_SINGLE_FILE_BYTES = 50 * 1024 * 1024   # 单文件上限 50 MB
MAX_TOTAL_UPLOAD_BYTES = 120 * 1024 * 1024  # 单次请求总计上限 120 MB


async def read_upload_files(
    file: UploadFile | None = None,
    files: list[UploadFile] | None = None,
) -> list[tuple[bytes, str]]:
    uploads: list[UploadFile] = []
    if files:
        uploads.extend(files)
    if file is not None:
        uploads.append(file)
    if not uploads:
        raise HTTPException(
            status_code=400,
            detail={"error_code": "EMPTY_FILE", "message": "请至少选择 1 个文件上传"},
        )
    if len(uploads) > MAX_FILES_PER_REQUEST:
        raise HTTPException(
            status_code=400,
            detail={
                "error_code": "TOO_MANY_FILES",
                "message": f"单次最多允许上传 {MAX_FILES_PER_REQUEST} 个文件",
            },
        )

    collected: list[tuple[bytes, str]] = []
    total_bytes = 0
    for up in uploads:
        if not up.filename:
            continue
        data = await up.read(MAX_SINGLE_FILE_BYTES + 1)
        if not data:
            continue
        if len(data) > MAX_SINGLE_FILE_BYTES:
            raise HTTPException(
                status_code=413,
                detail={
                    "error_code": "FILE_TOO_LARGE",
                    "message": f"单个文件不能超过 {MAX_SINGLE_FILE_BYTES // (1024 * 1024)} MB：{up.filename}",
                },
            )
        total_bytes += len(data)
        if total_bytes > MAX_TOTAL_UPLOAD_BYTES:
            raise HTTPException(
                status_code=413,
                detail={
                    "error_code": "UPLOAD_TOO_LARGE",
                    "message": f"单次上传文件总大小不能超过 {MAX_TOTAL_UPLOAD_BYTES // (1024 * 1024)} MB",
                },
            )
        collected.append((data, up.filename))

    if not collected:
        raise HTTPException(
            status_code=400,
            detail={"error_code": "EMPTY_FILE", "message": "上传文件内容为空"},
        )
    return collected
