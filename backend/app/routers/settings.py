"""系统设置路由：大模型与 OCR 配置、我方主体管理、红线规则库、本地安全与文档解析诊断。"""

from __future__ import annotations

import asyncio
import sqlite3

import httpx
from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile

from app.config import get_data_dir
from app.database import (
    DEFAULT_CUSTOM_PREFERENCES,
    DEFAULT_LLM_CONFIG,
    DEFAULT_OCR_CONFIG,
    DEFAULT_SECURITY_CONFIG,
    get_db,
    get_setting,
    load_builtin_redlines,
    set_setting,
    write_audit_log,
)
from app.schemas.settings import (
    AiModelPreset,
    AiModelPresetsResponse,
    AiSettingsResponse,
    AiSettingsUpdateRequest,
    AiTestRequest,
    AiTestResponse,
    ClauseSlice,
    OurEntityCreate,
    OurEntityOut,
    OurEntityUpdate,
    ParsedDocumentPreview,
    RedlineRuleItem,
    ReviewRulesResponse,
    ReviewRulesUpdateRequest,
    SecuritySettingsResponse,
    SecuritySettingsUpdateRequest,
)
from app.routers._upload_utils import read_upload_files
from app.services.backup_svc import get_data_storage_stats
from app.services.llm_gateway import llm_gateway
from app.services.parser import document_parser
from app.services.security import (
    SESSION_COOKIE_NAME,
    create_session_token,
    decrypt_secret,
    encrypt_secret,
    hash_password,
    mask_api_key,
    verify_password,
)

router = APIRouter(prefix="/api/v1", tags=["settings"])


def _row_to_entity(row: sqlite3.Row) -> OurEntityOut:
    return OurEntityOut(
        id=row["id"],
        name=row["name"],
        short_name=row["short_name"] or "",
        tax_id=row["tax_id"] or "",
        default_bank_name=row["default_bank_name"] or "",
        default_bank_account=row["default_bank_account"] or "",
        is_default=bool(row["is_default"]),
        is_active=bool(row["is_active"]),
        created_at=row["created_at"],
    )


# ==================== 1. 大模型与 OCR 配置 ====================
@router.get("/settings/ai", response_model=AiSettingsResponse)
def get_ai_settings(conn: sqlite3.Connection = Depends(get_db)) -> AiSettingsResponse:
    llm_cfg = get_setting(conn, "llm_config", DEFAULT_LLM_CONFIG)
    ocr_cfg = get_setting(conn, "ocr_config", DEFAULT_OCR_CONFIG)
    llm_key_plain = decrypt_secret(llm_cfg.get("api_key_enc", ""))
    vlm_key_plain = decrypt_secret(ocr_cfg.get("vlm_api_key_enc", ""))

    return AiSettingsResponse(
        llm_mode=llm_cfg.get("mode", "api"),
        llm_base_url=llm_cfg.get("base_url", DEFAULT_LLM_CONFIG["base_url"]),
        llm_model=llm_cfg.get("model", DEFAULT_LLM_CONFIG["model"]),
        llm_api_key_masked=mask_api_key(llm_key_plain),
        llm_has_key=bool(llm_key_plain),
        llm_temperature=float(llm_cfg.get("temperature", 0.1)),
        llm_timeout_sec=int(llm_cfg.get("timeout_sec", 90)),
        mask_pii=bool(llm_cfg.get("mask_pii", False)),
        ocr_engine=ocr_cfg.get("engine", "rapidocr"),
        remove_red_stamp=bool(ocr_cfg.get("remove_red_stamp", True)),
        detect_seal=bool(ocr_cfg.get("detect_seal", True)),
        vlm_base_url=ocr_cfg.get("vlm_base_url", ""),
        vlm_model=ocr_cfg.get("vlm_model", ""),
        vlm_api_key_masked=mask_api_key(vlm_key_plain),
        vlm_has_key=bool(vlm_key_plain),
    )


