# AI 智能体一键部署手册（AGENT_DEPLOY.md）

本手册专为 **AI 编程智能体**（Antigravity、Claude Code、Codex、Cursor、Windsurf、OpenClaw / WorkBuddy 等）编写。当用户向你发送本仓库地址并要求“帮我一键部署这个合同管理系统”时，请严格按以下步骤自动化完成部署、校验与交付。

> **许可合规前提**：本软件采用《个人非商用源码开放许可协议》（见 [LICENSE](LICENSE)），**仅限个人学习与个人非商业用途，严禁企业生产或任何商业用途**。请在部署完成后向用户简短提示这一点。

---

## 第一步：前置环境检查（只读）

请先检查用户本机环境（严禁修改用户已有无关服务或全局系统配置）：

1. **Python >= 3.11**（推荐 3.11 或 3.12）：
   - macOS / Linux：`python3 --version`
   - Windows：优先尝试 `py -3 --version` 或 `python --version`，注意避开 WindowsApps 空壳 `python.exe`（通过 `python -c "import sys; print(sys.executable, sys.version)"` 验证）。
2. **Node.js >= 18 & npm**：
   - `node -v && npm -v`
3. 若缺少 Python 3.11+ 或 Node.js 18+，向用户说明安装方式或经用户同意后用包管理器（`brew` / `winget` / `apt`）安装。

---

## 第二步：执行跨平台一键初始化脚本（核心步骤）

在仓库根目录执行单条命令（脚本幂等、纯标准库、自动创建 `.venv`、安装依赖、构建 `frontend/dist`、初始化 SQLite WAL/FTS5、探测本地 Ollama 并完成端到端健康自检）：

```bash
# 国际网络环境
python3 scripts/bootstrap.py --verify

# 中国大陆网络环境（自动使用清华 PyPI + 淘宝 npm 镜像加速）
python3 scripts/bootstrap.py --cn-mirror --verify
```

Windows PowerShell / CMD：
```powershell
py -3 scripts\bootstrap.py --cn-mirror --verify
```

> 如需顺便跑完全部 15 项自动化验收测试，可追加 `--test` 参数：
> `python3 scripts/bootstrap.py --cn-mirror --test --verify`

### 预期成功信号
- `[FRONTEND] 前端构建完成 OK`
- `[DB] DB_INIT_OK`
- `[VERIFY] 端到端自检通过！health=ok, db_ok=True, frontend=OK`

---

## 第三步：启动服务并交付给用户

1. **启动方式**：
   - macOS / Linux：运行 `./start.sh`（后台或新终端启动，自动打开浏览器 `http://127.0.0.1:8000`）。
   - Windows：双击根目录 `start.bat`（如用户希望放桌面，可复制一份指向安装目录的 `start.bat` 到桌面）。
   - 如默认 `8000` 端口已被占用，可通过环境变量指定端口：
     - macOS / Linux：`LCM_PORT=8010 ./start.sh`
     - Windows：`set LCM_PORT=8010 && start.bat`
2. **模型引导（给用户的首次使用提示）**：
   - 打开 `http://127.0.0.1:8000` → 进入左侧 **「系统与模型设置」**：
     - **纯本地离线模式（推荐，合同数据不出本机）**：如已安装 [Ollama](https://ollama.com/) 或 LM Studio，点击「刷新本地模型」即可自动发现并一键切换（推荐 `qwen2.5:14b` / `qwen3` 等中文推理模型）。
     - **云端 API 模式**：选择 DeepSeek / 通义千问 / OpenAI 兼容接口，填入个人 API Key（本地加密存储），建议勾选「隐私脱敏」开关。
   - **可选安全加固**：在「系统与模型设置 → 本地安全」中开启本地访问密码锁。

---

## 常见故障排查（供智能体自愈）

| 现象 | 原因 | 自动修复方式 |
| :--- | :--- | :--- |
| Windows 执行 `python` 弹出微软商店或报找不到 | 命中了 WindowsApps 空壳 stub | 改用 `py -3` 或完整 Python 3.11/3.12 路径执行 `scripts/bootstrap.py` |
| `pip install` 下载超时 | PyPI 网络缓慢 | 加上 `--cn-mirror` 参数重试 |
| 浏览器打开 `127.0.0.1:8000` 显示 `{"detail":"Not Found"}` | 尚未构建前端 `frontend/dist` | 运行 `python3 scripts/bootstrap.py --rebuild-frontend --verify` |
| 端口 `8000` 被占用 | 本机其他程序占用 8000 | 设置 `LCM_PORT=8010` 后启动 |
| `opencv` / `rapidocr` 首次识别略慢 | 首次运行会下载轻量 ONNX OCR 模型权重（约十几 MB） | 耐心等待 10–30 秒即可，后续完全离线秒开 |
