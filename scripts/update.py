#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AIROHA Tool MCP 更新：拉代码 -> 装依赖 -> 检查注册表 -> 自检。

用法：
    python scripts/update.py                 # 完整更新
    python scripts/update.py --check         # 只看有没有新版本，不动手
    python scripts/update.py --no-pull       # 不拉代码，只重装依赖 + 自检
    python scripts/update.py --force         # 有本地改动也强制更新（会 stash）

设计原则：**手动更新、显式确认**。不做后台自动更新，避免别人用着用着被换掉。
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config" / "tooldirs.json"
REQUIREMENTS = ROOT / "requirements.txt"
REGISTRY_VERSION = 1


def run(argv: list[str], cwd: Path | None = None, timeout: int = 120) -> tuple[int, str]:
    try:
        r = subprocess.run(argv, cwd=str(cwd or ROOT), capture_output=True,
                           text=True, timeout=timeout)
        return r.returncode, ((r.stdout or "") + (r.stderr or "")).strip()
    except FileNotFoundError:
        return 127, f"命令不存在: {argv[0]}"
    except subprocess.TimeoutExpired:
        return 124, "超时"
    except Exception as exc:  # noqa: BLE001
        return 1, f"{type(exc).__name__}: {exc}"


def git(args: list[str]) -> tuple[int, str]:
    return run(["git"] + args)


def is_git_repo() -> bool:
    return (ROOT / ".git").exists()


def current_branch() -> str:
    code, out = git(["rev-parse", "--abbrev-ref", "HEAD"])
    return out.strip() if code == 0 else ""


def local_changes() -> str:
    code, out = git(["status", "--porcelain"])
    return out.strip() if code == 0 else ""


def has_remote(name: str = "origin") -> bool:
    code, out = git(["remote"])
    return code == 0 and name in out.split()


def check_updates() -> tuple[bool, str]:
    """fetch 后比较本地与上游。返回 (有新版本?, 说明)。"""
    if not is_git_repo():
        return False, "不是 git 仓库（可能是解压安装），无法检查更新"
    if not has_remote():
        return False, "未配置远程仓库（git remote add origin <url> 之后才能更新）"
    branch = current_branch()
    if not branch:
        return False, "拿不到当前分支"
    code, out = git(["fetch", "--quiet", "origin", branch])
    if code != 0:
        return False, f"fetch 失败: {out[:200]}"
    code, behind = git(["rev-list", "--count", f"HEAD..origin/{branch}"])
    if code != 0:
        return False, f"比较失败: {behind[:200]}"
    n = int((behind or "0").strip() or 0)
    if n == 0:
        return False, "已是最新"
    code, log = git(["log", "--oneline", f"HEAD..origin/{branch}"])
    return True, f"落后 {n} 个提交：\n{log}"


def check_registry() -> bool:
    """检查注册表版本；不兼容时给出提示（不自动改）。"""
    if not CONFIG.is_file():
        print("  [!] 注册表不存在，请先跑 python scripts/install.py")
        return False
    try:
        data = json.loads(CONFIG.read_text(encoding="utf-8-sig"))
    except Exception as exc:  # noqa: BLE001
        print(f"  [!] 注册表无法解析: {exc}")
        return False
    ver = int(data.get("version") or 0)
    if ver != REGISTRY_VERSION:
        print(f"  [!] 注册表版本 {ver} != 期望 {REGISTRY_VERSION}，"
              f"请检查 {CONFIG} 或重跑 install.py（会保留 settings）")
        return False
    dirs = data.get("dirs") or []
    alive = [d for d in dirs if Path(str(d.get("path", ""))).is_dir()]
    print(f"  [ok] 注册表 v{ver}，{len(dirs)} 个目录（{len(alive)} 个仍存在）")
    if len(alive) < len(dirs):
        print("  [!] 有目录已失效，建议跑 install.py 重新探测")
    return True


def main() -> int:
    ap = argparse.ArgumentParser(description="AIROHA Tool MCP 更新器")
    ap.add_argument("--check", action="store_true", help="只检查更新，不执行")
    ap.add_argument("--no-pull", action="store_true", help="不拉代码")
    ap.add_argument("--force", action="store_true", help="有本地改动也强制更新（先 stash）")
    ap.add_argument("--skip-smoke", action="store_true", help="跳过自检")
    args = ap.parse_args()

    print("=" * 60)
    print("AIROHA Tool MCP 更新")
    print("=" * 60)
    print(f"仓库: {ROOT}")

    # 1) 检查
    print("\n[1/4] 检查更新")
    has_new, msg = check_updates()
    print("  " + msg.replace("\n", "\n  "))

    if args.check:
        return 0

    if has_new and not args.no_pull:
        dirty = local_changes()
        if dirty and not args.force:
            print("\n[!] 有本地未提交改动，已停止。")
            print("    先提交/丢弃，或加 --force（会 git stash）")
            print("    改动：")
            for line in dirty.splitlines()[:10]:
                print("      " + line)
            return 4
        if dirty:
            print("\n  本地有改动，stash 中...")
            code, out = git(["stash", "push", "-u", "-m", "auto-stash by update.py"])
            print(f"    {'ok' if code == 0 else '失败: ' + out[:200]}")

        print("\n[2/4] 拉取代码")
        branch = current_branch() or "main"
        code, out = git(["pull", "--ff-only", "origin", branch])
        print(f"  {'ok' if code == 0 else '失败'}")
        if out:
            for line in out.splitlines()[:12]:
                print("    " + line)
        if code != 0:
            print("\n  [!] 拉取失败。若本地有冲突，请手动处理后重试。")
            return 5
    else:
        print("\n[2/4] 跳过拉取")

    # 2) 依赖
    print("\n[3/4] 更新依赖")
    if REQUIREMENTS.is_file():
        code, out = run([sys.executable, "-m", "pip", "install", "-r", str(REQUIREMENTS), "--upgrade"], timeout=600)
        print(f"  {'ok' if code == 0 else '失败'}")
        if code != 0:
            print("  " + out[-500:])
    else:
        print("  [!] 找不到 requirements.txt")

    # 3) 注册表
    print("\n[4/4] 检查注册表")
    registry_ok = check_registry()

    # 4) 自检
    if not args.skip_smoke and registry_ok:
        smoke = ROOT / "scripts" / "mcp_smoke.py"
        if smoke.is_file():
            print("\n自检中...")
            code, out = run([sys.executable, str(smoke)], timeout=300)
            for line in out.splitlines()[-4:]:
                print("  " + line)
            print(f"  [{'ok' if code == 0 else '!'}] {'通过' if code == 0 else '失败'}")

    print("\n" + "=" * 60)
    print("更新完成。若客户端有缓存，请重启客户端。")
    print("=" * 60)
    return 0


if __name__ == "__main__":
    sys.exit(main())
