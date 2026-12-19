#!/usr/bin/env python3
"""契盾发布前全量自动化验收门禁脚本（后端 pytest + 前端 Vitest + TypeScript/Vite 构建）。"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FRONTEND_DIR = ROOT / "frontend"


def _find_python() -> str:
    candidates = [
        ROOT / ".venv" / "bin" / "python",
        ROOT / ".venv" / "Scripts" / "python.exe",
    ]
    for cand in candidates:
        if cand.exists():
            return str(cand)
    return sys.executable


def _find_npm() -> str:
    npm = shutil.which("npm")
    if npm:
        return npm
    fallback = Path.home() / ".local" / "bin" / "npm"
    if fallback.exists():
        return str(fallback)
    raise RuntimeError("未找到 npm，请确保 Node.js/npm 已加入 PATH")


def _run_step(name: str, cmd: list[str], cwd: Path, env: dict[str, str]) -> bool:
    print(f"\n{'=' * 68}")
    print(f"[GATE] {name}")
    print(f"       cmd: {' '.join(cmd)}")
    print(f"       cwd: {cwd}")
    print(f"{'=' * 68}")
    t0 = time.perf_counter()
    proc = subprocess.run(cmd, cwd=str(cwd), env=env)
    elapsed = time.perf_counter() - t0
    ok = proc.returncode == 0
    status = "PASS" if ok else f"FAIL (exit={proc.returncode})"
    print(f"[GATE] {name} -> {status} ({elapsed:.2f}s)")
    return ok


def main() -> int:
    env = os.environ.copy()
    local_bin = str(Path.home() / ".local" / "bin")
    if local_bin not in env.get("PATH", ""):
        env["PATH"] = f"{local_bin}{os.pathsep}{env.get('PATH', '')}"

    py = _find_python()
    npm = _find_npm()

    steps = [
        ("1/3 后端全量测试 (pytest)", [py, "-m", "pytest", "backend/tests/", "-v"], ROOT),
        ("2/3 前端关键流程测试 (Vitest)", [npm, "test"], FRONTEND_DIR),
        ("3/3 前端类型校验与生产构建 (tsc + vite build)", [npm, "run", "build"], FRONTEND_DIR),
    ]

    results: list[tuple[str, bool]] = []
    for name, cmd, cwd in steps:
        ok = _run_step(name, cmd, cwd, env)
        results.append((name, ok))
        if not ok:
            print(f"\n❌ 发布门禁中断：{name} 未通过。")
            break

    print(f"\n{'=' * 68}")
    print("契盾发布前检查汇总：")
    for name, ok in results:
        print(f"  {'✅' if ok else '❌'} {name}")
    print(f"{'=' * 68}")

    return 0 if all(ok for _, ok in results) and len(results) == len(steps) else 1


if __name__ == "__main__":
    raise SystemExit(main())
