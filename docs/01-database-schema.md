# 01 · SQLite 数据库详细设计与 DDL 规范

## 1. 数据库运行约定

1. **数据库文件路径**：`./data/contract.db`（由环境变量 `DATA_DIR` 控制，默认 `./data`）。
2. **连接初始化 PRAGMA（每次建立连接必须执行）**：
   ```sql
   PRAGMA journal_mode = WAL;
   PRAGMA synchronous = NORMAL;
   PRAGMA foreign_keys = ON;
   PRAGMA busy_timeout = 5000;
   PRAGMA temp_store = MEMORY;
   ```
3. **金额存储铁律**：所有金额列均为 `INTEGER`（SQLite 64 位有符号整型），单位为**人民币分（`*_cents`）**，例如 `¥300,000.00` 存为 `30000000`。支持负数仅限于补充协议变更额（`original_amount_cents` 可为负表示减项）。
4. **时间存储规范**：日期列使用 ISO-8601 `YYYY-MM-DD` 文本；时间戳列使用本地或 UTC ISO-8601 `YYYY-MM-DDTHH:MM:SSZ` 文本。

---

## 2. 表清单与职责概览

| 序号 | 表名 | 职责 |
| :--- | :--- | :--- |
| 1 | `app_settings` | 系统配置项（LLM/OCR 配置、审查偏好、本地密码锁哈希等，KV JSON 结构） |
| 2 | `our_entities` | 我方签约主体表（支持主公司 + 多个子公司/关联公司） |
| 3 | `counterparties` | 外部客商主数据表（供应商/客户归一化、别名、约定收款银行信息） |
| 4 | `contracts` | 合同主表（贯通审批态与归档态，支持补充协议挂载与框架合同模式） |
| 5 | `contract_parties` | 合同多方主体明细表（1-to-N，原生支持两方/三方/多方合同） |
| 6 | `contract_versions` | 合同版本快照表（盖章前 `v1/v2...` 与盖章后 `post_seal` 扫描件原文与条款切片） |
| 7 | `review_risks` | 盖章前审查风险项与用户处置记录（修改/忽略/v2复核已解决） |
| 8 | `diff_reports` | 版本比对与盖章前后防篡改比对报告（三色分级结果与强存留痕） |
| 9 | `payment_schedules` | 归档合同收付款时间节点计划表 |
| 10 | `payment_applications` | 付款申请单记录表（OCR 原始识别值、四重风控告警、特批理由、实付状态） |
| 11 | `receipt_records` | 轻量收款登记表（用于收款合同回款核销与客户台账计算） |
| 12 | `audit_logs` | 关键财务与风控操作不可变审计日志 |
| 13 | `contracts_fts` | SQLite FTS5 全文检索虚表（支持标题、编号、客商、标的物与正文检索） |

---

## 3. 完整可执行 SQLite DDL（`schema_v1.sql`）

