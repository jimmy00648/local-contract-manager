"""系统健康、鉴权、设置、我方主体、红线规则、备份与文档解析预览 Schema。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class HealthResponse(BaseModel):
    status: Literal["ok"] = "ok"
    db_ok: bool
    llm_mode: str
    llm_model: str
    ocr_engine: str
    password_enabled: bool
    authenticated: bool
    data_dir: str
    db_size_bytes: int


class LoginRequest(BaseModel):
    password: str = Field(min_length=1)


class AuthStatusResponse(BaseModel):
    password_enabled: bool
    authenticated: bool


class AiSettingsResponse(BaseModel):
    llm_mode: Literal["api", "local"]
    llm_base_url: str
    llm_model: str
    llm_api_key_masked: str
    llm_has_key: bool
    llm_temperature: float = 0.1
    llm_timeout_sec: int = 90
    mask_pii: bool = False

    ocr_engine: Literal["rapidocr", "vlm", "paddleocr"]
    remove_red_stamp: bool = True
    detect_seal: bool = True
    vlm_base_url: str = ""
    vlm_model: str = ""
    vlm_api_key_masked: str = ""
    vlm_has_key: bool = False


class AiSettingsUpdateRequest(BaseModel):
    llm_mode: Literal["api", "local"] = "api"
    llm_base_url: str = Field(min_length=1)
    llm_model: str = Field(min_length=1)
    llm_api_key: str | None = None  # None 表示保留已有密钥；"" 表示清空
    llm_temperature: float = Field(default=0.1, ge=0.0, le=1.0)
    llm_timeout_sec: int = Field(default=90, ge=5, le=600)
    mask_pii: bool = False

    ocr_engine: Literal["rapidocr", "vlm", "paddleocr"] = "rapidocr"
    remove_red_stamp: bool = True
    detect_seal: bool = True
    vlm_base_url: str = ""
    vlm_model: str = ""
    vlm_api_key: str | None = None


class AiTestRequest(BaseModel):
    llm_mode: Literal["api", "local"] | None = None
    llm_base_url: str | None = None
    llm_model: str | None = None
    llm_api_key: str | None = None


class AiTestResponse(BaseModel):
    ok: bool
    latency_ms: int
    model: str
    message: str
    sample_reply: str = ""


class AiModelPreset(BaseModel):
    id: str
    label: str
    provider: Literal["ollama", "local", "api"]
    llm_mode: Literal["api", "local"]
    llm_base_url: str
    llm_model: str
    recommended_timeout_sec: int = 120
    recommended_temperature: float = 0.1
    badge: str = ""
    description: str = ""
    online: bool | None = None


class AiModelPresetsResponse(BaseModel):
    presets: list[AiModelPreset]
    active_preset_id: str | None = None


class OurEntityBase(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    short_name: str = Field(default="", max_length=60)
    tax_id: str = Field(default="", max_length=60)
    default_bank_name: str = Field(default="", max_length=120)
    default_bank_account: str = Field(default="", max_length=80)
    is_default: bool = False


class OurEntityCreate(OurEntityBase):
    pass


class OurEntityUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    short_name: str | None = Field(default=None, max_length=60)
    tax_id: str | None = Field(default=None, max_length=60)
    default_bank_name: str | None = Field(default=None, max_length=120)
    default_bank_account: str | None = Field(default=None, max_length=80)
    is_default: bool | None = None


class OurEntityOut(OurEntityBase):
    id: int
    is_active: bool
    created_at: str


class RedlineRuleItem(BaseModel):
    code: str
    name: str
    severity: Literal["high", "medium", "low"]
    type: str
    description: str
    enabled: bool


class ReviewRulesResponse(BaseModel):
    rules: list[RedlineRuleItem]
    custom_preferences_text: str


class ReviewRulesUpdateRequest(BaseModel):
    enabled_rule_ids: list[str]
    custom_preferences_text: str = ""


class SecuritySettingsResponse(BaseModel):
    password_enabled: bool
    has_password: bool
    session_ttl_hours: int
    data_dir: str
    total_data_bytes: int
    file_count: int


class SecuritySettingsUpdateRequest(BaseModel):
    password_enabled: bool
    new_password: str | None = Field(default=None, min_length=4, max_length=100)
    current_password: str | None = None
    session_ttl_hours: int = Field(default=12, ge=1, le=168)


class ClauseSlice(BaseModel):
    clause_id: str
    ref: str
    text: str


class ParsedDocumentPreview(BaseModel):
    filename: str
    file_ext: str
    file_size_bytes: int
    file_sha256: str
    parser_engine: str
    page_count: int
    seal_detected: bool | None
    char_count: int
    text_simhash: str
    clauses: list[ClauseSlice]
    normalized_text_preview: str


class BackupRestoreResponse(BaseModel):
    ok: bool
    restored_files_count: int
    db_size_bytes: int
    previous_backup_dir: str
    message: str
