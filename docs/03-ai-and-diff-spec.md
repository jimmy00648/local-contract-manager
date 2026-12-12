# 03 · AI 引擎、Prompt、JSON Schema 与核心算法规范

本文档定义系统所有智能与确定性核心引擎的工程规范，确保**切换不同大模型（DeepSeek / Qwen / GLM / Ollama）时输出稳定不崩**，并确保财务风控与防篡改比对**零幻觉、可追溯**。

---

## 1. 统一大模型网关（`llm_gateway.py`）

### 1.1 接口抽象
全部大模型统一通过官方 `openai` Python SDK（`AsyncOpenAI(base_url=..., api_key=...)`）调用：
- **外部 API 示例**：
  - DeepSeek：`https://api.deepseek.com/v1` / `deepseek-chat`
  - 通义千问 DashScope：`https://dashscope.aliyuncs.com/compatible-mode/v1` / `qwen-plus`
  - 智谱 GLM：`https://open.bigmodel.cn/api/paas/v4` / `glm-4-plus`
- **本地私有模型示例**：
  - Ollama：`http://127.0.0.1:11434/v1` / `qwen2.5:14b`（`api_key="ollama"`）
  - LM Studio：`http://127.0.0.1:1234/v1`
  - vLLM：`http://127.0.0.1:8001/v1`

### 1.2 结构化输出强约束与自动修复重试
```python
async def invoke_structured(
    prompt_name: str,
    variables: dict,
    schema_cls: type[BaseModel],
    max_retries: int = 2
) -> BaseModel:
    """
    1. 从 backend/prompts/{prompt_name}.md 加载模板并渲染变量
    2. 如开启 mask_pii 且为外部 API，对输入文本执行可逆正则脱敏（银行账号/身份证/手机号）
    3. 调用模型（优先附带 response_format={"type": "json_object"}，不兼容时降级纯 JSON 提示）
    4. 提取 JSON 块（兼容 ```json ... ``` 包裹）并用 schema_cls.model_validate_json() 校验
    5. 若校验失败，将 Pydantic ValidationError 摘要回喂模型自动修复，最多重试 max_retries 次
    6. 如开启脱敏，对返回结果中的占位符（如 [BANK_1]）执行本地还原
    """
```

---

## 2. 文档解析与分级 OCR 流水线（`parser.py`）

### 2.1 自动路由逻辑
1. **`.docx`**：直接用 `python-docx` 按段落与表格顺序提取文本（表格转 Markdown 表格保留金额行列关系），准确度 100%。
2. **`.pdf`**：先用 `PyMuPDF (fitz)` 逐页提取内嵌文本；若全文档平均每页有效中文字符数 `>= 40`，判定为**原生电子 PDF**直接提取；否则判定为**扫描件 PDF**，以 `200 DPI` 渲染为图片逐页送入 OCR 引擎。
3. **`.png` / `.jpg` / `.jpeg`**：直接送入 OCR 引擎。

### 2.2 扫描件去红章预处理与公章检测（OpenCV）
针对中国合同盖红章压盖金额/日期的痛点，在送入 `RapidOCR` 前执行轻量 OpenCV 预处理：
1. **公章检测（`seal_detected`）**：将图片转 HSV 色彩空间，统计红色区间（`H ∈ [0, 10] ∪ [170, 180]`, `S > 80`, `V > 80`）的连通区域；若在合同尾页或骑缝处检测到符合印章尺寸特征的红色像素簇，记录 `seal_detected = True`。
2. **红色印章通道抑制（去红章）**：对识别底图提取红色通道 `R`（在灰度意义下红章在 `R` 通道中接近白色背景，而黑色正文在 `R` 通道中依然为深黑），做自适应二值化后送入 `RapidOCR` —— **计算耗时仅几十毫秒，无需 GPU，可大幅恢复被红章压住的金额与条款文字**。
3. **VLM 切换路径**：当用户在设置页切换为 `vlm` 时，直接将压缩后的页面图像以 OpenAI Vision `image_url (base64)` 方式发给视觉大模型输出干净 Markdown。

### 2.3 条款结构化切片（`clauses_json`）
解析出文本后，用正则按中文章节标题（`第[一二三四五六七八九十百0-9]+[条章节款]` 或 `^[0-9]+\.[0-9]*\s`）切分为有序条款数组 `[{"clause_id": "c1", "ref": "第一条", "text": "..."}]`，用于前端定位高亮与条款级精准 Diff。

---

## 3. 企业红线规则引擎（`rules/default_redlines.yaml`）

在调用 LLM 之前先跑确定性规则（毫秒级、零幻觉、无 API Key 时也能兜底）：

