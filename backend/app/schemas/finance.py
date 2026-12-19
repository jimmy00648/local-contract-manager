"""Phase 3 资金执行（付款申请/四重防线/收款登记）、三大财务台账与首页工作台 Schema。"""

from __future__ import annotations

from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field


# ==================== LLM 付款单抽取 Schema ====================
class PaymentScanLlmOutput(BaseModel):
    apply_date: str | None = None
    applicant: str = ""
    payee_name_raw: str = ""
    bank_name_raw: str = ""
    bank_account_raw: str = ""
    amount_yuan: Decimal = Decimal("0")
    referenced_contract_no: str = ""
    referenced_contract_title: str = ""
    purpose: str = ""
    milestone_hint: str = ""


# ==================== 四重风控校验 Schema ====================
class PaymentGuardrailAlert(BaseModel):
    code: Literal[
        "OVER_CONTRACT_LIMIT",
        "OVER_SCHEDULE_LIMIT",
        "PAYEE_NAME_MISMATCH",
        "BANK_ACCOUNT_MISMATCH",
        "SUSPECTED_DUPLICATE",
    ]
    level: Literal["rose", "amber"]
    title: str
    detail: str


class PaymentGuardrailCheckRequest(BaseModel):
    contract_id: int
    schedule_id: int | None = None
    amount_cents: int = Field(ge=0)
    payee_name_raw: str = ""
    bank_account_raw: str = ""
    apply_date: str = ""


class PaymentGuardrailCheckItem(BaseModel):
    key: Literal["contract_limit", "schedule_limit", "payee_account", "duplicate_check"]
    label: str
    status: Literal["passed", "pending_input", "skipped", "alert"]
    summary: str


class PaymentGuardrailResult(BaseModel):
    contract_id: int
    contract_title: str
    pricing_mode: str
    effective_amount_cents: int
    paid_cents: int
    inflight_cents: int
    current_amount_cents: int
    projected_cents: int
    progress_percent: int
    expected_payee_name: str = ""
    expected_bank_account: str = ""
    has_risk_alert: bool
    is_over_contract_limit: bool
    is_over_schedule_limit: bool
    is_account_mismatch: bool
    is_suspected_duplicate: bool
    alerts: list[PaymentGuardrailAlert] = Field(default_factory=list)
    checks: list[PaymentGuardrailCheckItem] = Field(default_factory=list)
    passed_check_count: int = 0
    pending_check_count: int = 0
    total_check_count: int = 4


class PaymentCandidateContract(BaseModel):
    contract_id: int
    contract_no: str
    title: str
    pricing_mode: str
    effective_amount_cents: int
    paid_cents: int
    inflight_cents: int
    payee_name: str
    bank_account: str
    score: float
    confidence: Literal["high", "medium", "low"] = "low"
    match_reasons: list[str] = Field(default_factory=list)


class PaymentScanResponse(BaseModel):
    scan_file_path: str
    scan_file_sha256: str
    parser_engine: str
    llm_used: bool = True
    llm_notice: str = ""

    apply_date: str
    applicant: str
    payee_name_raw: str
    bank_name_raw: str
    bank_account_raw: str
    amount_cents: int
    purpose: str
    referenced_contract_no: str = ""
    referenced_contract_title: str = ""

    matched_contract_id: int | None = None
    matched_schedule_id: int | None = None
    match_confidence: Literal["high", "medium", "low", "none"] = "none"
    match_status_message: str = ""
    candidates: list[PaymentCandidateContract] = Field(default_factory=list)
    guardrail: PaymentGuardrailResult | None = None


class PaymentCreateRequest(BaseModel):
    contract_id: int
    schedule_id: int | None = None
    applicant: str = ""
    apply_date: str
    amount_cents: int = Field(gt=0)
    payee_name_raw: str = Field(min_length=1)
    bank_name_raw: str = ""
    bank_account_raw: str = ""
    purpose: str = ""
    scan_file_path: str = ""
    scan_file_sha256: str = ""
    override_reason: str = ""


class PaymentStatusUpdateRequest(BaseModel):
    status: Literal["approved", "paid", "rejected"]
    paid_at: str | None = None
    note: str = ""


