# 02 · FastAPI REST 接口契约规范

## 1. 全局通信与鉴权约定

- **基础前缀**：所有业务接口统一挂载在 `/api/v1`；前端静态资源挂载在 `/`（SPA fallback 到 `index.html`）。
- **响应格式**：成功直接返回强类型 Pydantic JSON；失败统一返回标准错误体：
  ```json
  {
    "error_code": "OVER_CONTRACT_LIMIT_OVERRIDE_REQUIRED",
    "message": "本次申请触发超合同生效总额预警，必须填写特批放行原因",
    "details": {}
  }
  ```
- **金额字段**：所有请求与响应中的金额统一传整数 `*_cents`（分），便于前端格式化展示且避免精度丢失。
- **可选本地密码锁（`security_config.password_enabled`）**：
  - 关闭时：所有 `/api/v1/*` 接口直接放行。
  - 开启时：仅 `/api/v1/health` 与 `/api/v1/auth/*` 放行，其余接口校验 `HttpOnly` Cookie (`lcm_session`)，未登录返回 `401 AUTH_REQUIRED`。
- **异步长任务防超时**：大文件 OCR + LLM 审阅耗时可能在 10–45 秒。一期为保持单机极简架构，支持**直接同步返回（客户端超时设为 120s）**，并在前端提供清晰步骤进度提示；如扫描件超过 20 页，可选用 FastAPI `BackgroundTasks` + `GET /api/v1/tasks/{task_id}` 轮询。

---

## 2. 系统健康与可选鉴权接口

| 方法 | 路径 | 说明 |
| :--- | :--- | :--- |
| `GET` | `/api/v1/health` | 返回数据库状态、当前生效模型名、OCR 引擎名、是否启用密码锁 |
| `POST` | `/api/v1/auth/login` | 校验本地密码并签发 `HttpOnly` Cookie |
| `POST` | `/api/v1/auth/logout` | 清除本地会话 Cookie |

---

## 3. 工作台与预警接口（`/api/v1/dashboard`）

| 方法 | 路径 | Query 参数 / 说明 |
| :--- | :--- | :--- |
| `GET` | `/api/v1/dashboard/summary` | `?our_entity_id=optional&warning_days=30`；返回 4 张 KPI 汇总（生效总额、应付未付余额、应收未收余额、待审数）、本月风控拦截统计（高危条款数、盖章篡改拦截数、付款防诈拦截数）、未来 30 天到期/收付款/质保金/自动续约预警列表，以及待处理审批列表 |

---

## 4. 模块一：盖章前合同审批接口（`/api/v1/reviews`）

