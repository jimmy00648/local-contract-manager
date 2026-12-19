"""Phase 2 合同归档、双阶段防篡改比对与结构化要素抽取 Schema。"""

from __future__ import annotations

from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field


# ==================== LLM 结构化输出 Schema ====================
class TriageDecisionItem(BaseModel):
    block_id: str
    category: Literal["substantive", "fillin", "noise"]
    title: str = Field(default="")
    reason: str = Field(default="")


class DiffTriageLlmOutput(BaseModel):
    summary: str = Field(default="")
    decisions: list[TriageDecisionItem] = Field(default_factory=list)


class ExtractedPartyLlm(BaseModel):
    party_role: str = Field(default="相对方")
    party_name: str
    is_our_entity: bool = False
    matched_our_entity_id: int | None = None
    bank_name: str = ""
    bank_account: str = ""
    is_designated_payee: bool = False


class ExtractedScheduleLlm(BaseModel):
    seq_no: int = 1
    milestone_name: str
    ratio_percent: float | None = None
    planned_amount_yuan: Decimal = Decimal("0")
    due_date: str | None = None
    trigger_condition: str = ""


class ContractExtractionLlmOutput(BaseModel):
    contract_no: str = ""
    title: str = ""
    contract_category: Literal["main", "supplement"] = "main"
    suspected_parent_contract_no_or_title: str = ""
    direction: Literal["payable", "receivable", "bilateral", "non_financial"] = "payable"
    is_multiparty: bool = False
    pricing_mode: Literal["fixed_amount", "framework_open"] = "fixed_amount"
    currency: str = "CNY"
    tax_rate_percent: float | None = None
    amount_yuan: Decimal = Decimal("0")
    subject_matter: str = ""
    sign_date: str | None = None
    effective_date: str | None = None
    expiry_date: str | None = None
    warranty_end_date: str | None = None
    parties: list[ExtractedPartyLlm] = Field(default_factory=list)
    schedules: list[ExtractedScheduleLlm] = Field(default_factory=list)


# ==================== API 请求 / 响应 Schema ====================
class PreSealCandidate(BaseModel):
    contract_id: int
    title: str
    contract_no: str = ""
    counterparty_name: str = ""
    approved_version_no: int
    score: float
    status: str = "approved_pre_seal"


class SmartDiffItemOut(BaseModel):
    block_id: str
    clause_id: str
    ref: str
    category: Literal["substantive", "fillin", "noise"]
    title: str
    reason: str
    old_text: str = ""
    new_text: str = ""
    segments: list[dict[str, str]] = Field(default_factory=list)


class SmartDiffReportOut(BaseModel):
    similarity_score: float
    has_substantive_diff: bool
    substantive_count: int
    fillin_count: int
    noise_count: int
    summary: str = ""
    items: list[SmartDiffItemOut] = Field(default_factory=list)


class ArchiveInspectResponse(BaseModel):
    staging_id: str
    filename: str
    parser_engine: str
    page_count: int
    seal_detected: bool | None
    matched_contract_id: int | None
    matched_contract_title: str = ""
    matched_candidates: list[PreSealCandidate] = Field(default_factory=list)
    unapproved_candidates: list[PreSealCandidate] = Field(default_factory=list)
    ocr_char_count: int = 0
    ocr_text_preview: str = ""
    prefetch_status: Literal["idle", "running", "ready", "failed"] = "idle"
    diff_report: SmartDiffReportOut | None = None
    llm_used: bool = True
    llm_notice: str = ""


class ArchiveRematchRequest(BaseModel):
    pre_seal_contract_id: int | None = None


class ArchiveCancelRequest(BaseModel):
    note: str = ""


class ArchiveExtractRequest(BaseModel):
    override_diff: bool = False
    override_reason: str = ""
    skip_ai: bool = False


class ArchivePartyInput(BaseModel):
    party_role: str = Field(min_length=1, max_length=60)
    party_name_raw: str = Field(min_length=1, max_length=200)
    is_our_entity: bool = False
    our_entity_id: int | None = None
    bank_name: str = ""
    bank_account: str = ""
    is_designated_payee: bool = False