```sql
-- ============================================================
-- 1. 系统配置表
-- ============================================================
CREATE TABLE IF NOT EXISTS app_settings (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

-- 预置键说明：
-- 'llm_config'        : {"mode":"api|local","base_url":"...","model":"...","api_key_enc":"...","temperature":0.1,"timeout_sec":90,"mask_pii":false}
-- 'ocr_config'        : {"engine":"rapidocr|vlm|paddleocr","remove_red_stamp":true,"detect_seal":true,"vlm_base_url":"","vlm_model":"","vlm_api_key_enc":""}
-- 'review_rules'      : {"enabled_rule_ids":["R01","R02",...],"custom_preferences_text":"..."}
-- 'security_config'   : {"password_enabled":false,"password_hash":"","session_ttl_hours":12}

-- ============================================================
-- 2. 我方签约主体表（支持多关联公司）
-- ============================================================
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

-- ============================================================
-- 3. 外部客商主数据表（客户 / 供应商归一化）
-- ============================================================
CREATE TABLE IF NOT EXISTS counterparties (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    normalized_name TEXT NOT NULL,          -- 去空格、括号统一全半角后的查重名
    aliases_json TEXT NOT NULL DEFAULT '[]',-- JSON 数组：历史曾用名或简称
    tax_id TEXT DEFAULT '',
    default_bank_name TEXT DEFAULT '',
    default_bank_account TEXT DEFAULT '',
    contact_info TEXT DEFAULT '',
    notes TEXT DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
CREATE INDEX IF NOT EXISTS idx_counterparties_norm ON counterparties(normalized_name);

-- ============================================================
-- 4. 合同主表
-- ============================================================
CREATE TABLE IF NOT EXISTS contracts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    contract_no TEXT DEFAULT '',            -- 合同编号（归档前可为空，归档时可提取/手工补填）
    title TEXT NOT NULL,
    our_entity_id INTEGER REFERENCES our_entities(id),

    -- 主合同 vs 补充协议挂载
    contract_category TEXT NOT NULL DEFAULT 'main'
        CHECK (contract_category IN ('main', 'supplement')),
    parent_contract_id INTEGER REFERENCES contracts(id) ON DELETE RESTRICT,

    -- 全生命周期状态机
    status TEXT NOT NULL DEFAULT 'reviewing'
        CHECK (status IN (
            'reviewing',          -- 盖章前审阅中
            'pending_revision',   -- 存在“去修改”项，已锁快照待传新版
            'approved_pre_seal',  -- 盖章前审批通过，锁定待盖章终稿
            'archived',           -- 已盖章归档履约中
            'closed',             -- 已完结/结清
            'terminated'          -- 提前终止/作废
        )),

    -- 商务与财务核心属性
    direction TEXT NOT NULL DEFAULT 'payable'
        CHECK (direction IN ('payable', 'receivable', 'bilateral', 'non_financial')),
    is_multiparty INTEGER NOT NULL DEFAULT 0 CHECK (is_multiparty IN (0, 1)),
    pricing_mode TEXT NOT NULL DEFAULT 'fixed_amount'
        CHECK (pricing_mode IN ('fixed_amount', 'framework_open')),
    currency TEXT NOT NULL DEFAULT 'CNY',
    tax_rate_percent REAL DEFAULT NULL,     -- 如 13.0, 6.0, 9.0, 0.0
    original_amount_cents INTEGER NOT NULL DEFAULT 0,   -- 本合同/本补充协议金额（分）
    effective_amount_cents INTEGER NOT NULL DEFAULT 0,  -- 主合同最新生效总额（含已归档补充协议汇总，分）
    subject_matter TEXT DEFAULT '',
    sign_date TEXT DEFAULT NULL,
    effective_date TEXT DEFAULT NULL,
    expiry_date TEXT DEFAULT NULL,
    warranty_end_date TEXT DEFAULT NULL,
    auto_renew_warning_date TEXT DEFAULT NULL,

    -- 合规留痕标记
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

-- ============================================================
-- 5. 合同多方主体明细表（原生支持两方/三方/多方）
-- ============================================================
CREATE TABLE IF NOT EXISTS contract_parties (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    contract_id INTEGER NOT NULL REFERENCES contracts(id) ON DELETE CASCADE,
    party_role TEXT NOT NULL,               -- 甲方 / 乙方 / 丙方 / 担保方 / 指定收款方
    is_our_entity INTEGER NOT NULL DEFAULT 0 CHECK (is_our_entity IN (0, 1)),
    our_entity_id INTEGER REFERENCES our_entities(id),
    counterparty_id INTEGER REFERENCES counterparties(id),
    party_name_raw TEXT NOT NULL,           -- 合同文本上的原始全称
    bank_name TEXT DEFAULT '',              -- 合同约定的收款开户行（防诈基准）
    bank_account TEXT DEFAULT '',           -- 合同约定的收款账号（防诈基准）
    is_designated_payee INTEGER NOT NULL DEFAULT 0 CHECK (is_designated_payee IN (0, 1)),
    sort_order INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_contract_parties_cid ON contract_parties(contract_id);
CREATE INDEX IF NOT EXISTS idx_contract_parties_cpid ON contract_parties(counterparty_id);

-- ============================================================
-- 6. 合同版本快照表（含盖章前多轮与盖章后扫描件）
-- ============================================================
CREATE TABLE IF NOT EXISTS contract_versions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    contract_id INTEGER NOT NULL REFERENCES contracts(id) ON DELETE CASCADE,
    version_no INTEGER NOT NULL,            -- 1, 2, 3...
    stage TEXT NOT NULL CHECK (stage IN ('pre_seal', 'post_seal')),
    original_filename TEXT NOT NULL,
    file_path TEXT NOT NULL,                -- 相对 ./data/files/ 的路径
    file_ext TEXT NOT NULL,                 -- docx / pdf / png / jpg
    file_size_bytes INTEGER NOT NULL DEFAULT 0,
    file_sha256 TEXT NOT NULL,
    parser_engine TEXT NOT NULL,            -- python-docx / pymupdf / rapidocr / vlm / paddleocr
    page_count INTEGER NOT NULL DEFAULT 1,
    seal_detected INTEGER DEFAULT NULL CHECK (seal_detected IN (0, 1)), -- 盖章件是否检测到红章
    raw_text TEXT NOT NULL DEFAULT '',
    normalized_text TEXT NOT NULL DEFAULT '',
    clauses_json TEXT NOT NULL DEFAULT '[]',-- [{"clause_id":"c1","ref":"第一条","title":"...","text":"..."}]
    text_simhash TEXT DEFAULT '',           -- 64位 SimHash，用于快速召回候选待盖章合同
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    UNIQUE (contract_id, stage, version_no)
);
CREATE INDEX IF NOT EXISTS idx_versions_contract ON contract_versions(contract_id);
CREATE INDEX IF NOT EXISTS idx_versions_sha256 ON contract_versions(file_sha256);

-- ============================================================
-- 7. 盖章前审查风险项表
-- ============================================================
CREATE TABLE IF NOT EXISTS review_risks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    version_id INTEGER NOT NULL REFERENCES contract_versions(id) ON DELETE CASCADE,
    source TEXT NOT NULL CHECK (source IN ('rule_engine', 'llm')),
    rule_code TEXT DEFAULT '',              -- 规则引擎命中时记录如 R01
    severity TEXT NOT NULL CHECK (severity IN ('high', 'medium', 'low')),
    clause_id TEXT DEFAULT '',              -- 关联 clauses_json 中的 clause_id
    clause_ref TEXT DEFAULT '',             -- 如 “第二条 付款方式”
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

-- ============================================================
-- 8. 合同智能比对报告表（v1->v2 修订比对 & 盖章前后防篡改比对）
-- ============================================================
CREATE TABLE IF NOT EXISTS diff_reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    contract_id INTEGER NOT NULL REFERENCES contracts(id) ON DELETE CASCADE,
    source_version_id INTEGER NOT NULL REFERENCES contract_versions(id),
    target_version_id INTEGER NOT NULL REFERENCES contract_versions(id),
    diff_type TEXT NOT NULL CHECK (diff_type IN ('pre_seal_revision', 'pre_vs_post_seal')),
    similarity_score REAL NOT NULL DEFAULT 0.0,
    substantive_count INTEGER NOT NULL DEFAULT 0,   -- 🔴 实质性差异数
    fillin_count INTEGER NOT NULL DEFAULT 0,        -- 🟡 签署补填数
    noise_count INTEGER NOT NULL DEFAULT 0,         -- ⚪ 排版/OCR 噪点数
    diff_items_json TEXT NOT NULL DEFAULT '[]',
    user_decision TEXT NOT NULL DEFAULT 'pending'
        CHECK (user_decision IN ('pending', 'passed', 'cancelled', 'force_saved')),
    override_reason TEXT DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
CREATE INDEX IF NOT EXISTS idx_diff_contract ON diff_reports(contract_id);

-- ============================================================
-- 9. 收付款时间节点计划表
-- ============================================================
CREATE TABLE IF NOT EXISTS payment_schedules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    contract_id INTEGER NOT NULL REFERENCES contracts(id) ON DELETE CASCADE,
    seq_no INTEGER NOT NULL DEFAULT 1,
    milestone_name TEXT NOT NULL,           -- 如：第1期 · 预付款 (30%)
    ratio_percent REAL DEFAULT NULL,
    planned_amount_cents INTEGER NOT NULL DEFAULT 0,
    due_date TEXT DEFAULT NULL,             -- 预计收付款日期 YYYY-MM-DD
    trigger_condition TEXT DEFAULT '',      -- 如：验收合格并收到 13% 专票后 15 日内
    status TEXT NOT NULL DEFAULT 'unpaid'
        CHECK (status IN ('unpaid', 'partial', 'paid')),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
CREATE INDEX IF NOT EXISTS idx_schedules_contract ON payment_schedules(contract_id);
CREATE INDEX IF NOT EXISTS idx_schedules_due ON payment_schedules(due_date);

-- ============================================================
-- 10. 付款申请表（扫描录单 + 四重防线 + 实付核销）
-- ============================================================
CREATE TABLE IF NOT EXISTS payment_applications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    apply_no TEXT NOT NULL UNIQUE,          -- 自动生成如 PAY-20261128-001
    contract_id INTEGER NOT NULL REFERENCES contracts(id) ON DELETE RESTRICT,
    schedule_id INTEGER REFERENCES payment_schedules(id) ON DELETE SET NULL,
    payee_counterparty_id INTEGER REFERENCES counterparties(id),

    applicant TEXT DEFAULT '',
    apply_date TEXT NOT NULL,
    amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),

    -- 单据 OCR 原始识别字段（留证防篡改）
    payee_name_raw TEXT NOT NULL DEFAULT '',
    bank_name_raw TEXT DEFAULT '',
    bank_account_raw TEXT DEFAULT '',
    purpose TEXT DEFAULT '',
    scan_file_path TEXT DEFAULT '',
    scan_file_sha256 TEXT DEFAULT '',

    -- 四重风控结果
    has_risk_alert INTEGER NOT NULL DEFAULT 0 CHECK (has_risk_alert IN (0, 1)),
    is_over_contract_limit INTEGER NOT NULL DEFAULT 0 CHECK (is_over_contract_limit IN (0, 1)),
    is_over_schedule_limit INTEGER NOT NULL DEFAULT 0 CHECK (is_over_schedule_limit IN (0, 1)),
    is_account_mismatch INTEGER NOT NULL DEFAULT 0 CHECK (is_account_mismatch IN (0, 1)),
    is_suspected_duplicate INTEGER NOT NULL DEFAULT 0 CHECK (is_suspected_duplicate IN (0, 1)),
    alerts_json TEXT NOT NULL DEFAULT '[]',
    override_reason TEXT DEFAULT '',

    -- 执行状态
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

-- ============================================================
-- 11. 轻量收款登记表
-- ============================================================
CREATE TABLE IF NOT EXISTS receipt_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    receipt_no TEXT NOT NULL UNIQUE,        -- 如 REC-20261128-001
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

-- ============================================================
-- 12. 不可变审计日志表
-- ============================================================
CREATE TABLE IF NOT EXISTS audit_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    action TEXT NOT NULL,                   -- e.g. review.ignore_risk / review.approve / archive.force_save / payment.override_submit / payment.mark_paid / backup.export
    entity_type TEXT NOT NULL,              -- contract / payment_application / receipt / settings
    entity_id TEXT NOT NULL,
    summary TEXT NOT NULL,
    detail_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
CREATE INDEX IF NOT EXISTS idx_audit_entity ON audit_logs(entity_type, entity_id);

-- ============================================================
-- 13. 全文检索虚表（FTS5）
-- ============================================================
CREATE VIRTUAL TABLE IF NOT EXISTS contracts_fts USING fts5(
    contract_id UNINDEXED,
    contract_no,
    title,
    party_names,
    subject_matter,
    full_text,
    tokenize = 'trigram'
);
```

