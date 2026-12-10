# -*- coding: utf-8 -*-
"""子进程、文本解码、文件尾部读取。"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path


def decode_output(data: bytes | None) -> str:
    """解码外部程序输出。

    PowerShell 管道经常是 UTF-16（带 BOM 或夹着 NUL），先识别掉。
    其余按约定：utf-8 strict → gbk strict → utf-8 replace。
    airoha_inject.exe 的控制台输出是 GBK，走第二条。
    """
    if not data:
        return ""
    if data.startswith(b"\xff\xfe"):
        return data.decode("utf-16-le", errors="replace")
    if data.startswith(b"\xfe\xff"):
        return data.decode("utf-16-be", errors="replace")
    sample = data[:80]
    # ASCII 的 UTF-16LE 会让 utf-8 strict 也“成功”（NUL 合法），必须先拦下来。
    if len(sample) >= 4 and sample[1:2] == b"\x00" and sample.count(0) >= 4:
        try:
            return data.decode("utf-16-le")
        except UnicodeDecodeError:
            pass
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        try:
            return data.decode("gbk")
        except UnicodeDecodeError:
            return data.decode("utf-8", errors="replace")


def is_wsl() -> bool:
    """当前 Python 是不是跑在 WSL 里。"""
    if os.name == "nt":
        return False
    try:
        return "microsoft" in Path("/proc/version").read_text(encoding="utf-8", errors="ignore").lower()
    except OSError:
        return False


_WSL_WIN_BINS = {
    "powershell": "/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe",
    "tasklist": "/mnt/c/Windows/System32/tasklist.exe",
    "taskkill": "/mnt/c/Windows/System32/taskkill.exe",
    "cmd": "/mnt/c/Windows/System32/cmd.exe",
    "wmic": "/mnt/c/Windows/System32/wbem/WMIC.exe",
    "reg": "/mnt/c/Windows/System32/reg.exe",
}


def win_bin(name: str) -> str:
    """Windows 工具的可执行路径。

    WSL 里有两个坑：
    1. PATH 里常常没有 /mnt/c/Windows/...（appendWindowsPath 被关掉），
       直接叫 `powershell` 会报"找不到程序"；
    2. 就算 PATH 有，也常需要 .exe 后缀。
    所以这里优先返回**绝对路径**，找不到再退回 `name.exe`。
    """
    if os.name == "nt" or not is_wsl():
        return name
    key = name.lower()
    if key.endswith(".exe"):
        key = key[:-4]
    cand = _WSL_WIN_BINS.get(key)
    if cand and Path(cand).is_file():
        return cand
    return name if name.lower().endswith(".exe") else name + ".exe"


def run_cmd(argv: list[str], timeout: float, cwd: str | None = None) -> dict:
    """运行外部命令。capture_output、超时、统一解码。

    返回 {"ok","returncode","stdout","stderr","argv"}。
    ok 仅表示退出码为 0；调用方若要解释 2/3/4 这类业务码，请看 returncode。
    任何异常都收成 ok=false，不向外抛。
    """
    argv = [str(a) for a in argv]
    try:
        proc = subprocess.run(
            argv,
            capture_output=True,
            timeout=timeout,
            cwd=cwd,
            shell=False,
        )
        return {
            "ok": proc.returncode == 0,
            "returncode": proc.returncode,
            "stdout": decode_output(proc.stdout).strip(),
            "stderr": decode_output(proc.stderr).strip(),
            "argv": argv,
        }
    except subprocess.TimeoutExpired as exc:
        return {
            "ok": False,
            "returncode": None,
            "stdout": decode_output(exc.stdout).strip() if exc.stdout else "",
            "stderr": decode_output(exc.stderr).strip() if exc.stderr else "",
            "argv": argv,
            "error": f"执行超时 (> {timeout:.0f}s)",
        }
    except FileNotFoundError:
        return {
            "ok": False,
            "returncode": None,
            "stdout": "",
            "stderr": "",
            "argv": argv,
            "error": f"找不到程序: {argv[0]}",
        }
    except Exception as exc:  # noqa: BLE001 — 工具边界必须吞掉异常
        return {
            "ok": False,
            "returncode": None,
            "stdout": "",
            "stderr": "",
            "argv": argv,
            "error": f"{type(exc).__name__}: {exc}",
        }


def powershell_file(ps1: str, extra: list[str] | None, timeout: float,
                    cwd: str | None = None) -> dict:
    """用固定参数调用 .ps1。本仓库不编写 ps1，只调用官方目录里的脚本。"""
    argv = [
        win_bin("powershell"), "-NoProfile", "-ExecutionPolicy", "Bypass",
        "-File", ps1,
    ]
    if extra:
        argv.extend(str(a) for a in extra)
    return run_cmd(argv, timeout=timeout, cwd=cwd)


def powershell_command(script: str, timeout: float, cwd: str | None = None) -> dict:
    """一次性 PowerShell 命令（没有对应 .ps1 时使用，例如枚举串口）。"""
    argv = [
        win_bin("powershell"), "-NoProfile", "-ExecutionPolicy", "Bypass",
        "-Command", script,
    ]
    return run_cmd(argv, timeout=timeout, cwd=cwd)


def process_running(image: str, timeout: float = 10) -> dict:
    """用 tasklist 判断某个 exe 是否在跑。image 例如 serial_bridge.exe。"""
    result = run_cmd(
        [win_bin("tasklist"), "/FI", f"IMAGENAME eq {image}", "/FO", "CSV", "/NH"],
        timeout=timeout,
    )
    text = ((result.get("stdout") or "") + "\n" + (result.get("stderr") or "")).strip()
    lowered = text.lower()
    if not result.get("ok") and result.get("returncode") not in (0, None):
        # tasklist 在“没有匹配进程”时仍可能返回 0；真正失败才报错。
        if "error" in lowered or result.get("error"):
            return {
                "ok": False,
                "running": False,
                "image": image,
                "error": result.get("error") or text[:300],
            }
    absent = ("no tasks" in lowered) or ("没有运行" in text) or ("info:" in lowered and image.lower() not in lowered)
    running = (image.lower() in lowered) and not absent
    return {"ok": True, "running": running, "image": image}


def pid_running(pid: int, timeout: float = 10) -> bool:
    """按 pid 判断进程是否还活着。"""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    result = run_cmd(
        [win_bin("tasklist"), "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
        timeout=timeout,
    )
    text = (result.get("stdout") or "").lower()
    if "no tasks" in text or "info:" in text:
        return False
    return f'"{pid}"' in text


def tail_lines(path: Path, n: int, max_bytes: int | None = None) -> list[str]:
    """只读文件尾部 n 行，避免把几百 MB 的 live.log 整文件读进内存。"""
    n = int(n)
    if n <= 0 or not path.is_file():
        return []
    size = path.stat().st_size
    take = max_bytes if max_bytes is not None else max(65536, n * 512)
    take = min(size, max(take, 1))
    with path.open("rb") as handle:
        partial = size > take
        if partial:
            handle.seek(size - take)
        data = handle.read()
    text = decode_output(data)
    lines = text.splitlines()
    if partial and lines:
        lines = lines[1:]
    return lines[-n:]


def file_stat(path: Path) -> dict:
    if not path.is_file():
        return {"path": str(path), "exists": False}
    st = path.stat()
    from datetime import datetime
    return {
        "path": str(path),
        "exists": True,
        "size": st.st_size,
        "mtime": datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds"),
    }


def read_xml_text(path: Path) -> str:
    """读官方 XML。ListAtCommand / ListRawCommand 是 utf-16。"""
    data = path.read_bytes()
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = data.decode("utf-16")
    elif data.startswith(b"\xef\xbb\xbf"):
        text = data.decode("utf-8-sig")
    elif b"\x00" in data[:200]:
        text = data.decode("utf-16")
    else:
        text = decode_output(data)
    return text.lstrip("\ufeff")


def kill_tree(pid: int) -> None:
    """结束进程及其子进程。失败时静默，调用方还有 proc.kill() 兜底。"""
    if not pid:
        return
    try:
        subprocess.run(
            ["taskkill", "/PID", str(pid), "/T", "/F"],
            capture_output=True,
            timeout=10,
            shell=False,
        )
    except Exception:
        pass


def truncate(text: str, limit: int = 2000) -> str:
    if text is None:
        return ""
    text = str(text)
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n... (截断, 原长 {len(text)})"


def which_env(name: str) -> str | None:
    value = os.environ.get(name)
    if value is None or not str(value).strip():
        return None
    return str(value).strip()
