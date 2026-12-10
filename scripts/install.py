#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AIROHA Tool MCP 一键安装。

设计原则（按实际使用场景）：
1. **必须在 AIROHA SDK 项目内运行** —— 本工具服务于"编译 -> 烧录 -> 抓日志"闭环，
   不在项目里没有意义，直接拒绝。
2. **找不到 ATK / Flash Tool 就终止** —— 不"提示后继续"装个半残的。
3. **不假设盘符和路径** —— 项目可能在 D:/E:/U 盘，也可能在 WSL 里。

用法：
    cd <AIROHA SDK 项目目录>
    python <本仓库>/scripts/install.py
    python scripts/install.py --project "D:/work/airoha-sdk-5xy"
    python scripts/install.py --atk "..." --flash "..."     # 显式指定工具
    python scripts/install.py --print-only                  # 只看配置不写文件
    python scripts/install.py --wsl                         # 生成 WSL 客户端配置
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import platform
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from airoha_mcp.sdk import as_windows_path, detect_project  # noqa: E402
from airoha_mcp import serialio  # noqa: E402

CONFIG = ROOT / "config" / "tooldirs.json"
SERVER = ROOT / "airoha_mcp" / "server.py"
REQUIREMENTS = ROOT / "requirements.txt"

ATK_MARKERS = ("Airoha.Tool.Kit.exe", "Airoha.Console.exe")
FLASH_MARKERS = ("AIROHA_Flash_Tool.exe",)


# ---------------------------------------------------------------- 路径探测


def is_wsl() -> bool:
    try:
        return "microsoft" in Path("/proc/version").read_text(encoding="utf-8", errors="ignore").lower()
    except OSError:
        return False


def to_wsl_path(path: Path) -> str:
    """D:/work/x -> /mnt/d/work/x"""
    s = str(path).replace("\\", "/")
    if len(s) > 1 and s[1] == ":":
        return "/mnt/" + s[0].lower() + s[2:]
    return s


def candidate_roots(project_root: Path | None) -> list[Path]:
    """候选扫描根目录，不写死盘符。

    顺序：环境变量 -> 项目同级/父级 -> 用户目录 -> 各盘符常见位置。
    """
    roots: list[Path] = []
    for env in ("AIROHA_TOOL_ROOT", "AIROHA_ROOT"):
        raw = os.environ.get(env)
        if raw:
            roots.append(Path(raw))

    if project_root is not None:
        roots.append(project_root.parent)
        roots.append(project_root.parent / "airoha_all")
        roots.append(project_root / "tools")
        roots.append(project_root.parent / "tools")

    roots.append(Path.home() / "airoha_all")
    roots.append(Path.home() / "AIROHA")

    if os.name == "nt":
        for drive in ("C:", "D:", "E:", "F:", "G:"):
            roots.append(Path(drive + "/airoha_all"))
            roots.append(Path(drive + "/AIROHA"))
    else:
        # WSL：Windows 盘挂在 /mnt/<drive> 下
        for drive in ("c", "d", "e", "f", "g"):
            roots.append(Path("/mnt/" + drive + "/airoha_all"))
            roots.append(Path("/mnt/" + drive + "/AIROHA"))
            roots.append(Path("/mnt/" + drive + "/work/airoha_all"))
    roots.append(Path("C:/Program Files/AIROHA"))
    roots.append(Path("C:/Program Files (x86)/AIROHA"))

    seen, out = set(), []
    for r in roots:
        key = str(r).lower()
        if key not in seen:
            seen.add(key)
            out.append(r)
    return out


def has_markers(path: Path, markers: tuple[str, ...]) -> bool:
    try:
        return path.is_dir() and any((path / m).is_file() for m in markers)
    except OSError:
        return False


def scan_for(markers: tuple[str, ...], extra: list[Path],
             project_root: Path | None = None) -> list[Path]:
    """在候选根目录下扫两层，找带特征文件的目录。"""
    found: list[Path] = []
    for root in list(extra) + candidate_roots(project_root):
        if not root.is_dir():
            continue
        if has_markers(root, markers):
            found.append(root)
            continue
        try:
            children = sorted(root.iterdir())
        except OSError:
            continue
        for child in children:
            if not child.is_dir():
                continue
            if has_markers(child, markers):
                found.append(child)
                continue
            try:
                for grand in sorted(child.iterdir()):
                    if has_markers(grand, markers):
                        found.append(grand)
            except OSError:
                continue

    seen, out = set(), []
    for p in found:
        key = str(p).lower()
        if key not in seen:
            seen.add(key)
            out.append(p)
    return out


