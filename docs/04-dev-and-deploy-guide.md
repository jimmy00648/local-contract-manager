# 04 · 单机一键部署与分阶段 AI 开发手册

## 1. 最终代码仓库目录蓝图

```text
local-contract-manager/
├── README.md
├── AGENTS.md
├── .gitignore                   # 忽略 data/, .venv/, node_modules/, frontend/dist/
├── start.sh                     # macOS 一键启动脚本（自动建环境、启动服务并打开浏览器）
├── start.bat                    # Windows 一键启动脚本（双击运行，自动打开浏览器）
├── docs/
│   ├── 00-HLD.md
│   ├── 01-database-schema.md
│   ├── 02-api-contract.md
│   ├── 03-ai-and-diff-spec.md
│   ├── 04-dev-and-deploy-guide.md
│   └── prototype.html           # 高保真前端原型
├── backend/
│   ├── pyproject.toml           # 使用 uv / pip 管理 Python 依赖
│   ├── app/
│   │   ├── main.py              # FastAPI 应用入口 + 托管 frontend/dist 静态文件
│   │   ├── config.py            # DATA_DIR / 端口(默认8000) / 默认配置
│   │   ├── database.py          # SQLite WAL 初始化与 schema_v1.sql 自动迁移
│   │   ├── models/              # SQLAlchemy / SQLModel 表模型
│   │   ├── schemas/             # Pydantic 请求/响应与 LLM 输出 Schema
│   │   ├── routers/             # health, auth, dashboard, reviews, archive, payments, receipts, reports, settings, backup
│   │   └── services/
│   │       ├── parser.py        # docx / PyMuPDF / OpenCV 去红章 / RapidOCR / VLM
│   │       ├── llm_gateway.py   # OpenAI-Compatible 统一调用 + JSON 校验重试 + 可选脱敏
│   │       ├── rule_engine.py   # YAML 红线规则确定性执行器
│   │       ├── diff_engine.py   # 盖章前终稿召回 + 双阶段智能比对
│   │       ├── review_svc.py    # 多轮审批与 Word 批注导出
│   │       ├── archive_svc.py   # 归档暂存、要素抽取与事务入账
│   │       ├── payment_svc.py   # 付款单识别与四重风控防线
│   │       ├── report_svc.py    # 三大台账聚合与 openpyxl Excel 导出
│   │       └── backup_svc.py    # SQLite 安全热备 + zip 打包/校验恢复
│   ├── prompts/
│   │   ├── pre_seal_review.md
│   │   ├── revision_recheck.md
│   │   ├── diff_triage.md
│   │   ├── archive_extract.md
│   │   └── payment_scan_extract.md
│   ├── rules/
│   │   └── default_redlines.yaml
│   └── tests/                   # pytest 单元测试与端到端 API 验收测试
├── frontend/
│   ├── package.json
│   ├── vite.config.ts           # 开发时代理 /api -> 127.0.0.1:8000；构建输出到 dist/
│   └── src/
│       ├── api/                 # 强类型 API 客户端
│       ├── pages/               # Dashboard / Review / Archive / Finance / Reports / Settings
│       └── components/          # 差异对比器、金额输入框、风控预警卡片等
└── data/                        # 运行时自动创建（单机全部数据在此目录）
    ├── contract.db
    └── files/
        ├── pre_seal/
        ├── post_seal/
        └── payments/
```

---

## 2. 单机一键启动设计（Windows & macOS）

### 2.1 运行原理
1. 用户日常使用时，**不需要启动 Node.js**。
2. 构建完成后，`frontend/dist/` 由 FastAPI 直接托管在 `http://127.0.0.1:8000`（绑定 `127.0.0.1` 确保单机数据不暴露给局域网外设备）。
3. **macOS（`start.sh`）**：检查 `uv` 或 `python3` → 如无 `.venv` 自动创建并安装 `backend/pyproject.toml` → 后台启动 `uvicorn app.main:app --host 127.0.0.1 --port 8000` → 探测 `/api/v1/health` 就绪后调用 `open http://127.0.0.1:8000`。
4. **Windows（`start.bat`）**：同理自动创建虚拟环境、启动 `uvicorn`，就绪后执行 `start "" "http://127.0.0.1:8000"`。