| 方法 | 路径 | 请求体 / 说明 | 关键响应 |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/reviews` | `?status=reviewing\|pending_revision\|approved_pre_seal&our_entity_id=` | 审批队列列表（含最新版本号、未处置风险数） |
| `POST` | `/api/v1/reviews/upload` | `multipart/form-data`：`file`（docx/pdf/png/jpg）、`our_entity_id`、`direction_hint`（可选）、`title_hint`（可选） | 解析文档 → 检出是否为已有待修改合同的修订版候选（`possible_parent_reviews`）；新合同则立即执行「规则引擎 + LLM」审查，返回完整合同详情 + `v1` 文本切片 + `risks[]` |
| `GET` | `/api/v1/reviews/{contract_id}` | 获取某待审合同当前最新版本的条款切片、风险清单与历史版本列表 | 详情对象（含 `can_approve` 布尔值与阻断原因） |
| `PATCH` | `/api/v1/reviews/{contract_id}/risks/{risk_id}` | JSON：`{"user_action":"modify\|ignore\|pending","ignore_reason":""}` | 更新单条风险处置状态；若出现任一条 `modify`，自动将合同状态切换为 `pending_revision` 并锁定当前版本快照；写入 `audit_logs` |
| `POST` | `/api/v1/reviews/{contract_id}/revisions` | `multipart/form-data`：`file`（线下修改后的新版 `vN+1`） | 保存 `vN+1` 快照 → 生成 `pre_seal_revision` 差异报告 → 调用 LLM 复核上轮标记 `modify` 的旧风险是否落实（通过者标为 `resolved`）并扫描新增文本是否引入新风险 |
| `GET` | `/api/v1/reviews/{contract_id}/export-comments` | `?format=docx\|markdown` | 导出带原生 Word 批注的修订意见稿（`python-docx`）或 Markdown 审阅意见单供发给业务/对方 |
| `POST` | `/api/v1/reviews/{contract_id}/approve` | JSON：`{"confirm_note":""}` | 校验当前版本不存在 `pending` 或 `modify` 状态风险 → 锁定 `approved_pre_seal_version_id`、将状态置为 `approved_pre_seal`、记录 `has_pre_seal_approval=1` 并写审计日志 |

---

## 5. 模块二：合同归档与防篡改比对接口（`/api/v1/archive`）

归档拆分为明确的 **“上传比对（Session 态） → 确认强存/进入抽取 → 人工核对提交入账”** 三步，保证每一步可撤销且绝不误污染台账。

| 方法 | 路径 | 请求体 / 说明 | 关键响应 |
| :--- | :--- | :--- | :--- |
| `POST` | `/api/v1/archive/inspect` | `multipart/form-data`：`file`（盖章扫描件 PDF/图片）、`manual_pre_seal_contract_id`（可选手动指定） | 1. 去红章 OCR 解析全文 + 印章检测；<br>2. 若未手动指定，自动召回 `approved_pre_seal` 候选列表 Top 3；<br>3. 若命中高置信度候选，立即执行**双阶段智能比对**，返回 `staging_id`、`matched_candidates[]`、`seal_detected`、`diff_report`（含 🔴/🟡/⚪ 分级差异明细） |
| `POST` | `/api/v1/archive/staging/{staging_id}/rematch` | JSON：`{"pre_seal_contract_id": 12 \| null}` | 用户手动切换匹配的盖章前合同，或显式选择 `null`（按无前置审批直归档），重新计算比对报告 |
| `POST` | `/api/v1/archive/staging/{staging_id}/cancel` | 空体或 JSON：`{"note":""}` | 用户在发现实质差异后点击**「撤销归档」**；删除暂存或归档标记为 `cancelled`，计入防篡改拦截统计并写 `audit_logs` |
| `POST` | `/api/v1/archive/staging/{staging_id}/extract` | JSON：`{"override_diff": false, "override_reason": ""}` | 若存在实质性差异且 `override_diff=false`，返回 `409 DIFF_OVERRIDE_REQUIRED`；校验通过后调用 LLM 抽取结构化要素（我方主体、多方主体与银行账号、收付方向、是否补充协议及候选主合同、计价模式、金额、标的物、收付款节点），返回可编辑预填表单 JSON |
| `POST` | `/api/v1/archive/staging/{staging_id}/commit` | JSON：用户人工核对/修正后的完整合同要素、多方列表、收付款计划表 | 在单一事务内写入 `contracts`、`contract_parties`、`contract_versions(post_seal)`、`payment_schedules`、`counterparties`（自动归一化）、`contracts_fts`；若是补充协议则重算主合同 `effective_amount_cents`；返回已归档合同完整详情 |
| `GET` | `/api/v1/contracts/{contract_id}` | 查看已归档合同详情、关联补充协议、版本历史、比对报告、付款/收款明细 | 完整详情对象 |
| `GET` | `/api/v1/contracts/{contract_id}/versions/{version_id}/file` | 下载或在线预览原始上传的 PDF / Word / 扫描件 | `FileResponse` |

---

## 6. 模块三：资金执行接口（`/api/v1/payments` & `/api/v1/receipts`）

### 6.1 付款申请与四重防线

| 方法 | 路径 | 请求体 / 说明 | 关键响应 |
| :--- | :--- | :--- | :--- |
| `POST` | `/api/v1/payments/scan` | `multipart/form-data`：`file`（付款申请单扫描件/图片/PDF） | OCR + LLM 抽取申请日期、申请人、收款方、银行账号、金额、事由，并自动召回最匹配的归档付款合同与付款节点；返回预填草稿 + `scan_file_path` |
| `POST` | `/api/v1/payments/check-guardrails` | JSON：`{"contract_id":1,"schedule_id":2,"amount_cents":15000000,"payee_name_raw":"...","bank_account_raw":"...","apply_date":"2026-11-28"}` | **纯计算实时防线校验**（前端修改金额/账号时即时调用）：返回累计已付、在途、预测总额、进度百分比，以及四重校验结果数组 `alerts[]` |
| `POST` | `/api/v1/payments` | JSON：付款申请完整字段 + `override_reason`（触发任一告警时必填） | 服务端二次重算四重防线（不信任前端校验结果）；若有告警且 `override_reason` 为空，返回 `409 PAYMENT_OVERRIDE_REQUIRED`；通过后入库并写 `audit_logs` |
| `GET` | `/api/v1/payments` | `?status=&contract_id=&has_alert=&keyword=` | 付款申请列表 |
| `PATCH` | `/api/v1/payments/{payment_id}/status` | JSON：`{"status":"approved\|paid\|rejected","paid_at":"2026-11-28","note":""}` | 更新执行状态（例如确认已实际打款、驳回作废），并同步更新对应 `payment_schedules.status` |

### 6.2 轻量收款登记

| 方法 | 路径 | 请求体 / 说明 | 关键响应 |
| :--- | :--- | :--- | :--- |
| `POST` | `/api/v1/receipts` | JSON：`{"contract_id":2,"schedule_id":5,"amount_cents":12000000,"received_at":"2026-11-28","voucher_no":"...","note":"..."}` | 写入 `receipt_records`，更新节点状态，返回更新后的合同已收/未收余额 |
| `GET` | `/api/v1/receipts` | `?contract_id=&keyword=` | 收款记录列表 |

---

## 7. 模块四：统计报表与导出接口（`/api/v1/reports`）

| 方法 | 路径 | Query 参数 | 说明 |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/reports/contracts` | `our_entity_id`, `direction`, `status`, `keyword`, `page`, `page_size` | 合同台账（含动态汇总已付/在途/已收/余额/进度、补充协议标识、合规留痕标识） |
| `GET` | `/api/v1/reports/cashflow` | `type=all\|payment\|receipt`, `date_from`, `date_to`, `only_alerts`, `keyword` | 付款与收款合并台账（也可只查付款台账） |
| `GET` | `/api/v1/reports/counterparties` | `role=all\|customer\|vendor\|both`, `our_entity_id`, `keyword` | 客户/供应商归一化台账（一户自动汇总采购应付 + 销售应收 + 余额） |
| `GET` | `/api/v1/reports/export` | `ledger=contracts\|cashflow\|counterparties` + 上述同款筛选参数 | 使用 `openpyxl` 动态生成带表头样式、金额千分位格式和列宽自适应的 `.xlsx` 文件流 |