```yaml
rules:
  - code: R01
    name: "金额大小写一致性校验"
    severity: high
    enabled_by_default: true
    type: deterministic_money_match
    description: "提取合同中的阿拉伯数字金额与汉字大写金额，校验二者是否一致。"

  - code: R02
    name: "财税与开票条款缺失检查"
    severity: high
    enabled_by_default: true
    type: regex_absence
    must_match_any: ["增值税", "含税", "不含税", "专票", "普票", "发票"]
    applies_to_directions: ["payable", "receivable"]
    risk_desc: "未明确约定合同金额是否含税、税率及发票类型，易引发财务结算纠纷。"
    suggestion: "明确写明“本合同总价为含税价，乙方应提供税率为 X% 的增值税专用发票，我方凭票付款”。"

  - code: R03
    name: "隐性自动续约陷阱检查"
    severity: medium
    enabled_by_default: true
    type: regex_presence
    trigger_patterns: ["自动续期", "自动续约", "自动顺延", "视为同意续签"]
    risk_desc: "合同包含自动续期/顺延条款，如财务或业务遗忘提前解约，将产生非预期费用。"
    suggestion: "修改为“合同到期自动终止，如需续约须由双方另行签订书面协议”。"

  - code: R04
    name: "缺失争议管辖条款"
    severity: low
    enabled_by_default: true
    type: regex_absence
    must_match_any: ["人民法院", "仲裁委员会", "管辖"]
    risk_desc: "未明确约定争议解决方式与管辖地。"
    suggestion: "补充“双方协商不成的，提交我方所在地有管辖权的人民法院诉讼解决”。"
```

---

## 4. 核心 Prompt 与 Pydantic 输出 Schema

### 4.1 盖章前审查 Schema（`ContractReviewOutput`）
- **Prompt 文件**：`backend/prompts/pre_seal_review.md`
- **关键输入变量**：`our_entity_name`、`stance`（采购/付款方 vs 销售/收款方）、`company_preferences`（用户在设置页维护的自然语言偏好）、`clauses_json`。
- **强类型 Schema**：
```python
class RiskItemSchema(BaseModel):
    severity: Literal["high", "medium", "low"]
    clause_id: str = Field(description="对应条款切片的 clause_id，如 c2")
    clause_ref: str = Field(description="条款标题，如 第二条 付款方式")
    original_excerpt: str = Field(description="合同中引发风险的精确原文摘录，不超过120字")
    risk_desc: str = Field(description="面向小企业财务/老板的大白话风险解释")
    suggestion: str = Field(description="可直接复制用于协商修改的替换条款建议")

class ContractReviewOutput(BaseModel):
    inferred_title: str
    inferred_direction: Literal["payable", "receivable", "bilateral", "non_financial"]
    inferred_counterparty: str
    executive_summary: str = Field(description="一句话总结整体风险评级与核心注意点")
    risks: list[RiskItemSchema]
```

### 4.2 修订版 v2 复核 Schema（`RevisionRecheckOutput`）
- **Prompt 文件**：`backend/prompts/revision_recheck.md`
- **输入**：上轮标记为 `user_action="modify"` 的风险清单 + `vN` 与 `vN+1` 的确定性差异片段。
- **输出**：逐条判定 `is_resolved: bool` + `recheck_comment: str`（说明对方是否真正改到位，防止“假修改”），以及是否因修改引入了新的衍生风险 `new_risks: list[RiskItemSchema]`。

### 4.3 归档后结构化要素抽取 Schema（`ContractExtractionOutput`）
- **Prompt 文件**：`backend/prompts/archive_extract.md`
- **输入**：归档合同全文 + `our_entities` 列表（让模型精准识别我方主体）+ 现有未完结主合同标题/编号摘要（辅助识别是否为补充协议）。
- **强类型 Schema**：
```python
class ExtractedParty(BaseModel):
    party_role: str                 # 甲方 / 乙方 / 丙方 / 指定收款方
    party_name: str                 # 企业全称
    is_our_entity: bool
    matched_our_entity_id: int | None = None
    bank_name: str = ""
    bank_account: str = ""
    is_designated_payee: bool = False

class ExtractedSchedule(BaseModel):
    seq_no: int
    milestone_name: str             # 如 第1期·预付款(30%)
    ratio_percent: float | None = None
    planned_amount_yuan: Decimal    # 服务端立即转 integer cents: int((v * 100).quantize(Decimal("1")))
    due_date: str | None = None     # YYYY-MM-DD 或 null
    trigger_condition: str = ""

class ContractExtractionOutput(BaseModel):
    contract_no: str = ""
    title: str
    contract_category: Literal["main", "supplement"] = "main"
    suspected_parent_contract_no_or_title: str = ""
    direction: Literal["payable", "receivable", "bilateral", "non_financial"]
    is_multiparty: bool
    pricing_mode: Literal["fixed_amount", "framework_open"]
    currency: str = "CNY"
    tax_rate_percent: float | None = None
    amount_yuan: Decimal = Decimal("0")  # 补充协议可为负值；框架无总额为 0
    subject_matter: str
    sign_date: str | None = None
    effective_date: str | None = None
    expiry_date: str | None = None
    warranty_end_date: str | None = None
    parties: list[ExtractedParty]
    schedules: list[ExtractedSchedule]
```