class PaymentApplicationOut(BaseModel):
    id: int
    apply_no: str
    contract_id: int
    contract_no: str
    contract_title: str
    schedule_id: int | None
    schedule_name: str = ""
    applicant: str
    apply_date: str
    amount_cents: int
    payee_name_raw: str
    bank_name_raw: str
    bank_account_raw: str
    purpose: str
    has_risk_alert: bool
    is_over_contract_limit: bool
    is_over_schedule_limit: bool
    is_account_mismatch: bool
    is_suspected_duplicate: bool
    alerts: list[PaymentGuardrailAlert] = Field(default_factory=list)
    override_reason: str
    status: str
    paid_at: str | None
    created_at: str


# ==================== 轻量收款登记 Schema ====================
class ReceiptCreateRequest(BaseModel):
    contract_id: int
    schedule_id: int | None = None
    amount_cents: int = Field(gt=0)
    received_at: str
    voucher_no: str = ""
    note: str = ""


class ReceiptRecordOut(BaseModel):
    id: int
    receipt_no: str
    contract_id: int
    contract_no: str
    contract_title: str
    schedule_id: int | None
    schedule_name: str = ""
    customer_name: str
    amount_cents: int
    received_at: str
    voucher_no: str
    note: str
    created_at: str


# ==================== 三大台账与首页工作台 Schema ====================
class ContractLedgerRow(BaseModel):
    id: int
    contract_no: str
    title: str
    our_entity_id: int | None
    our_entity_name: str
    direction: str
    is_multiparty: bool
    pricing_mode: str
    counterparty_names: str
    subject_matter: str
    original_amount_cents: int
    effective_amount_cents: int
    supplement_count: int
    executed_cents: int  # 付款合同=已实付；收款合同=已实收
    inflight_cents: int  # 付款在途待打款
    unallocated_receipt_cents: int = 0  # 收款合同中未绑定具体节点的回款金额
    remaining_cents: int | None  # 框架合同为 None
    progress_percent: int
    effective_date: str | None
    expiry_date: str | None
    has_pre_seal_approval: bool
    archived_with_diff_override: bool
    diff_override_reason: str
    status: str
    archived_version_id: int | None


class CashflowLedgerRow(BaseModel):
    record_type: Literal["payment", "receipt"]
    record_id: int
    doc_no: str
    biz_date: str
    contract_id: int
    contract_no: str
    contract_title: str
    our_entity_name: str
    counterparty_name: str
    amount_cents: int
    status: str
    has_risk_alert: bool
    override_reason: str = ""
    note: str = ""


class CounterpartyLedgerRow(BaseModel):
    counterparty_id: int
    name: str
    roles: list[Literal["vendor", "customer", "participant"]]
    contract_count: int
    payable_total_cents: int
    paid_cents: int
    payable_remaining_cents: int
    receivable_total_cents: int
    received_cents: int
    receivable_remaining_cents: int
    alert_count: int
    default_bank_account: str = ""
    needs_allocation_review: bool = False
    allocation_note: str = ""


class DashboardAlertItem(BaseModel):
    alert_type: Literal["payable_due", "receivable_due", "contract_expiry", "warranty_due", "overdue"]
    badge_label: str
    severity: Literal["rose", "amber", "emerald", "indigo"]
    contract_id: int
    schedule_id: int | None = None
    direction: str = ""
    contract_title: str
    counterparty_name: str
    due_date: str
    days_left: int
    amount_cents: int | None = None
    description: str


class DashboardSummaryResponse(BaseModel):
    active_contract_count: int
    active_effective_total_cents: int
    payable_remaining_cents: int
    inflight_payable_cents: int
    receivable_remaining_cents: int
    received_total_cents: int
    unallocated_receipt_total_cents: int = 0
    pending_review_count: int
    approved_pre_seal_count: int

    high_risk_identified_count: int
    tamper_blocked_count: int
    payment_alert_count: int

    upcoming_alerts: list[DashboardAlertItem] = Field(default_factory=list)
    pending_reviews: list[dict] = Field(default_factory=list)