@router.put("/settings/ai", response_model=AiSettingsResponse)
def update_ai_settings(
    payload: AiSettingsUpdateRequest,
    conn: sqlite3.Connection = Depends(get_db),
) -> AiSettingsResponse:
    old_llm = get_setting(conn, "llm_config", DEFAULT_LLM_CONFIG)
    old_ocr = get_setting(conn, "ocr_config", DEFAULT_OCR_CONFIG)

    new_llm_key_enc = (
        old_llm.get("api_key_enc", "")
        if payload.llm_api_key is None
        else encrypt_secret(payload.llm_api_key.strip())
    )
    new_vlm_key_enc = (
        old_ocr.get("vlm_api_key_enc", "")
        if payload.vlm_api_key is None
        else encrypt_secret(payload.vlm_api_key.strip())
    )

    new_llm = {
        "mode": payload.llm_mode,
        "base_url": payload.llm_base_url.strip(),
        "model": payload.llm_model.strip(),
        "api_key_enc": new_llm_key_enc,
        "temperature": payload.llm_temperature,
        "timeout_sec": payload.llm_timeout_sec,
        "mask_pii": payload.mask_pii,
    }
    new_ocr = {
        "engine": payload.ocr_engine,
        "remove_red_stamp": payload.remove_red_stamp,
        "detect_seal": payload.detect_seal,
        "vlm_base_url": payload.vlm_base_url.strip(),
        "vlm_model": payload.vlm_model.strip(),
        "vlm_api_key_enc": new_vlm_key_enc,
    }
    set_setting(conn, "llm_config", new_llm)
    set_setting(conn, "ocr_config", new_ocr)
    write_audit_log(
        conn,
        action="settings.ai.update",
        entity_type="settings",
        entity_id="ai",
        summary=f"更新模型配置：{payload.llm_mode}/{payload.llm_model} + OCR:{payload.ocr_engine}",
    )
    return get_ai_settings(conn)


@router.post("/settings/ai/test", response_model=AiTestResponse)
async def test_ai_settings(payload: AiTestRequest | None = None) -> AiTestResponse:
    override = None
    if payload is not None:
        override = {
            "mode": payload.llm_mode,
            "base_url": payload.llm_base_url,
            "model": payload.llm_model,
            "api_key": payload.llm_api_key,
        }
    res = await llm_gateway.test_connection(override=override)
    return AiTestResponse(**res)


async def _probe_openai_models(base_url: str, timeout_sec: float = 1.2) -> tuple[bool, list[str]]:
    """轻量探测本地 OpenAI 兼容服务（Ollama / LM Studio / llama.cpp / vLLM）的 /models 列表。"""
    url = f"{base_url.rstrip('/')}/models"
    try:
        async with httpx.AsyncClient(timeout=timeout_sec) as client:
            resp = await client.get(url)
            if resp.status_code != 200:
                return False, []
            data = resp.json()
            ids = [
                str(item.get("id", "")).strip()
                for item in (data.get("data") or [])
                if isinstance(item, dict) and item.get("id")
            ]
            return True, ids
    except Exception:
        return False, []


