# 契盾 · 本地部署智能合同管理系统（local-contract-manager）

> ⚠️ **开源许可声明（仅限个人使用，严禁商用）**
> 本项目依据《[个人非商用源码开放许可协议](LICENSE)》开放源码，**仅限个人学习、研究与个人非营利自用**。未经作者书面授权，**禁止任何企业、机构或个人将其用于商业用途、企业日常生产办公或打包售卖/SaaS 托管**。详情请阅读 [LICENSE](LICENSE)。

一款轻量级、**纯单机本地运行**的智能合同管理系统（Windows / macOS / Linux 全支持）。集成 **多图合并 PDF + 去红章本地 OCR + 规则引擎 + 大模型（本地 Ollama / LM Studio / 云端 OpenAI 兼容 API 一键切换）**，覆盖盖章前多轮审阅、盖章后防篡改比对归档、付款申请四重防线、收款登记与三大财务台账导出。

---

## 🤖 AI 智能体一键部署（最省心）

如果你正在使用 **Antigravity、Claude Code、Codex、Cursor、Windsurf、OpenClaw / WorkBuddy** 等任意 AI 编程智能体，只需将下面这段话（替换为你的仓库地址）直接发给智能体即可自动完成安装、构建、自检并启动：

```text
请帮我一键部署 GitHub 仓库 https://github.com/jimmy00648/local-contract-manager 到本地目录，严格按照仓库内的 AGENT_DEPLOY.md 执行跨平台初始化与端到端自检（如在国内网络环境请加 --cn-mirror），部署完成后启动本地服务并告诉我浏览器访问地址。
```

智能体会自动读取 [AGENT_DEPLOY.md](AGENT_DEPLOY.md) 并调用 `scripts/bootstrap.py --verify`，全程无需手工配环境。

---

## 🚀 手动一键启动（30 秒上手）

### 前置依赖
- **Python 3.11+**（推荐 3.11 / 3.12）
- **Node.js 18+**（首次构建前端界面所需）

### 方式一：跨平台一键脚本（推荐）

```bash
# 1. 克隆仓库
git clone https://github.com/jimmy00648/local-contract-manager.git
cd local-contract-manager

# 2. 一键安装依赖、构建前端、初始化数据库并启动（国内网络建议加 --cn-mirror）
python3 scripts/bootstrap.py --cn-mirror --start
```

### 方式二：双击 / 命令启动（首次运行同样会自动初始化）

- **Windows**：直接双击项目根目录的 `start.bat`
- **macOS / Linux**：在终端执行 `./start.sh`

启动后自动打开浏览器访问 **`http://127.0.0.1:8000`**（如需更改端口可设置环境变量 `LCM_PORT=8010`）。

---

## ✨ 核心特性

1. **盖章前合同审批（多轮修订闭环）**：
   - 支持一次上传单份 Word/PDF 或**多张扫描照片**（自动合并为多页 PDF），在**后台异步队列**执行 OCR 与大模型审查（实时进度条 + 完成弹窗直达，期间可自由切换页面）；
   - 规则引擎（大小写金额一致性、红线规则库）+ 大模型混合审查 → 逐条标记「去修改」或「忽略（可填备注）」→ 支持导出带批注修订意见（`.docx` / `.md`）→ 上传修订版自动条款级 Diff 复核 → 确认锁定待盖章终稿。
2. **合同归档与防篡改校验**：
   - 上传多页盖章扫描件 → OpenCV 红章检测 + 去红章本地 `RapidOCR` → 自动召回盖章前核准终稿（并智能提示尚未点审批通过的相似草稿）→ **表格排版降噪 + 双阶段三色智能比对**（🔴 实质篡改高危报警 / 🟡 签署补填黄牌核对 / ⚪ 排版 OCR 噪点折叠）；
   - 浏览差异时后台**静默预抽取结构化台账要素**（点确认 0 秒秒开表单，不重复调用模型），同时提供**「免等 AI · 本地规则秒开表单」**直通入口；原生支持多方合同、补充协议自动重算主合同生效总额、框架单价合同。
3. **付款申请四重防线与轻量收款**：
   - 扫描录入付款申请单 → 自动匹配合同与收付款节点 → 实时执行整数“分”精确校验：**超合同生效总额（含在途）、超节点余额、收款户名/银行账号防诈校验、7 天内疑似重复申请**，支持柔性拦截与填因特批留痕；同步支持收款登记。
4. **三大财务台账与 30 天预警看板**：
   - 首页 30 天到期/收付款节点预警；合同台账、收付款台账、客商归一化台账（支持同一客商兼具客户与供应商身份），一键导出带格式且防公式注入的 Excel（`.xlsx`）。
5. **灵活模型与本地安全隐私**：
   - 单进程单文件 SQLite（WAL + FTS5），零 Redis/MySQL/Docker 重型依赖；
   - 自动探测本机 **Ollama / LM Studio / 8080 兼容服务**，同时支持 DeepSeek / 通义千问 / OpenAI 兼容 API 一键切换；
   - API Key 本地认证加密存储、可选隐私脱敏网关、可选本地密码锁（PBKDF2 + 登录防爆破限流）、一键热备份 `.zip` 与防 ZipSlip/ZipBomb 安全恢复（详见 [SECURITY.md](SECURITY.md)）。

---

## 📁 项目结构与文档索引

```text
local-contract-manager/
├── LICENSE                 # 个人非商用源码开放许可协议（严禁商用）
├── AGENT_DEPLOY.md         # AI 智能体一键部署标准执行手册
├── SECURITY.md             # 本地数据隐私与安全架构说明
├── scripts/bootstrap.py      # 跨平台一键初始化、构建、测试与自检脚本
├── scripts/verify_release.py # 发布前全量自动化验收门禁（pytest + Vitest + 构建）
├── start.sh / start.bat    # macOS/Linux 与 Windows 一键启动脚本
├── backend/                # FastAPI 后端、SQLite Schema、Prompt 模板、红线规则与测试
├── frontend/               # React 18 + TypeScript + Vite + Tailwind 前端
└── docs/                   # 架构设计、数据库 DDL、API 契约与 AI 规范文档
```

| 文档 | 内容说明 |
| :--- | :--- |
| [AGENT_DEPLOY.md](AGENT_DEPLOY.md) | AI 智能体一键部署执行手册与故障自愈表 |
| [SECURITY.md](SECURITY.md) | 安全架构、加密存储、脱敏机制与安全使用建议 |
| [docs/00-HLD.md](docs/00-HLD.md) | 顶层架构设计（HLD v1.0） |
| [docs/01-database-schema.md](docs/01-database-schema.md) | SQLite 数据库表结构、索引、FTS5 与事务规则 |
| [docs/02-api-contract.md](docs/02-api-contract.md) | FastAPI REST 接口契约与错误码规范 |
| [docs/03-ai-and-diff-spec.md](docs/03-ai-and-diff-spec.md) | LLM 网关、去红章 OCR、双阶段防篡改比对与四重风控 |
| [docs/04-dev-and-deploy-guide.md](docs/04-dev-and-deploy-guide.md) | 本地开发、备份恢复与自动化测试指南 |

---

## 📄 开源许可

本项目采用 **Personal Non-Commercial Source-Available License（个人非商用源码开放许可协议）**，详见 [LICENSE](LICENSE)。
- ✅ 允许：个人学习、研究、个人非营利自用与个人非商用二次修改（须保留署名与本协议）。
- ❌ 禁止：任何形式的商业使用、企业内部办公/生产使用、收费代部署、SaaS 托管或商业二次分发。