def choose(candidates: list[Path], label: str, explicit: str | None) -> Path | None:
    if explicit:
        p = Path(explicit)
        if p.is_dir() and has_markers(p, ATK_MARKERS if label == "ATK" else FLASH_MARKERS):
            return p
        print("  [!] 指定的 " + label + " 目录无效: " + str(p))
        return None
    if not candidates:
        return None
    if len(candidates) == 1:
        return candidates[0]
    print()
    print("找到多个 " + label + " 目录：")
    for i, c in enumerate(candidates, 1):
        print("  " + str(i) + ". " + str(c))
    try:
        raw = input("输入编号（回车默认 1）: ").strip() or "1"
        idx = int(raw) - 1
        if 0 <= idx < len(candidates):
            return candidates[idx]
    except (ValueError, EOFError, KeyboardInterrupt):
        pass
    print("  [!] 输入无效，用第一个")
    return candidates[0]


# ---------------------------------------------------------------- 安装动作


def is_stub_python(path: str) -> bool:
    """判断是不是 Microsoft Store 的 python stub（运行会弹商店，不是真解释器）。"""
    return "WindowsApps" in str(path)


def find_windows_python(explicit: str | None = None) -> str | None:
    """确定跑 MCP server 的 Windows Python。

    按用户要求**不做自动扫描**——Python 可能装在任意位置（本机是
    .workbuddy/binaries/python/...），猜不如让人给。规则：
      1. 显式传了就用它（但要排除 WindowsApps 的 stub）
      2. Windows 上跑 install.py：就是当前 Python
      3. WSL 上跑：返回 None，由调用方提示用户/Agent 提供
    """
    if explicit:
        if is_stub_python(explicit):
            print("  [!] " + explicit + " 是 Microsoft Store 的 python stub，不能用")
            return None
        if not Path(explicit).is_file():
            print("  [!] 指定的 Windows Python 不存在: " + explicit)
            return None
        return explicit
    if os.name == "nt":
        return sys.executable
    return None


def ensure_deps(target_python: str | None = None) -> bool:
    """确保**跑 server 的那个 Python** 有依赖。

    - Windows：就是当前 Python；pip 被 PEP 668 挡住时自动建 .venv
    - WSL：server 在 Windows 跑，这里只检查/安装到那个 Windows Python
    """
    py = target_python or sys.executable
    if os.name != "nt" and target_python is None:
        print("  [!] 当前是 WSL/Linux Python，MCP server 需要 Windows Python（见下方配置）")
        return True

    def has_mcp(exe: str) -> bool:
        r = subprocess.run([exe, "-c", "import mcp"], capture_output=True, text=True)
        return r.returncode == 0

    if has_mcp(py):
        print("  [ok] mcp 已安装 (" + py + ")")
        return True

    if not REQUIREMENTS.is_file():
        print("  [!] 找不到 requirements.txt")
        return False

    print("  安装依赖到 " + py + " ...")
    r = subprocess.run([py, "-m", "pip", "install", "-r", str(REQUIREMENTS)],
                       capture_output=True, text=True)
    if r.returncode == 0 and has_mcp(py):
        print("  [ok] 依赖安装完成")
        return True

    err = ((r.stderr or "") + (r.stdout or "")).lower()
    if "externally-managed" in err or "pep 668" in err or "externally managed" in err:
        venv = ROOT / ".venv"
        print("  系统 Python 禁止 pip（PEP 668），改用 venv: " + str(venv))
        if not venv.is_dir():
            c = subprocess.run([py, "-m", "venv", str(venv)], capture_output=True, text=True)
            if c.returncode != 0:
                print("  [!] 建 venv 失败: " + (c.stderr or "")[-300:])
                return False
        vpy = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        r2 = subprocess.run([str(vpy), "-m", "pip", "install", "-r", str(REQUIREMENTS)],
                            capture_output=True, text=True)
        if r2.returncode == 0 and has_mcp(str(vpy)):
            print("  [ok] 已装进 venv: " + str(vpy))
            print("  [!] 记得把 MCP 配置里的 command 指向这个 venv 的 python")
            return True
        print("  [!] venv 里安装失败: " + (r2.stderr or "")[-400:])
        return False

    print("  [!] 依赖安装失败：")
    print((r.stderr or r.stdout or "")[-800:])
    return False