@router.get("/settings/ai/presets", response_model=AiModelPresetsResponse)
async def list_ai_presets(conn: sqlite3.Connection = Depends(get_db)) -> AiModelPresetsResponse:
    """返回常用模型选项（自动探测本机 Ollama / LM Studio / 8080 兼容接口 + 常用云端 API）。"""
    llm_cfg = get_setting(conn, "llm_config", DEFAULT_LLM_CONFIG)
    cur_base = str(llm_cfg.get("base_url", "")).strip().rstrip("/")
    cur_model = str(llm_cfg.get("model", "")).strip()

    (
        (ollama_ok, ollama_models),
        (lmstudio_ok, lmstudio_models),
        (local8080_ok, local8080_models),
        (local8081_ok, local8081_models),
    ) = await asyncio.gather(
        _probe_openai_models("http://127.0.0.1:11434/v1"),
        _probe_openai_models("http://127.0.0.1:1234/v1"),
        _probe_openai_models("http://127.0.0.1:8080/v1"),
        _probe_openai_models("http://127.0.0.1:8081/v1"),
    )

    presets: list[AiModelPreset] = []
    seen_pairs: set[tuple[str, str]] = set()
    skip_keywords = ("embed", "ocr", "rerank", "bge-", "m3e")

    # 1. 自动发现本机 Ollama 在线对话模型
    for m in ollama_models:
        low = m.lower()
        if any(k in low for k in skip_keywords):
            continue
        pair = ("http://127.0.0.1:11434/v1", m)
        if pair in seen_pairs:
            continue
        seen_pairs.add(pair)
        presets.append(
            AiModelPreset(
                id=f"ollama-{m}",
                label=f"{m}（Ollama 本地）",
                provider="ollama",
                llm_mode="local",
                llm_base_url="http://127.0.0.1:11434/v1",
                llm_model=m,
                recommended_timeout_sec=120,
                recommended_temperature=0.1,
                badge="Ollama 在线",
                description="本机 Ollama 实时探测到的可用私有模型（数据完全不出本机）",
                online=True,
            )
        )

    # 若未检测到 Ollama 在线模型，提供通用 Ollama 默认模板
    if not any(p.provider == "ollama" for p in presets):
        presets.append(
            AiModelPreset(
                id="ollama-default",
                label="Qwen2.5 / Qwen3（Ollama 本地默认）",
                provider="ollama",
                llm_mode="local",
                llm_base_url="http://127.0.0.1:11434/v1",
                llm_model="qwen2.5:14b",
                recommended_timeout_sec=120,
                recommended_temperature=0.1,
                badge="本地私有",
                description="本机安装 Ollama 后运行 ollama pull qwen2.5:14b 即可离线使用",
                online=ollama_ok,
            )
        )

    # 2. LM Studio 本地模型（端口 1234）
    lm_model = lmstudio_models[0] if lmstudio_models else "local-model"
    presets.append(
        AiModelPreset(
            id="local-lmstudio",
            label=f"{lm_model}（LM Studio 本地）" if lmstudio_ok and lmstudio_models else "LM Studio 本地服务（1234 端口）",
            provider="local",
            llm_mode="local",
            llm_base_url="http://127.0.0.1:1234/v1",
            llm_model=lm_model,
            recommended_timeout_sec=120,
            recommended_temperature=0.1,
            badge="LM Studio",
            description="本机 LM Studio Local Server（OpenAI 兼容接口，默认端口 1234）",
            online=lmstudio_ok,
        )
    )

    # 3. 通用本地 OpenAI 兼容服务（llama.cpp / vLLM，端口 8080 / 8081）
    if local8081_ok and local8081_models:
        presets.append(
            AiModelPreset(
                id="local-openai-8081",
                label=f"{local8081_models[0]}（本地 8081 服务）",
                provider="local",
                llm_mode="local",
                llm_base_url="http://127.0.0.1:8081/v1",
                llm_model=local8081_models[0],
                recommended_timeout_sec=180,
                recommended_temperature=0.1,
                badge="本地 8081",
                description="本机 8081 端口实时探测到的 OpenAI 兼容推理服务（llama.cpp / vLLM）",
                online=True,
            )
        )
    if local8080_ok and local8080_models:
        presets.append(
            AiModelPreset(
                id="local-openai-8080",
                label=f"{local8080_models[0]}（本地 8080 服务）",
                provider="local",
                llm_mode="local",
                llm_base_url="http://127.0.0.1:8080/v1",
                llm_model=local8080_models[0],
                recommended_timeout_sec=180,
                recommended_temperature=0.1,
                badge="本地 8080",
                description="本机 8080 端口实时探测到的 OpenAI 兼容推理服务（llama.cpp / vLLM）",
                online=True,
            )
        )

    # 4. 常用云端 OpenAI 兼容 API 预设
    presets.extend(
        [
            AiModelPreset(
                id="api-deepseek",
                label="DeepSeek Chat（外部云端 API）",
                provider="api",
                llm_mode="api",
                llm_base_url="https://api.deepseek.com/v1",
                llm_model="deepseek-chat",
                recommended_timeout_sec=90,
                recommended_temperature=0.1,
                badge="云端 API",
                description="DeepSeek 官方 OpenAI 兼容接口（需配置 API Key，可开启敏感信息自动脱敏）",
                online=None,
            ),
            AiModelPreset(
                id="api-dashscope-qwen",
                label="通义千问 Qwen-Plus（阿里云百炼 API）",
                provider="api",
                llm_mode="api",
                llm_base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
                llm_model="qwen-plus",
                recommended_timeout_sec=90,
                recommended_temperature=0.1,
                badge="云端 API",
                description="阿里云百炼 DashScope 兼容接口（需配置 API Key）",
                online=None,
            ),
            AiModelPreset(
                id="api-openai",
                label="GPT-4o-mini（OpenAI 兼容 API）",
                provider="api",
                llm_mode="api",
                llm_base_url="https://api.openai.com/v1",
                llm_model="gpt-4o-mini",
                recommended_timeout_sec=90,
                recommended_temperature=0.1,
                badge="云端 API",
                description="标准 OpenAI API 或任意兼容中转服务（需配置 API Key）",
                online=None,
            ),
        ]
    )

    active_id: str | None = None
    for p in presets:
        if p.llm_base_url.rstrip("/") == cur_base and p.llm_model == cur_model:
            active_id = p.id
            break

    return AiModelPresetsResponse(presets=presets, active_preset_id=active_id)