---

## 8. 模块五：系统设置、主体管理与一键备份接口（`/api/v1/settings` & `/api/v1/backup`）

| 方法 | 路径 | 说明 |
| :--- | :--- | :--- |
| `GET` / `PUT` | `/api/v1/settings/ai` | 读取/保存 LLM 与 OCR 配置（API Key 响应时脱敏为 `sk-***xxxx`，保存时本地加密存储） |
| `POST` | `/api/v1/settings/ai/test` | 使用当前或传入配置发起最小测试请求，验证模型连通性与 JSON 输出能力，返回耗时（ms）与错误信息 |
| `GET` / `POST` / `PUT` / `DELETE` | `/api/v1/settings/our-entities` | 我方签约主体 CRUD 及设置默认主体 |
| `GET` / `PUT` | `/api/v1/settings/review-rules` | 读取内置 YAML 红线规则清单与开关状态，保存开关与企业专属自然语言偏好 |
| `GET` / `PUT` | `/api/v1/settings/security` | 开启/关闭本地访问密码或修改密码 |
| `POST` | `/api/v1/backup/export` | 执行 SQLite `VACUUM INTO` 安全热备份快照 + 打包 `./data/files/` 为 `contract-backup-YYYYMMDD-HHMMSS.zip` 并流式下载 |
| `POST` | `/api/v1/backup/restore` | 上传备份 `.zip`，先校验压缩包结构与 SQLite 完整性（`PRAGMA integrity_check`），备份当前现场后原子替换恢复 |
