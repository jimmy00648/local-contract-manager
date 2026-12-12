#!/usr/bin/env python3
"""
契盾 · 本地智能合同管理系统 — 跨平台一键初始化与校验脚本（纯标准库，零外部依赖）

适用对象：
  - 普通用户直接运行：python3 scripts/bootstrap.py
  - AI 编程智能体（Antigravity / Claude Code / Codex / Cursor 等）一键部署：
      python3 scripts/bootstrap.py --verify
      python3 scripts/bootstrap.py --start

主要功能：
  1. 自动校验 Python >= 3.11 与 Node.js / npm 环境（避开 Windows Store 假 python 入口）
  2. 自动创建项目内隔离虚拟环境 .venv 并安装后端依赖（可选 --cn-mirror 加速）
  3. 自动安装前端依赖并编译生成 frontend/dist 静态资源（若未构建或指定 --rebuild-frontend）
  4. 自动初始化本地 SQLite WAL/FTS5 数据库（幂等）
  5. 可选运行自动化测试（--test）、探测本地 Ollama 服务、启动并验证 /api/v1/health（--start）
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
BACKEND_DIR = ROOT_DIR / "backend"
FRONTEND_DIR = ROOT_DIR / "frontend"
VENV_DIR = ROOT_DIR / ".venv"
DIST_INDEX = FRONTEND_DIR / "dist" / "index.html"

IS_WIN = platform.system() == "Windows"
CN_PIP_INDEX = "https://pypi.tuna.tsinghua.edu.cn/simple"
CN_NPM_REGISTRY = "https://registry.npmmirror.com"


def log(step: str, msg: str) -> None:
    print(f"[{step}] {msg}", flush=True)


def run(cmd: list[str], cwd: Path | None = None, env: dict[str, str] | None = None) -> None:
    display = " ".join(cmd)
    log("EXEC", f"{display} (cwd={cwd or ROOT_DIR})")
    subprocess.run(cmd, cwd=str(cwd or ROOT_DIR), env=env, check=True)


def venv_bin(name: str) -> Path:
    if IS_WIN:
        return VENV_DIR / "Scripts" / f"{name}.exe"
    return VENV_DIR / "bin" / name


def check_python_version() -> None:
    if sys.version_info < (3, 11):
        raise SystemExit(
            f"错误：需要 Python 3.11 及以上版本（当前为 {sys.version.split()[0]}）。\n"
            "请先安装 Python 3.11 或 3.12 后重试：https://www.python.org/downloads/"
        )
    log("CHECK", f"Python {sys.version.split()[0]} ({sys.executable}) OK")


def find_npm() -> str:
    npm = shutil.which("npm.cmd" if IS_WIN else "npm") or shutil.which("npm")
    if not npm:
        raise SystemExit(
            "错误：未检测到 Node.js / npm。\n"
            "请先安装 Node.js 18 LTS 及以上版本（https://nodejs.org/），然后重新运行本脚本。"
        )
    node = shutil.which("node.exe" if IS_WIN else "node") or shutil.which("node")
    if node:
        ver = subprocess.check_output([node, "-v"], text=True).strip()
        log("CHECK", f"Node.js {ver} ({node}) OK")
    return npm


def setup_venv(cn_mirror: bool, with_dev: bool, force_reinstall: bool) -> None:
    py_exe = venv_bin("python")
    if not py_exe.exists():
        log("VENV", f"正在创建隔离虚拟环境：{VENV_DIR}")
        run([sys.executable, "-m", "venv", str(VENV_DIR)])
    else:
        log("VENV", f"复用已有虚拟环境：{VENV_DIR}")

    pip_exe = str(venv_bin("pip"))
    uvicorn_exe = venv_bin("uvicorn")
    pytest_exe = venv_bin("pytest")

    need_install = force_reinstall or (not uvicorn_exe.exists()) or (with_dev and not pytest_exe.exists())
    if not need_install:
        log("BACKEND", "后端依赖已就绪（跳过重复安装，如需重装请加 --reinstall）")
        return

    pip_args = [str(py_exe), "-m", "pip", "install"]
    if cn_mirror:
        pip_args += ["-i", CN_PIP_INDEX]

    log("BACKEND", "正在安装后端依赖（首次会下载 FastAPI / PyMuPDF / RapidOCR / OpenCV 等）...")
    target = f"{BACKEND_DIR}[dev]" if with_dev else str(BACKEND_DIR)
    run(pip_args + ["-e", target])


def build_frontend(cn_mirror: bool, force_rebuild: bool) -> None:
    if DIST_INDEX.exists() and not force_rebuild:
        log("FRONTEND", f"前端产物已存在：{DIST_INDEX}（如需重新构建请加 --rebuild-frontend）")
        return

    npm = find_npm()
    node_modules = FRONTEND_DIR / "node_modules"
    env = os.environ.copy()
    if cn_mirror:
        env["npm_config_registry"] = CN_NPM_REGISTRY

    if not node_modules.exists() or force_rebuild:
        log("FRONTEND", "正在安装前端依赖...")
        install_cmd = [npm, "ci"] if (FRONTEND_DIR / "package-lock.json").exists() else [npm, "install"]
        try:
            run(install_cmd, cwd=FRONTEND_DIR, env=env)
        except subprocess.CalledProcessError:
            run([npm, "install"], cwd=FRONTEND_DIR, env=env)

    log("FRONTEND", "正在构建前端生产静态包（frontend/dist）...")
    run([npm, "run", "build"], cwd=FRONTEND_DIR, env=env)
    if not DIST_INDEX.exists():
        raise SystemExit("错误：前端构建完成但未生成 frontend/dist/index.html")
    log("FRONTEND", "前端构建完成 OK")


def init_database() -> None:
    py_exe = str(venv_bin("python"))
    log("DB", "正在初始化本地 SQLite（WAL + FTS5）数据库...")
    run([py_exe, "-c", "from app.database import init_db; init_db(); print('DB_INIT_OK')"], cwd=BACKEND_DIR)


def run_tests() -> None:
    pytest_exe = venv_bin("pytest")
    if not pytest_exe.exists():
        raise SystemExit("未安装 pytest，请带 --test 运行以自动安装 dev 依赖")
    log("TEST", "正在运行后端全量自动化测试...")
    run([str(pytest_exe), "-v", "tests"], cwd=BACKEND_DIR)


def probe_local_ollama() -> None:
    try:
        with urllib.request.urlopen("http://127.0.0.1:11434/v1/models", timeout=1.5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            models = [m.get("id") for m in data.get("data", []) if isinstance(m, dict) and m.get("id")]
            if models:
                log("LLM", f"检测到本机 Ollama 在线，可用模型：{', '.join(models[:6])}")
            else:
                log("LLM", "检测到本机 Ollama 在线（尚未拉取模型，可运行 ollama pull qwen2.5:14b）")
    except Exception:
        log("LLM", "未检测到本机 Ollama（启动后可在网页「系统与模型设置」中配置云端 API 或本地模型）")


def is_port_open(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex((host, port)) == 0


def start_and_verify(host: str, port: int, open_browser: bool) -> None:
    url = f"http://{host}:{port}"
    health_url = f"{url}/api/v1/health"

    if is_port_open(host, port):
        log("START", f"检测到端口 {port} 已有服务运行，直接校验健康检查：{health_url}")
        try:
            with urllib.request.urlopen(health_url, timeout=3) as resp:
                body = json.loads(resp.read().decode("utf-8"))
                log("HEALTH", f"服务已在线：{body}")
                return
        except Exception as exc:
            raise SystemExit(f"错误：端口 {port} 已被其他程序占用且非本服务：{exc}\n可改用 --port 8010 启动")

    uvicorn_exe = str(venv_bin("uvicorn"))
    log("START", f"正在启动本地服务：{url} （按 Ctrl+C 停止）")
    proc = subprocess.Popen(
        [uvicorn_exe, "app.main:app", "--host", host, "--port", str(port)],
        cwd=str(BACKEND_DIR),
    )
    try:
        ready = False
        for _ in range(40):
            if proc.poll() is not None:
                raise SystemExit(f"错误：服务意外退出（exit code={proc.returncode}）")
            try:
                with urllib.request.urlopen(health_url, timeout=1.5) as resp:
                    if resp.status == 200:
                        ready = True
                        break
            except (urllib.error.URLError, TimeoutError, OSError):
                time.sleep(0.5)
        if not ready:
            proc.terminate()
            raise SystemExit("错误：等待服务就绪超时（20 秒）")

        log("READY", f"契盾已就绪！请在浏览器打开：{url}")
        if open_browser:
            import webbrowser

            webbrowser.open(url)
        proc.wait()
    except KeyboardInterrupt:
        log("STOP", "正在停止本地服务...")
        proc.terminate()
        proc.wait(timeout=5)


def smoke_verify(host: str, port: int) -> None:
    """供 AI 智能体部署后执行：短暂拉起服务校验 /api/v1/health 与首页 200 后退出，确保部署 100% 可用。"""
    uvicorn_exe = str(venv_bin("uvicorn"))
    test_port = port
    while is_port_open(host, test_port):
        test_port += 1
    health_url = f"http://{host}:{test_port}/api/v1/health"
    home_url = f"http://{host}:{test_port}/"
    log("VERIFY", f"正在临时拉起服务执行端到端自检（端口 {test_port}）...")
    proc = subprocess.Popen(
        [uvicorn_exe, "app.main:app", "--host", host, "--port", str(test_port)],
        cwd=str(BACKEND_DIR),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(40):
            if proc.poll() is not None:
                raise SystemExit("自检失败：后端进程启动异常")
            try:
                with urllib.request.urlopen(health_url, timeout=1.5) as r1:
                    h = json.loads(r1.read().decode("utf-8"))
                with urllib.request.urlopen(home_url, timeout=1.5) as r2:
                    html = r2.read().decode("utf-8", errors="ignore")
                if h.get("status") == "ok" and h.get("db_ok") and "<div id=\"root\">" in html:
                    log("VERIFY", f"端到端自检通过！health={h.get('status')}, db_ok={h.get('db_ok')}, frontend=OK")
                    return
            except Exception:
                time.sleep(0.5)
        raise SystemExit("自检失败：未能在 20 秒内通过健康检查与首页检查")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


def main() -> None:
    parser = argparse.ArgumentParser(description="契盾 · 本地智能合同管理系统跨平台一键部署脚本")
    parser.add_argument("--cn-mirror", action="store_true", help="使用国内 pip/npm 镜像源加速安装")
    parser.add_argument("--reinstall", action="store_true", help="强制重新安装后端 Python 依赖")
    parser.add_argument("--rebuild-frontend", action="store_true", help="强制重新构建前端静态产物")
    parser.add_argument("--test", action="store_true", help="安装完成后运行全量自动化测试")
    parser.add_argument("--verify", action="store_true", help="安装完成后执行临时拉起与首页/健康检查自检")
    parser.add_argument("--start", action="store_true", help="安装完成后立即启动本地服务")
    parser.add_argument("--no-browser", action="store_true", help="搭配 --start 时不自动打开浏览器")
    parser.add_argument("--host", default=os.environ.get("LCM_HOST", "127.0.0.1"), help="监听地址（默认 127.0.0.1）")
    parser.add_argument("--port", type=int, default=int(os.environ.get("LCM_PORT", "8000")), help="监听端口（默认 8000）")
    args = parser.parse_args()

    print("============================================================")
    print("  契盾 · 本地智能合同管理系统（个人非商用开源版）一键初始化")
    print("============================================================")

    check_python_version()
    setup_venv(cn_mirror=args.cn_mirror, with_dev=args.test, force_reinstall=args.reinstall)
    build_frontend(cn_mirror=args.cn_mirror, force_rebuild=args.rebuild_frontend)
    init_database()
    probe_local_ollama()

    if args.test:
        run_tests()
    if args.verify:
        smoke_verify(args.host, args.port)
    if args.start:
        start_and_verify(args.host, args.port, open_browser=not args.no_browser)
    else:
        print("\n✅ 部署完成！后续随时运行以下方式启动：")
        if IS_WIN:
            print("   双击项目根目录的 start.bat")
        else:
            print("   ./start.sh")
        print(f"   浏览器访问：http://{args.host}:{args.port}\n")


if __name__ == "__main__":
    main()