### 4.4 付款申请单 OCR 抽取 Schema（`PaymentAppExtractionOutput`）
- **Prompt 文件**：`backend/prompts/payment_scan_extract.md`
- **字段**：`apply_date`、`applicant`、`payee_name_raw`、`bank_name_raw`、`bank_account_raw`、`amount_yuan`、`referenced_contract_no`、`referenced_contract_title`、`purpose`、`milestone_hint`。

---

## 5. 盖章前终稿自动召回与「双阶段防篡改比对」算法（`diff_engine.py`）

### 5.1 盖章前终稿多信号召回公式
上传盖章件后，在 `status = 'approved_pre_seal'` 的记录中按综合得分召回 Top 3：
$$\text{Score} = 0.45 \times \text{TextJaccard}(\text{3-gram}) + 0.30 \times \text{TitlePartyFuzzy} + 0.25 \times \text{ContractNoMatch}$$
- `Score >= 0.70`：高置信度自动匹配并直接执行双阶段比对。
- `0.35 <= Score < 0.70`：展示 Top 3 候选供用户点击确认。
- `Score < 0.35`：判定为未找到盖章前审批稿，允许按「无前置审批直归档」流程继续。

### 5.2 双阶段智能比对流水线
1. **阶段一（确定性文本清洗与条款级 Diff）**：
   - 清洗页眉页脚（匹配 `第\s*\d+\s*页\s*(共\s*\d+\s*页)?`）、连续空白、统一全半角标点。
   - 按 `clauses_json` 对齐对应条款（无法按编号对齐时按文本相似度配对），对每对条款运行 `difflib.SequenceMatcher` 提取所有 `replace / delete / insert` 差异块（附前后 30 字上下文）。
   - **安全兜底**：若差异块中包含任何数字/金额/日期/百分比变更，无论长度多短，**强制送入阶段二绝不跳过**。
2. **阶段二（LLM 差异语义三色分级）**：
   - 仅将阶段一产出的差异块列表送入 `backend/prompts/diff_triage.md`，返回 `DiffTriageOutput`：
     - `substantive`（🔴 实质性差异）：金额、单价、数量、税率、主体名称、收款账号、交期、付款比例、违约责任、管辖权、标的规格变更。
     - `fillin`（🟡 签署补填）：原稿空白下划线（`____` / `年 月 日`）处补填的合同编号、签署日期、授权代表姓名、印章文字。
     - `noise`（⚪ 排版/OCR 噪点）：断行、标点识别抖动、无语义影响的 OCR 单字误识（如“的/得”或印章遮挡残影，且不涉及核心商业实体/数字）。
   - 只要 `substantive_count > 0`，系统强制触发高危警告弹窗，阻止直接静默入库。

---

## 6. 付款申请四重风控防线确定性算法（`payment_svc.py`）

所有计算均以整数分（`int`）在服务端确定性执行，不依赖大模型判断：

1. **防线① · 超合同生效总额（仅限 `pricing_mode == 'fixed_amount'`）**
   - `paid_cents` = 该合同下 `status = 'paid'` 申请总和
   - `inflight_cents` = 该合同下 `status IN ('pending', 'approved')` 申请总和
   - `projected_cents = paid_cents + inflight_cents + current_amount_cents`
   - 触发条件：`projected_cents > contract.effective_amount_cents` → 🔴 `is_over_contract_limit = 1`
2. **防线② · 超对应付款节点余额（当指定 `schedule_id` 时）**
   - `schedule_used_cents` = 该节点下 `status IN ('pending', 'approved', 'paid')` 申请总和
   - 触发条件：`schedule_used_cents + current_amount_cents > schedule.planned_amount_cents` → 🟡 `is_over_schedule_limit = 1`
3. **防线③ · 收款户名 / 银行账号防诈校验**
   - 从 `contract_parties` 获取该合同的指定收款方（优先 `is_designated_payee=1`，否则非我方主体）的 `party_name_raw` 与 `bank_account`（去空格与横杠后比对）。
   - 触发条件：归一化户名不一致，或合同已约定账号且单据账号与合同账号不一致 → 🔴 `is_account_mismatch = 1`
4. **防线④ · 7 天内疑似重复付款检测**
   - 查询同 `contract_id`、同 `amount_cents`、`status != 'rejected'` 且 `ABS(julianday(apply_date) - julianday(:current_apply_date)) <= 7` 的已有记录。
   - 触发条件：存在任意匹配记录 → 🟡 `is_suspected_duplicate = 1`
5. **柔性拦截规则**：若以上四项任一为 `1`，`has_risk_alert = 1`；提交时若 `override_reason.strip() == ""` 则服务端拒绝写入（`409`），填写理由后允许留痕保存并记入 `audit_logs`。
