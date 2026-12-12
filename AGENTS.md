# AGENTS.md — AI 协作开发红线与工程约定

本项目专为 **AI 辅助分阶段开发与小企业单机部署** 设计。任何参与开发本仓库的 AI 编程助手必须严格遵守以下红线：

## 1. 架构红线（不可违背）

1. **严禁引入重型外部中间件**：MVP 阶段禁止引入 MySQL、PostgreSQL、Redis、RabbitMQ、Celery、Milvus、Elasticsearch 或 OnlyOffice。数据库固定为单文件 **SQLite（WAL 模式 + FTS5）**，文件存储在本地 `./data/files/`。
2. **单进程单端口运行**：后端使用 Python 3.11+ / FastAPI，生产运行时由 FastAPI 托管前端 Vite 编译产物（`frontend/dist/`），用户只需访问 `http://127.0.0.1:8000`。
3. **财务金额严禁使用浮点数**：数据库、API 计算、汇总、超额校验全程使用 **整数“分”（`BIGINT` / `int`，字段统一后缀 `_cents`）** 或 Python `Decimal`（仅在最外层格式化为两位小数元字符串展示），绝对禁止用 `float` 参与金额加减比较。
4. **AI 输出必须经 Pydantic 强校验**：所有大模型调用必须通过 `backend/app/services/llm_gateway.py`，启用结构化 JSON 输出并做 Pydantic v2 校验；解析失败自动带错误摘要重试最多 2 次，严禁直接信任未经校验的自由文本写入财务台账。
5. **财务关键动作人工确认与审计留痕**：
   - 归档合同要素抽取后，必须经前端核对表单人工确认再提交正式入账。
   - 盖章前风险「忽略」、盖章后差异「强制保存」、付款风控「特批放行」均必须记录原因并写入 `audit_logs`。

## 2. 技术栈与目录边界

- 后端：`backend/`（FastAPI + SQLModel/SQLAlchemy + Pydantic v2 + `python-docx` + `PyMuPDF` + `rapidocr-onnxruntime` + `opencv-python-headless` + `openai` + `openpyxl` + `PyYAML`）
- 前端：`frontend/`（React 18 + TypeScript + Vite + Tailwind CSS + Lucide Icons）
- 外部化 Prompt：`backend/prompts/*.md`（禁止把长 Prompt 硬编码在 Python 函数中）
- 外部化红线规则：`backend/rules/default_redlines.yaml`
- 运行时本地数据：`data/`（已加入 `.gitignore`，禁止提交真实合同或测试库进仓库）

## 3. 分阶段开发顺序

严格按照 [docs/04-dev-and-deploy-guide.md](docs/04-dev-and-deploy-guide.md) 的 `Phase 0 → Phase 1 → Phase 2 → Phase 3` 顺序推进，每完成一个阶段必须跑通该阶段的自动化单测与端到端验收场景后，再进入下一阶段。
