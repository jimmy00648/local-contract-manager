-- ============================================================
-- 契盾本地版智能合同管理系统 SQLite Schema v1.0
-- ============================================================

-- 1. 系统配置表
CREATE TABLE IF NOT EXISTS app_settings (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

-- 2. 我方签约主体表（支持多关联公司）
CREATE TABLE IF NOT EXISTS our_entities (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    short_name TEXT DEFAULT '',
    tax_id TEXT DEFAULT '',
    default_bank_name TEXT DEFAULT '',
    default_bank_account TEXT DEFAULT '',
    is_default INTEGER NOT NULL DEFAULT 0 CHECK (is_default IN (0, 1)),
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

-- 3. 外部客商主数据表（客户 / 供应商归一化）
CREATE TABLE IF NOT EXISTS counterparties (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    normalized_name TEXT NOT NULL,
    aliases_json TEXT NOT NULL DEFAULT '[]',
    tax_id TEXT DEFAULT '',
    default_bank_name TEXT DEFAULT '',
    default_bank_account TEXT DEFAULT '',
    contact_info TEXT DEFAULT '',
    notes TEXT DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
CREATE INDEX IF NOT EXISTS idx_counterparties_norm ON counterparties(normalized_name);

-- 4. 合同主表
CREATE TABLE IF NOT EXISTS contracts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    contract_no TEXT DEFAULT '',
    title TEXT NOT NULL,
    our_entity_id INTEGER REFERENCES our_entities(id),

    contract_category TEXT NOT NULL DEFAULT 'main'
        CHECK (contract_category IN ('main', 'supplement')),
    parent_contract_id INTEGER REFERENCES contracts(id) ON DELETE RESTRICT,

    status TEXT NOT NULL DEFAULT 'reviewing'
        CHECK (status IN (
            'reviewing',
            'pending_revision',
            'approved_pre_seal',
            'archived',
            'closed',
            'terminated'
        )),

    direction TEXT NOT NULL DEFAULT 'payable'
        CHECK (direction IN ('payable', 'receivable', 'bilateral', 'non_financial')),
    is_multiparty INTEGER NOT NULL DEFAULT 0 CHECK (is_multiparty IN (0, 1)),
    pricing_mode TEXT NOT NULL DEFAULT 'fixed_amount'
        CHECK (pricing_mode IN ('fixed_amount', 'framework_open')),
    currency TEXT NOT NULL DEFAULT 'CNY',
    tax_rate_percent REAL DEFAULT NULL,
    original_amount_cents INTEGER NOT NULL DEFAULT 0,
    effective_amount_cents INTEGER NOT NULL DEFAULT 0,
    subject_matter TEXT DEFAULT '',
    sign_date TEXT DEFAULT NULL,
    effective_date TEXT DEFAULT NULL,
    expiry_date TEXT DEFAULT NULL,
    warranty_end_date TEXT DEFAULT NULL,
    auto_renew_warning_date TEXT DEFAULT NULL,

    has_pre_seal_approval INTEGER NOT NULL DEFAULT 0 CHECK (has_pre_seal_approval IN (0, 1)),
    approved_pre_seal_version_id INTEGER DEFAULT NULL,
    archived_version_id INTEGER DEFAULT NULL,
    archived_with_diff_override INTEGER NOT NULL DEFAULT 0 CHECK (archived_with_diff_override IN (0, 1)),
    diff_override_reason TEXT DEFAULT '',

    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
CREATE INDEX IF NOT EXISTS idx_contracts_status ON contracts(status);
CREATE INDEX IF NOT EXISTS idx_contracts_no ON contracts(contract_no);
CREATE INDEX IF NOT EXISTS idx_contracts_parent ON contracts(parent_contract_id);
CREATE INDEX IF NOT EXISTS idx_contracts_expiry ON contracts(expiry_date);

-- 5. 合同多方主体明细表
CREATE TABLE IF NOT EXISTS contract_parties (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    contract_id INTEGER NOT NULL REFERENCES contracts(id) ON DELETE CASCADE,
    party_role TEXT NOT NULL,
    is_our_entity INTEGER NOT NULL DEFAULT 0 CHECK (is_our_entity IN (0, 1)),
    our_entity_id INTEGER REFERENCES our_entities(id),
    counterparty_id INTEGER REFERENCES counterparties(id),
    party_name_raw TEXT NOT NULL,
    bank_name TEXT DEFAULT '',
    bank_account TEXT DEFAULT '',
    is_designated_payee INTEGER NOT NULL DEFAULT 0 CHECK (is_designated_payee IN (0, 1)),
    sort_order INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_contract_parties_cid ON contract_parties(contract_id);
CREATE INDEX IF NOT EXISTS idx_contract_parties_cpid ON contract_parties(counterparty_id);

-- 6. 合同版本快照表
CREATE TABLE IF NOT EXISTS contract_versions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    contract_id INTEGER NOT NULL REFERENCES contracts(id) ON DELETE CASCADE,
    version_no INTEGER NOT NULL,
    stage TEXT NOT NULL CHECK (stage IN ('pre_seal', 'post_seal')),
    original_filename TEXT NOT NULL,
    file_path TEXT NOT NULL,
    file_ext TEXT NOT NULL,
    file_size_bytes INTEGER NOT NULL DEFAULT 0,
    file_sha256 TEXT NOT NULL,
    parser_engine TEXT NOT NULL,
    page_count INTEGER NOT NULL DEFAULT 1,
    seal_detected INTEGER DEFAULT NULL CHECK (seal_detected IN (0, 1)),
    raw_text TEXT NOT NULL DEFAULT '',
    normalized_text TEXT NOT NULL DEFAULT '',
    clauses_json TEXT NOT NULL DEFAULT '[]',
    review_meta_json TEXT NOT NULL DEFAULT '{}',
    text_simhash TEXT DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    UNIQUE (contract_id, stage, version_no)
);
CREATE INDEX IF NOT EXISTS idx_versions_contract ON contract_versions(contract_id);
CREATE INDEX IF NOT EXISTS idx_versions_sha256 ON contract_versions(file_sha256);

-- 7. 盖章前审查风险项表
CREATE TABLE IF NOT EXISTS review_risks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    version_id INTEGER NOT NULL REFERENCES contract_versions(id) ON DELETE CASCADE,
    source TEXT NOT NULL CHECK (source IN ('rule_engine', 'llm')),
    rule_code TEXT DEFAULT '',
    severity TEXT NOT NULL CHECK (severity IN ('high', 'medium', 'low')),
    clause_id TEXT DEFAULT '',
    clause_ref TEXT DEFAULT '',
    original_excerpt TEXT NOT NULL DEFAULT '',
    risk_desc TEXT NOT NULL,
    suggestion TEXT NOT NULL,
    user_action TEXT NOT NULL DEFAULT 'pending'
        CHECK (user_action IN ('pending', 'modify', 'ignore', 'resolved')),
    ignore_reason TEXT DEFAULT '',
    resolved_by_version_id INTEGER REFERENCES contract_versions(id),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
CREATE INDEX IF NOT EXISTS idx_risks_version ON review_risks(version_id);

-- 8. 合同智能比对报告表
CREATE TABLE IF NOT EXISTS diff_reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    contract_id INTEGER NOT NULL REFERENCES contracts(id) ON DELETE CASCADE,
    source_version_id INTEGER NOT NULL REFERENCES contract_versions(id),
    target_version_id INTEGER NOT NULL REFERENCES contract_versions(id),
    diff_type TEXT NOT NULL CHECK (diff_type IN ('pre_seal_revision', 'pre_vs_post_seal')),
    similarity_score REAL NOT NULL DEFAULT 0.0,
    substantive_count INTEGER NOT NULL DEFAULT 0,
    fillin_count INTEGER NOT NULL DEFAULT 0,
    noise_count INTEGER NOT NULL DEFAULT 0,
    diff_items_json TEXT NOT NULL DEFAULT '[]',
    user_decision TEXT NOT NULL DEFAULT 'pending'
        CHECK (user_decision IN ('pending', 'passed', 'cancelled', 'force_saved')),
    override_reason TEXT DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
CREATE INDEX IF NOT EXISTS idx_diff_contract ON diff_reports(contract_id);

-- 9. 收付款时间节点计划表
CREATE TABLE IF NOT EXISTS payment_schedules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    contract_id INTEGER NOT NULL REFERENCES contracts(id) ON DELETE CASCADE,
    seq_no INTEGER NOT NULL DEFAULT 1,
    milestone_name TEXT NOT NULL,
    ratio_percent REAL DEFAULT NULL,
    planned_amount_cents INTEGER NOT NULL DEFAULT 0,
    due_date TEXT DEFAULT NULL,
    trigger_condition TEXT DEFAULT '',
    status TEXT NOT NULL DEFAULT 'unpaid'
        CHECK (status IN ('unpaid', 'partial', 'paid')),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
CREATE INDEX IF NOT EXISTS idx_schedules_contract ON payment_schedules(contract_id);
CREATE INDEX IF NOT EXISTS idx_schedules_due ON payment_schedules(due_date);

-- 10. 付款申请表
CREATE TABLE IF NOT EXISTS payment_applications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    apply_no TEXT NOT NULL UNIQUE,
    contract_id INTEGER NOT NULL REFERENCES contracts(id) ON DELETE RESTRICT,
    schedule_id INTEGER REFERENCES payment_schedules(id) ON DELETE SET NULL,
    payee_counterparty_id INTEGER REFERENCES counterparties(id),

    applicant TEXT DEFAULT '',
    apply_date TEXT NOT NULL,
    amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),

    payee_name_raw TEXT NOT NULL DEFAULT '',
    bank_name_raw TEXT DEFAULT '',
    bank_account_raw TEXT DEFAULT '',
    purpose TEXT DEFAULT '',
    scan_file_path TEXT DEFAULT '',
    scan_file_sha256 TEXT DEFAULT '',

    has_risk_alert INTEGER NOT NULL DEFAULT 0 CHECK (has_risk_alert IN (0, 1)),
    is_over_contract_limit INTEGER NOT NULL DEFAULT 0 CHECK (is_over_contract_limit IN (0, 1)),
    is_over_schedule_limit INTEGER NOT NULL DEFAULT 0 CHECK (is_over_schedule_limit IN (0, 1)),
    is_account_mismatch INTEGER NOT NULL DEFAULT 0 CHECK (is_account_mismatch IN (0, 1)),
    is_suspected_duplicate INTEGER NOT NULL DEFAULT 0 CHECK (is_suspected_duplicate IN (0, 1)),
    alerts_json TEXT NOT NULL DEFAULT '[]',
    override_reason TEXT DEFAULT '',

    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'approved', 'paid', 'rejected')),
    paid_at TEXT DEFAULT NULL,
    bank_receipt_path TEXT DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