---

## 4. 关键事务与衍生财务口径规范

1. **补充协议挂载事务（强一致更新主合同生效总额）**：
   当一份 `contract_category = 'supplement'` 的合同正式归档入账时，必须在同一数据库事务内执行：
   ```sql
   UPDATE contracts
   SET effective_amount_cents = original_amount_cents + COALESCE((
       SELECT SUM(s.original_amount_cents)
       FROM contracts s
       WHERE s.parent_contract_id = contracts.id
         AND s.status IN ('archived', 'closed')
   ), 0),
   updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
   WHERE id = :parent_contract_id;
   ```
2. **合同累计已付 / 在途 / 余额实时口径**（永远动态汇总，不在 `contracts` 表冗余易脏写的 `paid_cents` 列，确保账实零偏差）：
   - `paid_cents` = `SUM(amount_cents)` where `payment_applications.status = 'paid'`
   - `inflight_cents` = `SUM(amount_cents)` where `payment_applications.status IN ('pending', 'approved')`
   - `received_cents` = `SUM(amount_cents)` from `receipt_records`
   - 若为 `fixed_amount` 付款合同：`remaining_payable_cents = MAX(0, effective_amount_cents - paid_cents)`；风控预测总额 = `paid_cents + inflight_cents + current_apply_cents`。
3. **客商归一化查重规则**：
   - `normalized_name` 统一做去首尾及中间空白、英文括号转中文全角括号、去除常见后缀标点；新归档合同的相对方若命中 `counterparties.normalized_name` 或 `aliases_json`，自动复用已有 `counterparty_id`；否则新建客商记录并同步写入其约定收款账号（若当前为空）。