# ==================== 2. 我方签约主体管理 ====================
@router.get("/settings/our-entities", response_model=list[OurEntityOut])
def list_our_entities(conn: sqlite3.Connection = Depends(get_db)) -> list[OurEntityOut]:
    rows = conn.execute(
        "SELECT * FROM our_entities WHERE is_active = 1 ORDER BY is_default DESC, id ASC"
    ).fetchall()
    return [_row_to_entity(r) for r in rows]


@router.post("/settings/our-entities", response_model=OurEntityOut, status_code=201)
def create_our_entity(
    payload: OurEntityCreate,
    conn: sqlite3.Connection = Depends(get_db),
) -> OurEntityOut:
    name = payload.name.strip()
    dup = conn.execute("SELECT id FROM our_entities WHERE name = ?", (name,)).fetchone()
    if dup:
        raise HTTPException(
            status_code=409,
            detail={"error_code": "ENTITY_DUPLICATE", "message": f"我方主体「{name}」已存在"},
        )
    if payload.is_default:
        conn.execute("UPDATE our_entities SET is_default = 0")
    cur = conn.execute(
        """
        INSERT INTO our_entities
            (name, short_name, tax_id, default_bank_name, default_bank_account, is_default, is_active)
        VALUES (?, ?, ?, ?, ?, ?, 1)
        """,
        (
            name,
            payload.short_name.strip(),
            payload.tax_id.strip(),
            payload.default_bank_name.strip(),
            payload.default_bank_account.strip(),
            1 if payload.is_default else 0,
        ),
    )
    row = conn.execute("SELECT * FROM our_entities WHERE id = ?", (cur.lastrowid,)).fetchone()
    write_audit_log(
        conn,
        action="settings.entity.create",
        entity_type="our_entity",
        entity_id=cur.lastrowid or 0,
        summary=f"新增我方签约主体：{name}",
    )
    return _row_to_entity(row)