CREATE INDEX IF NOT EXISTS idx_payapp_contract ON payment_applications(contract_id);
CREATE INDEX IF NOT EXISTS idx_payapp_status ON payment_applications(status);
CREATE INDEX IF NOT EXISTS idx_payapp_date ON payment_applications(apply_date);

-- 11. 轻量收款登记表
CREATE TABLE IF NOT EXISTS receipt_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    receipt_no TEXT NOT NULL UNIQUE,
    contract_id INTEGER NOT NULL REFERENCES contracts(id) ON DELETE RESTRICT,
    schedule_id INTEGER REFERENCES payment_schedules(id) ON DELETE SET NULL,
    payer_counterparty_id INTEGER REFERENCES counterparties(id),
    amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
    received_at TEXT NOT NULL,
    voucher_no TEXT DEFAULT '',
    attachment_path TEXT DEFAULT '',
    note TEXT DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
CREATE INDEX IF NOT EXISTS idx_receipts_contract ON receipt_records(contract_id);

-- 12. 不可变审计日志表
CREATE TABLE IF NOT EXISTS audit_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    action TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    summary TEXT NOT NULL,
    detail_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
CREATE INDEX IF NOT EXISTS idx_audit_entity ON audit_logs(entity_type, entity_id);

-- 13. 全文检索虚表（FTS5）
CREATE VIRTUAL TABLE IF NOT EXISTS contracts_fts USING fts5(
    contract_id UNINDEXED,
    contract_no,
    title,
    party_names,
    subject_matter,
    full_text,
    tokenize = 'trigram'
);

-- 14. 后台异步处理任务表（支持进度条、断点状态留存与完成通知）
CREATE TABLE IF NOT EXISTS background_tasks (
    id TEXT PRIMARY KEY,
    task_type TEXT NOT NULL,
    title TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued'
        CHECK (status IN ('queued', 'running', 'completed', 'failed')),
    progress INTEGER NOT NULL DEFAULT 0 CHECK (progress >= 0 AND progress <= 100),
    stage_message TEXT NOT NULL DEFAULT '等待处理...',
    result_nav TEXT NOT NULL DEFAULT '',
    result_ref_id TEXT NOT NULL DEFAULT '',
    result_json TEXT NOT NULL DEFAULT '{}',
    error_message TEXT NOT NULL DEFAULT '',
    is_read INTEGER NOT NULL DEFAULT 0 CHECK (is_read IN (0, 1)),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    finished_at TEXT DEFAULT NULL
);
CREATE INDEX IF NOT EXISTS idx_tasks_status ON background_tasks(status);
CREATE INDEX IF NOT EXISTS idx_tasks_created ON background_tasks(created_at DESC);