class ArchiveScheduleInput(BaseModel):
    id: int | None = None
    seq_no: int = 1
    milestone_name: str = Field(min_length=1, max_length=120)
    ratio_percent: float | None = None
    planned_amount_cents: int = 0
    executed_amount_cents: int = 0
    remaining_amount_cents: int | None = None
    status: str = "unpaid"
    due_date: str | None = None
    trigger_condition: str = ""


class MainContractOption(BaseModel):
    id: int
    contract_no: str
    title: str
    effective_amount_cents: int
    direction: str


class ArchiveExtractFormResponse(BaseModel):
    staging_id: str
    has_pre_seal_approval: bool
    archived_with_diff_override: bool
    diff_override_reason: str = ""
    seal_detected: bool | None = None
    llm_used: bool = True
    llm_notice: str = ""

    contract_no: str = ""
    title: str
    our_entity_id: int | None = None
    contract_category: Literal["main", "supplement"] = "main"
    parent_contract_id: int | None = None
    direction: Literal["payable", "receivable", "bilateral", "non_financial"] = "payable"
    is_multiparty: bool = False
    pricing_mode: Literal["fixed_amount", "framework_open"] = "fixed_amount"
    currency: str = "CNY"
    tax_rate_percent: float | None = None
    original_amount_cents: int = 0
    amount_change_direction: Literal["increase", "decrease", "conflict", "none"] | None = None
    amount_direction_conflict: bool = False
    amount_direction_conflict_reason: str = ""
    subject_matter: str = ""
    sign_date: str | None = None
    effective_date: str | None = None
    expiry_date: str | None = None
    warranty_end_date: str | None = None

    parties: list[ArchivePartyInput] = Field(default_factory=list)
    schedules: list[ArchiveScheduleInput] = Field(default_factory=list)
    main_contract_options: list[MainContractOption] = Field(default_factory=list)


class ArchiveCommitRequest(BaseModel):
    contract_no: str = ""
    title: str = Field(min_length=1, max_length=200)
    our_entity_id: int | None = None
    contract_category: Literal["main", "supplement"] = "main"
    parent_contract_id: int | None = None
    direction: Literal["payable", "receivable", "bilateral", "non_financial"] = "payable"
    is_multiparty: bool = False
    pricing_mode: Literal["fixed_amount", "framework_open"] = "fixed_amount"
    currency: str = "CNY"
    tax_rate_percent: float | None = None
    original_amount_cents: int = 0
    subject_matter: str = ""
    sign_date: str | None = None
    effective_date: str | None = None
    expiry_date: str | None = None
    warranty_end_date: str | None = None
    parties: list[ArchivePartyInput] = Field(default_factory=list)
    schedules: list[ArchiveScheduleInput] = Field(default_factory=list)


class ArchivedContractSummary(BaseModel):
    id: int
    contract_no: str
    title: str
    our_entity_id: int | None
    our_entity_name: str
    contract_category: str
    parent_contract_id: int | None
    status: str
    direction: str
    is_multiparty: bool
    pricing_mode: str
    original_amount_cents: int
    effective_amount_cents: int
    subject_matter: str
    effective_date: str | None
    expiry_date: str | None
    has_pre_seal_approval: bool
    archived_with_diff_override: bool
    diff_override_reason: str
    supplement_count: int = 0
    counterparty_names: str = ""
    archived_version_id: int | None = None
    created_at: str


class ArchivedContractDetail(ArchivedContractSummary):
    currency: str
    tax_rate_percent: float | None
    sign_date: str | None
    warranty_end_date: str | None
    parties: list[ArchivePartyInput]
    schedules: list[ArchiveScheduleInput]
    supplements: list[ArchivedContractSummary] = Field(default_factory=list)
    diff_report: SmartDiffReportOut | None = None
    unallocated_receipt_cents: int = 0