@router.put("/settings/our-entities/{entity_id}", response_model=OurEntityOut)
def update_our_entity(
    entity_id: int,
    payload: OurEntityUpdate,
    conn: sqlite3.Connection = Depends(get_db),
) -> OurEntityOut:
    row = conn.execute("SELECT * FROM our_entities WHERE id = ? AND is_active = 1", (entity_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail={"error_code": "NOT_FOUND", "message": "我方主体不存在"})

    new_name = payload.name.strip() if payload.name is not None else row["name"]
    dup = conn.execute("SELECT id FROM our_entities WHERE name = ? AND id != ?", (new_name, entity_id)).fetchone()
    if dup:
        raise HTTPException(
            status_code=409,
            detail={"error_code": "ENTITY_DUPLICATE", "message": f"我方主体「{new_name}」已存在"},
        )

    is_default = row["is_default"]
    if payload.is_default is True:
        conn.execute("UPDATE our_entities SET is_default = 0")
        is_default = 1

    conn.execute(
        """
        UPDATE our_entities
        SET name = ?, short_name = ?, tax_id = ?, default_bank_name = ?,
            default_bank_account = ?, is_default = ?,
            updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
        WHERE id = ?
        """,
        (
            new_name,
            payload.short_name.strip() if payload.short_name is not None else row["short_name"],
            payload.tax_id.strip() if payload.tax_id is not None else row["tax_id"],
            payload.default_bank_name.strip() if payload.default_bank_name is not None else row["default_bank_name"],
            payload.default_bank_account.strip() if payload.default_bank_account is not None else row["default_bank_account"],
            is_default,
            entity_id,
        ),
    )
    updated = conn.execute("SELECT * FROM our_entities WHERE id = ?", (entity_id,)).fetchone()
    return _row_to_entity(updated)


@router.delete("/settings/our-entities/{entity_id}")
def delete_our_entity(entity_id: int, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    row = conn.execute("SELECT * FROM our_entities WHERE id = ? AND is_active = 1", (entity_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail={"error_code": "NOT_FOUND", "message": "我方主体不存在"})
    if row["is_default"]:
        raise HTTPException(
            status_code=400,
            detail={"error_code": "CANNOT_DELETE_DEFAULT", "message": "默认我方主体不能删除，请先将其他主体设为默认"},
        )
    ref_cnt = conn.execute(
        "SELECT COUNT(*) AS cnt FROM contracts WHERE our_entity_id = ?", (entity_id,)
    ).fetchone()["cnt"]
    if ref_cnt > 0:
        conn.execute("UPDATE our_entities SET is_active = 0 WHERE id = ?", (entity_id,))
    else:
        conn.execute("DELETE FROM our_entities WHERE id = ?", (entity_id,))
    return {"ok": True}


# ==================== 3. 企业审查红线规则库 ====================
@router.get("/settings/review-rules", response_model=ReviewRulesResponse)
def get_review_rules(conn: sqlite3.Connection = Depends(get_db)) -> ReviewRulesResponse:
    builtin = load_builtin_redlines()
    default_ids = [r["code"] for r in builtin if r.get("enabled_by_default", True)]
    stored = get_setting(
        conn,
        "review_rules",
        {
            "enabled_rule_ids": default_ids,
            "custom_preferences_text": DEFAULT_CUSTOM_PREFERENCES,
        },
    )
    enabled_set = set(stored.get("enabled_rule_ids", default_ids))
    items = [
        RedlineRuleItem(
            code=r["code"],
            name=r["name"],
            severity=r["severity"],
            type=r["type"],
            description=r.get("description", ""),
            enabled=r["code"] in enabled_set,
        )
        for r in builtin
    ]
    return ReviewRulesResponse(
        rules=items,
        custom_preferences_text=stored.get("custom_preferences_text", DEFAULT_CUSTOM_PREFERENCES),
    )


@router.put("/settings/review-rules", response_model=ReviewRulesResponse)
def update_review_rules(
    payload: ReviewRulesUpdateRequest,
    conn: sqlite3.Connection = Depends(get_db),
) -> ReviewRulesResponse:
    set_setting(
        conn,
        "review_rules",
        {
            "enabled_rule_ids": payload.enabled_rule_ids,
            "custom_preferences_text": payload.custom_preferences_text,
        },
    )
    write_audit_log(
        conn,
        action="settings.rules.update",
        entity_type="settings",
        entity_id="review_rules",
        summary=f"更新企业审查红线（启用 {len(payload.enabled_rule_ids)} 条内置规则）",
    )
    return get_review_rules(conn)


# ==================== 4. 本地安全密码锁 ====================
@router.get("/settings/security", response_model=SecuritySettingsResponse)
def get_security_settings(conn: sqlite3.Connection = Depends(get_db)) -> SecuritySettingsResponse:
    sec_cfg = get_setting(conn, "security_config", DEFAULT_SECURITY_CONFIG)
    total_bytes, file_count = get_data_storage_stats()
    return SecuritySettingsResponse(
        password_enabled=bool(sec_cfg.get("password_enabled", False)),
        has_password=bool(sec_cfg.get("password_hash", "")),
        session_ttl_hours=int(sec_cfg.get("session_ttl_hours", 12)),
        data_dir=str(get_data_dir()),
        total_data_bytes=total_bytes,
        file_count=file_count,
    )


@router.put("/settings/security", response_model=SecuritySettingsResponse)
def update_security_settings(
    payload: SecuritySettingsUpdateRequest,
    response: Response,
    conn: sqlite3.Connection = Depends(get_db),
) -> SecuritySettingsResponse:
    sec_cfg = get_setting(conn, "security_config", DEFAULT_SECURITY_CONFIG)
    old_hash = sec_cfg.get("password_hash", "")

    if payload.password_enabled and not old_hash and not payload.new_password:
        raise HTTPException(
            status_code=400,
            detail={"error_code": "PASSWORD_REQUIRED", "message": "首次启用本地访问密码时必须设置新密码（至少 4 位）"},
        )

    # 已启用密码时若修改密码或关闭密码，需校验当前密码
    if sec_cfg.get("password_enabled") and old_hash and (not payload.password_enabled or payload.new_password):
        if not payload.current_password or not verify_password(payload.current_password, old_hash):
            raise HTTPException(
                status_code=401,
                detail={"error_code": "INVALID_CURRENT_PASSWORD", "message": "当前密码校验失败"},
            )

    new_hash = hash_password(payload.new_password) if payload.new_password else old_hash
    updated = {
        "password_enabled": payload.password_enabled,
        "password_hash": new_hash,
        "session_ttl_hours": payload.session_ttl_hours,
    }
    set_setting(conn, "security_config", updated)

    if payload.password_enabled:
        token = create_session_token(ttl_hours=payload.session_ttl_hours)
        response.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=token,
            httponly=True,
            samesite="lax",
            max_age=payload.session_ttl_hours * 3600,
        )
    else:
        response.delete_cookie(SESSION_COOKIE_NAME)

    write_audit_log(
        conn,
        action="settings.security.update",
        entity_type="settings",
        entity_id="security",
        summary=f"{'启用' if payload.password_enabled else '关闭'}本地访问密码锁",
    )
    return get_security_settings(conn)


# ==================== 5. Phase 0 文档解析与去红章 OCR 诊断预览（支持多文件） ====================
@router.post("/parser/preview", response_model=ParsedDocumentPreview)
async def preview_parse_document(
    file: UploadFile | None = File(default=None),
    files: list[UploadFile] | None = File(default=None),
) -> ParsedDocumentPreview:
    collected = await read_upload_files(file, files)
    try:
        parsed, _, _ = await document_parser.parse_files(collected)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail={"error_code": "PARSE_FAILED", "message": str(exc)}) from exc

    return ParsedDocumentPreview(
        filename=parsed.filename,
        file_ext=parsed.file_ext,
        file_size_bytes=parsed.file_size_bytes,
        file_sha256=parsed.file_sha256,
        parser_engine=parsed.parser_engine,
        page_count=parsed.page_count,
        seal_detected=parsed.seal_detected,
        char_count=len(parsed.normalized_text),
        text_simhash=parsed.text_simhash,
        clauses=[ClauseSlice(**c) for c in parsed.clauses],
        normalized_text_preview=parsed.normalized_text[:2000],
    )
