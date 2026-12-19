"""Phase 1 盖章前合同审批相关 Pydantic Schema（含 LLM 结构化输出契约）。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


# ==================== LLM 结构化输出 Schema ====================
class LlmRiskItem(BaseModel):
    severity: Literal["high", "medium", "low"]
    clause_id: str = Field(default="", description="对应条款切片的 clause_id，如 c2")
    clause_ref: str = Field(default="", description="条款定位标题")
    original_excerpt: str = Field(default="", description="引发风险的原文摘录，不超过120字")
    risk_desc: str = Field(description="面向财务/老板的大白话风险解释")
    suggestion: str = Field(description="可直接用于协商替换的修改建议")


class ContractReviewLlmOutput(BaseModel):
    inferred_title: str = Field(default="")
    inferred_direction: Literal["payable", "receivable", "bilateral", "non_financial"] = "payable"
    inferred_counterparty: str = Field(default="")
    executive_summary: str = Field(default="")
    risks: list[LlmRiskItem] = Field(default_factory=list)


class RecheckItemResult(BaseModel):
    risk_id: int
    is_resolved: bool
    recheck_comment: str = Field(default="")


class RevisionRecheckLlmOutput(BaseModel):
    summary: str = Field(default="")
    recheck_results: list[RecheckItemResult] = Field(default_factory=list)
    new_risks: list[LlmRiskItem] = Field(default_factory=list)


# ==================== API 请求 / 响应 Schema ====================
class ClauseItem(BaseModel):
    clause_id: str
    ref: str
    text: str


class DiffSegment(BaseModel):
    op: Literal["eq", "del", "ins"]
    text: str


class ClauseDiffItem(BaseModel):
    clause_id: str
    ref: str
    status: Literal["equal", "modified", "added", "removed"]
    old_text: str = ""
    new_text: str = ""
    segments: list[DiffSegment] = Field(default_factory=list)


class RevisionDiffOut(BaseModel):
    id: int
    source_version_no: int
    target_version_no: int
    similarity_score: float
    changed_clause_count: int
    items: list[ClauseDiffItem]


class ReviewRiskOut(BaseModel):
    id: int
    version_id: int
    source: Literal["rule_engine", "llm"]
    rule_code: str = ""
    severity: Literal["high", "medium", "low"]
    clause_id: str = ""
    clause_ref: str = ""
    original_excerpt: str = ""
    risk_desc: str
    suggestion: str
    user_action: Literal["pending", "modify", "ignore", "resolved"]
    ignore_reason: str = ""
    resolved_by_version_id: int | None = None
    updated_at: str


class ReviewVersionSummary(BaseModel):
    id: int
    version_no: int
    original_filename: str
    parser_engine: str
    page_count: int
    file_sha256: str
    created_at: str


class PossibleParentReview(BaseModel):
    contract_id: int
    title: str
    latest_version_no: int
    similarity: float


class ReviewQueueItem(BaseModel):
    contract_id: int
    title: str
    our_entity_id: int | None
    our_entity_name: str
    counterparty_name: str
    direction: Literal["payable", "receivable", "bilateral", "non_financial"]
    status: str
    latest_version_no: int
    pending_risk_count: int
    modify_risk_count: int
    ignored_risk_count: int
    resolved_risk_count: int
    total_risk_count: int
    updated_at: str


class ReviewBatchFailure(BaseModel):
    batch_index: int
    clause_range: str
    error: str = ""


class ReviewExecutionMeta(BaseModel):
    rule_engine_done: bool = True
    rule_hit_count: int = 0
    llm_status: Literal["completed", "partial", "failed", "skipped"] = "skipped"
    total_clauses: int = 0
    llm_covered_clauses: int = 0
    llm_batch_count: int = 0
    llm_failed_batches: list[ReviewBatchFailure] = Field(default_factory=list)
    llm_notice: str = ""


class ReviewDetailResponse(BaseModel):
    contract_id: int
    title: str
    our_entity_id: int | None
    our_entity_name: str
    counterparty_name: str
    direction: Literal["payable", "receivable", "bilateral", "non_financial"]
    status: str
    latest_version_id: int
    latest_version_no: int
    versions: list[ReviewVersionSummary]
    clauses: list[ClauseItem]
    risks: list[ReviewRiskOut]
    latest_diff: RevisionDiffOut | None = None
    can_approve: bool
    approve_block_reason: str = ""
    llm_used: bool = True
    llm_notice: str = ""
    review_meta: ReviewExecutionMeta = Field(default_factory=ReviewExecutionMeta)
    possible_parent_reviews: list[PossibleParentReview] = Field(default_factory=list)


class RiskActionUpdateRequest(BaseModel):
    user_action: Literal["pending", "modify", "ignore"]
    ignore_reason: str = ""


class ApprovePreSealRequest(BaseModel):
    confirm_note: str = ""