def write_registry(atk: Path, flash: Path, phys_port: str | None = None) -> bool:
    """写 config/tooldirs.json：保留已有 settings，只更新 dirs / active。

    **路径一律存 Windows 形式**——server 是用 Windows Python 跑的，
    存 /mnt/d/... 会让它把目录判成不存在（冒烟里会看到 flash=no / live=no）。
    """
    try:
        from airoha_mcp.config import DEFAULT_SETTINGS
    except Exception:  # noqa: BLE001
        DEFAULT_SETTINGS = {}

    data = {"version": 1, "roots": [], "dirs": [], "active": {},
            "settings": copy.deepcopy(DEFAULT_SETTINGS)}
    if CONFIG.is_file():
        try:
            data = json.loads(CONFIG.read_text(encoding="utf-8-sig"))
            print("  [ok] 已有注册表，保留 settings")
        except Exception:  # noqa: BLE001
            print("  [!] 现有注册表无法解析，将重建")

    roots = set(data.get("roots") or [])
    dirs = [d for d in (data.get("dirs") or []) if isinstance(d, dict)]
    existing = {str(d.get("path", "")).lower() for d in dirs}

    for path, kind in ((atk, "atk"), (flash, "flash")):
        win = as_windows_path(path) or str(path)
        if win.lower() in existing:
            continue
        dirs.append({"path": win, "type": kind, "enabled": True, "label": path.name})
        existing.add(win.lower())
        roots.add(as_windows_path(path.parent) or str(path.parent))

    data["roots"] = sorted(roots)
    data["dirs"] = dirs

    # 串口：探测到的设备口写进 settings.com.phys
    if phys_port:
        settings = dict(data.get("settings") or {})
        com = dict(settings.get("com") or {})
        com["phys"] = phys_port
        settings["com"] = com
        data["settings"] = settings

    active = dict(data.get("active") or {})
    active["atk"] = as_windows_path(atk) or str(atk)
    active["flash"] = as_windows_path(flash) or str(flash)
    data["active"] = active

    CONFIG.parent.mkdir(parents=True, exist_ok=True)
    tmp = CONFIG.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + chr(10), encoding="utf-8")
    tmp.replace(CONFIG)
    print("  [ok] 注册表已写入 " + str(CONFIG))
    for d in dirs:
        print("       - " + str(d.get("type")) + ": " + str(d.get("path")))
    return True


def mcp_configs(windows_python: str | None, server_windows_path: str) -> dict:
    """生成多套客户端配置。

    关键区别：**谁来启动 server**。
      - Cursor / Claude Desktop（Windows 宿主）：command 必须是 Windows 路径 C:\\...\\python.exe
      - WSL 里的客户端：command 用 /mnt/c/...，但 args 仍是 Windows 路径
    """
    win_py = windows_python or "<Windows Python 路径>"
    win_py_bs = as_windows_path(win_py) if not win_py.startswith("<") else win_py
    wsl_py = to_wsl_path(Path(win_py)) if (win_py and not win_py.startswith("<")) else "<WSL 下的 Windows Python 路径>"

    return {
        "cursor_windows": {
            "_说明": "Cursor / Claude Desktop 等 Windows 宿主客户端用这个",
            "mcpServers": {
                "airoha": {"command": win_py_bs, "args": [server_windows_path]}
            },
        },
        "wsl_client": {
            "_说明": "在 WSL 里跑的客户端用这个（command 是 WSL 路径，args 仍是 Windows 路径）",
            "mcpServers": {
                "airoha": {"command": wsl_py, "args": [server_windows_path]}
            },
        },
    }


def run_smoke(python_exe: str | None = None) -> bool:
    smoke = ROOT / "scripts" / "mcp_smoke.py"
    if not smoke.is_file():
        print("  [!] 找不到 mcp_smoke.py，跳过")
        return True
    py = python_exe or sys.executable
    # 脚本路径也要转：给 Windows Python 传 /mnt/d/... 它打不开
    smoke_arg = as_windows_path(smoke) if os.name != "nt" else str(smoke)
    print("  运行自检（用 " + py + "，不操作硬件）...")
    r = subprocess.run([py, smoke_arg], capture_output=True, text=True, timeout=300)
    for line in (r.stdout or "").strip().splitlines()[-4:]:
        print("     " + line)
    ok = r.returncode == 0 and "SMOKE PASS" in (r.stdout or "")
    print("  [" + ("ok" if ok else "!") + "] 自检" + ("通过" if ok else "失败"))
    return ok


