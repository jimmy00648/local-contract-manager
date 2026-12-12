"""单机数据一键热备份（SQLite VACUUM INTO + 原件 zip）与安全校验恢复服务。"""

from __future__ import annotations

import io
import json
import shutil
import sqlite3
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from app.config import ensure_data_dirs, get_data_dir, get_db_path, get_files_dir
from app.database import create_connection, db_session, write_audit_log

REQUIRED_TABLES = {"app_settings", "contracts", "our_entities", "payment_applications"}


def get_data_storage_stats() -> tuple[int, int]:
    """返回 (总字节数, files 目录文件数)。"""
    ensure_data_dirs()
    data_dir = get_data_dir()
    files_dir = get_files_dir()
    total_bytes = 0
    file_count = 0
    for path in data_dir.rglob("*"):
        if path.is_file() and "restore_backups" not in path.parts:
            total_bytes += path.stat().st_size
            if files_dir in path.parents:
                file_count += 1
    return total_bytes, file_count


def create_backup_zip_bytes() -> tuple[bytes, str]:
    """生成一致性数据库快照 + 全量原件目录的 ZIP 字节流。"""
    ensure_data_dirs()
    ts = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    filename = f"contract-backup-{ts}.zip"

    with tempfile.TemporaryDirectory(prefix="lcm_backup_") as tmp:
        snapshot_db = Path(tmp) / "contract.db"
        conn = create_connection()
        try:
            # SQLite 安全热备份（兼容 WAL 模式，不锁读写）
            escaped = str(snapshot_db).replace("'", "''")
            conn.execute(f"VACUUM INTO '{escaped}'")
            write_audit_log(
                conn,
                action="backup.export",
                entity_type="system",
                entity_id="local",
                summary=f"导出本地一键备份包 {filename}",
            )
            conn.commit()
        finally:
            conn.close()

        buf = io.BytesIO()
        files_dir = get_files_dir()
        archived_files = 0
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.write(snapshot_db, arcname="contract.db")
            for fpath in files_dir.rglob("*"):
                if fpath.is_file():
                    rel = fpath.relative_to(files_dir).as_posix()
                    zf.write(fpath, arcname=f"files/{rel}")
                    archived_files += 1
            manifest = {
                "format_version": 1,
                "created_at_utc": datetime.now(timezone.utc).isoformat(),
                "db_size_bytes": snapshot_db.stat().st_size,
                "files_count": archived_files,
            }
            zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))

        return buf.getvalue(), filename


import stat

MAX_BACKUP_UNCOMPRESSED_BYTES = 1024 * 1024 * 1024  # 解压总上限 1 GB（防 Zip Bomb）
MAX_BACKUP_MEMBER_COUNT = 5000


def _safe_extract_zip(zf: zipfile.ZipFile, dest_dir: Path) -> None:
    dest_resolved = dest_dir.resolve()
    infos = zf.infolist()
    if len(infos) > MAX_BACKUP_MEMBER_COUNT:
        raise ValueError(f"备份包包含过多文件（上限 {MAX_BACKUP_MEMBER_COUNT} 个）")

    total_uncompressed = 0
    for info in infos:
        # 拒绝符号链接，防止目录逃逸
        mode = (info.external_attr >> 16) & 0o170000
        if mode == stat.S_IFLNK:
            raise ValueError(f"备份包包含非法符号链接：{info.filename}")
        target = (dest_dir / info.filename).resolve()
        if dest_resolved not in target.parents and target != dest_resolved:
            raise ValueError(f"非法压缩包路径（拒绝 ZipSlip）：{info.filename}")
        total_uncompressed += info.file_size
        if total_uncompressed > MAX_BACKUP_UNCOMPRESSED_BYTES:
            raise ValueError("备份包解压后体积超过安全上限（1 GB），已拒绝恢复")
    zf.extractall(dest_dir)


def restore_backup_zip_bytes(zip_bytes: bytes) -> dict:
    """校验备份包完整性后，先留存当前现场再原子替换恢复。"""
    ensure_data_dirs()
    data_dir = get_data_dir()
    db_path = get_db_path()
    files_dir = get_files_dir()

    with tempfile.TemporaryDirectory(prefix="lcm_restore_") as tmp:
        tmp_dir = Path(tmp)
        try:
            with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
                _safe_extract_zip(zf, tmp_dir)
        except zipfile.BadZipFile as exc:
            raise ValueError("上传的文件不是有效的 ZIP 备份包") from exc

        extracted_db = tmp_dir / "contract.db"
        if not extracted_db.exists():
            raise ValueError("备份包中缺少核心数据库文件 contract.db")

        # 校验 SQLite 完整性与核心表结构
        check_conn = sqlite3.connect(str(extracted_db))
        try:
            integrity = check_conn.execute("PRAGMA integrity_check;").fetchone()
            if not integrity or integrity[0] != "ok":
                raise ValueError(f"备份数据库完整性校验失败：{integrity}")
            tables = {
                row[0]
                for row in check_conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            missing = REQUIRED_TABLES - tables
            if missing:
                raise ValueError(f"备份数据库缺少必要表：{', '.join(sorted(missing))}")
        finally:
            check_conn.close()

        # 先将当前数据目录做回退留档
        ts = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        prev_backup_dir = data_dir / "restore_backups" / f"before_restore_{ts}"
        prev_backup_dir.mkdir(parents=True, exist_ok=True)
        for name in ("contract.db", "contract.db-wal", "contract.db-shm"):
            p = data_dir / name
            if p.exists():
                shutil.move(str(p), str(prev_backup_dir / name))
        if files_dir.exists():
            shutil.move(str(files_dir), str(prev_backup_dir / "files"))

        # 替换新库与附件目录
        shutil.copy2(str(extracted_db), str(db_path))
        extracted_files = tmp_dir / "files"
        files_dir.mkdir(parents=True, exist_ok=True)
        restored_files = 0
        if extracted_files.exists():
            for src in extracted_files.rglob("*"):
                if src.is_file():
                    rel = src.relative_to(extracted_files)
                    dst = files_dir / rel
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(str(src), str(dst))
                    restored_files += 1
        ensure_data_dirs()

        with db_session() as conn:
            write_audit_log(
                conn,
                action="backup.restore",
                entity_type="system",
                entity_id="local",
                summary=f"从备份包恢复数据库及 {restored_files} 份原件",
                detail={"previous_backup_dir": str(prev_backup_dir)},
            )

        return {
            "ok": True,
            "restored_files_count": restored_files,
            "db_size_bytes": db_path.stat().st_size,
            "previous_backup_dir": str(prev_backup_dir),
            "message": f"恢复成功（已还原 {restored_files} 份附件，恢复前现场保留在 restore_backups 目录）",
        }