### 2.2 一键热备份与安全恢复规范（`backup_svc.py`）
- **备份**：严禁直接文件复制正在写入的 WAL 数据库！必须先用 SQLite 原生 `VACUUM INTO '/tmp/snapshot.db'` 生成一致性单文件快照，再连同 `./data/files/` 全部附件打包为 `contract-backup-YYYYMMDD-HHMMSS.zip`。
- **恢复**：解压到临时目录 → 检查 `contract.db` 存在并执行 `PRAGMA integrity_check` 返回 `ok` → 将当前 `data/` 重命名为 `data_before_restore_TIMESTAMP/` 留作回退现场 → 原子替换后重启数据库连接池。

---

## 3. 分阶段 AI 自主开发与验收清单（Phase 0 → Phase 3）

每个阶段均要求**先写自动化测试（`pytest`）+ 前端联调验收通过**，再推进下一阶段：

### Phase 0 · 工程骨架、数据库与模型/OCR 底座
- **开发任务**：
  1. 初始化 `backend/`（FastAPI + SQLite WAL 自动建表 `schema_v1.sql` + 默认我方主体种子数据）与 `frontend/`（React + Vite + Tailwind，对齐 `docs/prototype.html` 视觉风格）。
  2. 实现 `llm_gateway.py`（支持外部 API & 本地 Ollama 切换 + `/api/v1/settings/ai/test`）与 `parser.py`（Word、原生 PDF、扫描件 OpenCV 去红章 + `RapidOCR` + VLM 适配器）。
  3. 完成「系统设置」页全部 4 个 Tab（模型与 OCR、我方主体 CRUD、红线规则编辑、本地密码锁与一键备份）。
- **验收标准**：
  - 单进程启动后浏览器访问 `http://127.0.0.1:8000` 正常渲染；
  - 配置 DeepSeek/Qwen API 或本地 Ollama 点击测试连通通过；
  - 上传一份 `.docx` 与一份带红章的扫描件 `.pdf` 均可正确提取条款切片。

### Phase 1 · 盖章前合同审批闭环（需求 1）
- **开发任务**：
  1. 实现 `rule_engine.py`（加载 `default_redlines.yaml`）与 `review_svc.py`（Prompt `pre_seal_review.md` & `revision_recheck.md`）。
  2. 实现 `/api/v1/reviews/*` 全套接口及 Word 批注导出（`python-docx`）。
  3. 实现「盖章前审批」双栏页面（原文条款联动高亮、逐条标记「去修改/忽略（可填备注）」、上传 `v2` 差异高亮与复核、确认通过锁定待盖章终稿）。
- **验收标准**：
  - 跑通完整路径：上传 `v1` → 标记修改项与忽略项 → 系统锁定 `v1` 快照进入 `pending_revision` → 上传修改后的 `v2` 看到精准红绿 Diff 且旧风险自动标为 `resolved` → 点击确认通过审批进入 `approved_pre_seal`。

### Phase 2 · 合同归档、防篡改比对与要素入账（需求 2）
- **开发任务**：
  1. 实现 `diff_engine.py`（多信号终稿召回 + 阶段一确定性 Diff + 阶段二 `diff_triage.md` 三色语义分级）。
  2. 实现 `archive_svc.py`（`archive_extract.md` 要素抽取、暂存校验、撤销/填因强存、事务化写入及补充协议重算主合同总额）。
  3. 实现「合同归档与比对」页面（三色差异警告视图、可折叠 OCR 噪点、AI 预填人工核对入账表单，支持多方主体、框架协议与补充协议挂载）。
- **验收标准**：
  - 测试篡改场景：将已通过合同改掉付款比例或金额后打印扫描上传，系统精准拦截并标红实质差异；
  - 测试无差异场景与无前置审批直归档场景均顺利流转；
  - 归档一份补充协议挂载至主合同后，主合同 `effective_amount_cents` 自动准确变更。

### Phase 3 · 付款申请四重防线、轻量收款与三大台账（需求 3 & 4）
- **开发任务**：
  1. 实现 `payment_svc.py`（付款申请单 OCR 抽取、合同与节点匹配、四重确定性风控校验、实付状态流转）与收款登记接口。
  2. 实现 `report_svc.py`（合同台账、收付款台账、客户/供应商归一化台账与 `openpyxl` Excel 导出）及首页工作台 30 天预警聚合。
  3. 编写 `start.sh` 与 `start.bat` 并完成全链路端到端测试（`pytest` + 真实样本合同跑通）。
- **验收标准**：
  - 连续录入 2 笔付款，第 2 笔触发超额（含在途口径）与银行账号不符时，未填原因被服务端 `409` 拦截，填写特批原因后留痕保存；
  - 标记已打款与登记收款后，首页 KPI 与三张台账数字实时准确，导出 `.xlsx` 在 Excel/WPS 中打开无乱码、金额格式正确。