def main() -> int:
    ap = argparse.ArgumentParser(description="AIROHA Tool MCP 安装器")
    ap.add_argument("--project", help="AIROHA SDK 项目目录（默认当前目录）")
    ap.add_argument("--atk", help="ATK 目录（含 Airoha.Tool.Kit.exe）")
    ap.add_argument("--flash", help="Flash Tool 目录（含 AIROHA_Flash_Tool.exe）")
    ap.add_argument("--scan-root", action="append", default=[], help="额外扫描根目录")
    ap.add_argument("--port", help="设备串口，如 COM10（不传则自动探测）")
    ap.add_argument("--print-only", action="store_true", help="只打印配置，不写文件")
    ap.add_argument("--wsl", action="store_true", help="生成 WSL 客户端配置")
    ap.add_argument("--windows-python", help="跑 MCP server 的 Windows Python 路径（WSL 下必填）")
    ap.add_argument("--skip-deps", action="store_true")
    ap.add_argument("--skip-smoke", action="store_true")
    args = ap.parse_args()

    print("=" * 62)
    print("AIROHA Tool MCP 安装")
    print("=" * 62)
    print("仓库位置 : " + str(ROOT))
    print("Python   : " + sys.executable)
    print("版本     : " + platform.python_version())
    print("环境     : " + ("WSL" if is_wsl() else platform.system()))

    if sys.version_info < (3, 10):
        print()
        print("[X] 需要 Python 3.10+")
        return 2

    # ---- [1/5] 项目检测：不在 SDK 项目内直接拒绝 ----
    print()
    print("[1/6] 检查是否在 AIROHA SDK 项目内")
    project_root = Path(args.project).resolve() if args.project else Path.cwd().resolve()
    det = detect_project(project_root)
    print("  项目目录: " + str(project_root))
    if not det.get("is_project"):
        print("  [X] 这里不是 AIROHA SDK 项目，已终止安装。")
        print("      判据: " + str(det.get("error")))
        print("      本工具服务于「编译 -> 烧录 -> 抓日志」闭环，必须在项目目录内安装。")
        print('      项目在别处时用: --project "<项目路径>"')
        return 2
    print("  [ok] 识别为 AIROHA SDK 项目")
    print("       证据: " + ", ".join(det.get("evidence") or []))

    # ---- [2/5] 依赖 ----
    print()
    print("[2/6] 依赖检查")
    # server 必须跑在 Windows Python 上（UIA/COM 只有 Windows 有）
    win_py = find_windows_python(args.windows_python)
    if os.name == "nt":
        win_py = win_py or sys.executable
        print("  server Python: " + win_py)
    else:
        if win_py:
            print("  server Python: " + win_py + "  (Windows Python)")
        else:
            print("  [!] 没找到可用的 Windows Python。")
            print("      MCP server 必须在 Windows 上跑（日志会话/GUI 发令依赖 UIA/COM），")
            print("      WSL 自带的 Python 没有 Windows COM，跑不了这些工具。")
            print("      请在 Windows 上执行 `where python` 拿到路径，然后用：")
            print("        python3 scripts/install.py --windows-python /mnt/c/.../python.exe")
    if not args.skip_deps and win_py:
        if not ensure_deps(win_py):
            print()
            print("  [X] 依赖没装好，已终止（避免装出一个跑不起来的配置）。")
            print("      修好 pip/网络后重跑，或用 --skip-deps 跳过（之后自己装）。")
            return 5

    # ---- [3/5] 探测工具：找不到就终止 ----
    print()
    print("[3/6] 探测官方工具目录")
    extra = [Path(x) for x in args.scan_root]
    atk_cands = scan_for(ATK_MARKERS, extra, project_root)
    flash_cands = scan_for(FLASH_MARKERS, extra, project_root)
    print("  ATK 候选 " + str(len(atk_cands)) + " 个，Flash Tool 候选 " + str(len(flash_cands)) + " 个")

    atk = choose(atk_cands, "ATK", args.atk)
    flash = choose(flash_cands, "Flash Tool", args.flash)

    if atk is None and flash is None:
        print()
        print("  [X] ATK 与 Flash Tool 都没找到，已终止安装。")
        print('      显式指定: --atk "<ATK路径>" --flash "<FlashTool路径>"')
        print("      或设置环境变量 AIROHA_TOOL_ROOT 指向工具根目录")
        return 3
    if atk is None:
        print()
        print("  [X] 没找到 ATK 目录（日志/指令功能依赖它），已终止安装。")
        print('      用 --atk "<路径>" 指定，或设置 AIROHA_TOOL_ROOT')
        return 3
    if flash is None:
        print()
        print("  [X] 没找到 Flash Tool 目录（烧录功能依赖它），已终止安装。")
        print('      用 --flash "<路径>" 指定，或设置 AIROHA_TOOL_ROOT')
        return 3

    print("  ATK       : " + str(atk))
    print("  Flash Tool: " + str(flash))

    # ---- [4/6] 探测串口：不写死，按 USB 特征自动推荐 ----
    print()
    print("[4/6] 探测设备串口")
    phys_port = None
    try:
        gp = serialio.guess_device_ports()
    except Exception as exc:  # noqa: BLE001
        gp = {"ok": False, "error": str(exc)}
    if gp.get("ok"):
        cands = gp.get("candidates") or []
        virtual = gp.get("virtual") or []
        print("  真实 USB 串口 " + str(len(cands)) + " 个，虚拟口 " + str(len(virtual)) + " 个（已排除）")
        for c in cands:
            print("     - " + str(c.get("port")) + "  " + str(c.get("name"))[:50])
        if len(cands) == 1:
            phys_port = str(cands[0].get("port"))
            print("  [ok] 自动选中 " + phys_port)
        elif len(cands) > 1:
            print("  有多个候选，请选择：")
            for i, c in enumerate(cands, 1):
                print("    " + str(i) + ". " + str(c.get("port")) + "  " + str(c.get("name"))[:40])
            try:
                raw = input("  输入编号（回车跳过，稍后手动配）: ").strip()
                if raw:
                    idx = int(raw) - 1
                    if 0 <= idx < len(cands):
                        phys_port = str(cands[idx].get("port"))
            except (ValueError, EOFError, KeyboardInterrupt):
                pass
            if phys_port:
                print("  [ok] 已选 " + phys_port)
            else:
                print("  [!] 未选择，稍后可用 tooldirs_update_settings 配")
                print("      不确定就问用户，别随便挑一个口试")
        else:
            print("  [!] 没找到真实 USB 串口（设备没插？）")
            print("      插好设备后重跑，或用 --port COMx 指定")
            print("      若仍不确定：直接问用户设备接的是哪个口，不要自己猜")
    else:
        print("  [!] 串口探测失败: " + str(gp.get("error")))
    if args.port:
        phys_port = args.port
        print("  用 --port 指定: " + phys_port)

    # ---- [5/6] 写注册表 ----
    print()
    print("[5/6] 写注册表")
    if args.print_only:
        print("  (--print-only，跳过写入)")
    elif not write_registry(atk, flash, phys_port):
        return 4

    # ---- [5/5] 配置 + 自检 ----
    print()
    print("[6/6] 生成 MCP 配置")
    print()
    print("把下面这段加进 MCP 客户端配置（Claude Code / Cursor / 其它）：")
    print()
    server_win = as_windows_path(SERVER) or str(SERVER)
    cfgs = mcp_configs(win_py, server_win)
    print("【Cursor / Claude Desktop（Windows 宿主）】——公司常用，优先用这个")
    print(json.dumps(cfgs["cursor_windows"], ensure_ascii=False, indent=2))
    print()
    print("【WSL 里的客户端】")
    print(json.dumps(cfgs["wsl_client"], ensure_ascii=False, indent=2))
    print()

    if not win_py:
        print("  [!] 没指定 Windows Python，上面 command 是占位符，MCP 起不来。")
        print("      在 Windows 上执行 `where python` 拿到路径（或让 AI Agent 去找），然后：")
        print("        python3 scripts/install.py --windows-python <Windows Python 路径>")
        print()

    if not args.skip_smoke and not args.print_only:
        run_smoke(win_py)

    print()
    print("=" * 62)
    print("完成。常用命令：")
    py_hint = win_py or sys.executable
    smoke_hint = as_windows_path(ROOT / "scripts" / "mcp_smoke.py") if os.name != "nt" else str(ROOT / "scripts" / "mcp_smoke.py")
    upd_hint = as_windows_path(ROOT / "scripts" / "update.py") if os.name != "nt" else str(ROOT / "scripts" / "update.py")
    print("  自检 : " + py_hint + " " + smoke_hint)
    print("  更新 : " + py_hint + " " + upd_hint)
    print("  闭环 : 调 sdk_sync 工具，把 SDK 产物接到 ATK / Flash Tool")
    print("=" * 62)
    return 0


if __name__ == "__main__":
    sys.exit(main())
