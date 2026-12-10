# -*- coding: utf-8 -*-
"""ai_live_log 目录里的日志文件与解码配置。不移动官方工具。"""
from __future__ import annotations

import configparser
import json
import re
import time
from pathlib import Path

from airoha_mcp import config, util

_KEY_FILES = (
    "status.json",
    "live.log",
    "live_tail.log",
    "bridge.log",
    "tx_log.txt",
    "resp_reliable_last.log",
    "tool_out.log",
)

_log_proc = {"proc": None}


def _live() -> tuple[Path | None, dict | None]:
    return config.require_dir("live")


def live_path() -> Path | None:
    """live.log 的路径（旁路解析器的输出）。目录不存在时返回 None。"""
    folder, err = _live()
    if err:
        return None
    return folder / "live.log"


def log_status() -> dict:
    """status.json 加上关键日志文件的大小和修改时间。"""
    folder, err = _live()
    if err:
        return err
    files = {name: util.file_stat(folder / name) for name in _KEY_FILES}
    status_path = folder / "status.json"
    status = None
    warning = None
    if status_path.is_file():
        try:
            # status.json 带 UTF-8 BOM，必须用 utf-8-sig。
            status = json.loads(status_path.read_text(encoding="utf-8-sig"))
        except json.JSONDecodeError as exc:
            warning = f"status.json 无法解析: {exc}"
        except OSError as exc:
            warning = str(exc)
    else:
        warning = "status.json 不存在（日志旁路可能没启动过）"
    proc = _log_proc.get("proc")
    return {
        "ok": True,
        "dir": str(folder),
        "status": status,
        "files": files,
        "started_by_us": bool(proc is not None and proc.poll() is None),
        "warning": warning,
    }


def log_tail(lines: int = 200) -> dict:
    """读 live_tail.log 末尾。文件不存在时改读 live.log 的末尾。"""
    try:
        lines = max(1, min(int(lines), 2000))
    except (TypeError, ValueError):
        return {"ok": False, "error": "lines 必须是整数", "lines": []}
    folder, err = _live()
    if err:
        return err
    for name in ("live_tail.log", "live.log"):
        path = folder / name
        if path.is_file():
            data = util.tail_lines(path, lines)
            return {"ok": True, "path": str(path), "count": len(data), "lines": data}
    return {
        "ok": False,
        "error": f"找不到 live_tail.log / live.log（目录 {folder}）。日志需要在外部手动启动。",
        "lines": [],
    }


def log_read(max_lines: int = 8000) -> dict:
    """桥接协议 log.read。文件很大时只回尾部，并带 truncated。"""
    folder, err = _live()
    if err:
        return err
    path = folder / "live.log"
    if not path.is_file():
        return {"ok": False, "error": f"找不到 {path}", "lines": []}
    try:
        max_lines = max(1, int(max_lines))
    except (TypeError, ValueError):
        max_lines = 8000
    size = path.stat().st_size
    data = util.tail_lines(path, max_lines, max_bytes=8_000_000)
    truncated = size > 8_000_000 or len(data) >= max_lines
    return {
        "ok": True,
        "path": str(path),
        "bytes": size,
        "truncated": truncated,
        "count": len(data),
        "lines": data,
    }


def log_search(pattern: str, lines: int = 2000, regex: bool = False,
               since_offset: int | None = None, whole_file: bool = False) -> dict:
    """在 live.log（没有则 live_tail.log）里搜索关键词。

    since_offset : 从这个字节偏移开始读（配合 log_mark 做增量搜索）
    whole_file   : 忽略 lines，扫整个文件（大文件慢，按需用）
    默认只扫尾部 lines 行，够快也够用。
    """
    if pattern is None or not str(pattern):
        return {"ok": False, "error": "pattern 不能为空", "matches": []}
    try:
        lines = max(1, min(int(lines), 20000))
    except (TypeError, ValueError):
        return {"ok": False, "error": "lines 必须是整数", "matches": []}
    folder, err = _live()
    if err:
        return err
    path = folder / "live.log"
    if not path.is_file():
        path = folder / "live_tail.log"
    if not path.is_file():
        return {"ok": False, "error": "live.log 与 live_tail.log 都不存在", "matches": []}

    if regex:
        try:
            cre = re.compile(str(pattern), re.IGNORECASE)
        except re.error as exc:
            return {"ok": False, "error": f"正则无效: {exc}", "matches": []}
        test = lambda line: cre.search(line) is not None  # noqa: E731
    else:
        key = str(pattern).lower()
        test = lambda line: key in line.lower()  # noqa: E731

    if since_offset is not None or whole_file:
        size = path.stat().st_size
        start = 0 if whole_file else max(0, min(int(since_offset or 0), size))
        with path.open("rb") as fh:
            fh.seek(start)
            window = fh.read().decode("utf-8", errors="replace").splitlines()
        scope = f"offset {start}..{size}"
    else:
        window = util.tail_lines(path, lines, max_bytes=min(8_000_000, max(65536, lines * 512)))
        scope = f"tail {len(window)} lines"

    matched = [line for line in window if test(line)]
    cap = 200
    return {
        "ok": True,
        "path": str(path),
        "scope": scope,
        "scanned": len(window),
        "count": len(matched),
        "truncated": len(matched) > cap,
        "matches": matched[:cap],
    }


def _match(line: str, pattern: str | None, regex: bool) -> bool:
    if not pattern:
        return True
    if regex:
        return re.search(pattern, line, re.IGNORECASE) is not None
    return pattern.lower() in line.lower()


def log_follow(seconds: float = 10, pattern: str | None = None) -> dict:
    """从 live.log 当前末尾开始，轮询若干秒，返回新出现且匹配的行。

    不回放旧内容。seconds 上限 300，避免 stdio 会话被无限挂住。
    同步轮询即可：MCP 的同步工具跑在工作线程里。
    """
    try:
        seconds = float(seconds)
    except (TypeError, ValueError):
        return {"ok": False, "error": "seconds 必须是数字", "lines": []}
    if seconds < 0:
        return {"ok": False, "error": "seconds 不能为负", "lines": []}
    seconds = min(seconds, 300.0)
    folder, err = _live()
    if err:
        return err
    path = folder / "live.log"
    if not path.is_file():
        return {"ok": False, "error": f"找不到 {path}", "lines": []}
    matched: list[str] = []
    deadline = time.monotonic() + seconds
    try:
        with path.open("rb") as handle:
            handle.seek(0, 2)
            offset = handle.tell()
            while time.monotonic() < deadline and len(matched) < 5000:
                handle.seek(0, 2)
                size = handle.tell()
                if size < offset:
                    offset = 0
                if size > offset:
                    handle.seek(offset)
                    chunk = handle.read(size - offset)
                    offset = handle.tell()
                    for line in util.decode_output(chunk).splitlines():
                        if line and _match(line, pattern, False):
                            matched.append(line)
                            if len(matched) >= 5000:
                                break
                time.sleep(0.3)
    except OSError as exc:
        return {"ok": False, "error": str(exc), "lines": matched}
    return {
        "ok": True,
        "path": str(path),
        "seconds": seconds,
        "pattern": pattern,
        "count": len(matched),
        "lines": matched,
    }


async def follow(filter: str | None = None, interval: float = 0.3,
                 stop_flag=None, last_n: int = 10):
    """桥接协议 log.follow 用的异步生成器。先回放末尾 last_n 行，再跟踪新增。"""
    import asyncio
    folder, err = _live()
    if err or folder is None:
        return
    path = folder / "live.log"
    if path.is_file() and last_n:
        for line in util.tail_lines(path, last_n):
            if _match(line, filter, False):
                yield line
        offset = path.stat().st_size
    else:
        offset = 0
    while True:
        if stop_flag is not None:
            try:
                if getattr(stop_flag, "__await__", None) is not None:
                    if await stop_flag:
                        break
                elif callable(stop_flag) and stop_flag():
                    break
            except Exception:
                pass
        try:
            size = path.stat().st_size if path.is_file() else 0
            if size < offset:
                offset = 0
            if size > offset and path.is_file():
                with path.open("rb") as handle:
                    handle.seek(offset)
                    chunk = handle.read()
                    offset = handle.tell()
                for line in util.decode_output(chunk).splitlines():
                    if line and _match(line, filter, False):
                        yield line
        except OSError:
            pass
        await asyncio.sleep(interval)


_RUNTIME_DIR = Path(__file__).resolve().parent.parent / ".runtime"


def _launcher_script(folder: Path) -> Path | None:
    """在工作区生成 legacy/airoha_live.ps1 的修正副本（不改官方文件）。

    原脚本用 `Split-Path -Parent $MyInvocation.MyCommand.Path` 推 ToolRoot，
    放在 legacy/ 下运行时 ToolRoot 会算成 ai_live_log 而不是 ATK，
    于是 tshark.exe 和 log\\ 的路径全错、解析不出任何日志。
    这里把两个变量钉死：
      $Root     -> <ATK>\\ai_live_log（live.log / live_tail.log / status.json 落点）
      $ToolRoot -> <ATK>            （Wireshark_Release\\tshark.exe 与 log\\ 的落点）
    """
    src = folder / "legacy" / "airoha_live.ps1"
    if not src.is_file():
        return None
    try:
        text = src.read_text(encoding="utf-8-sig")
    except OSError:
        return None
    atk = folder.parent
    text, n_root = re.subn(
        r"\$Root\s*=\s*Split-Path -Parent \$MyInvocation\.MyCommand\.Path",
        lambda _m: "$Root     = '" + str(folder) + "'",
        text,
        count=1,
    )
    text, n_tool = re.subn(
        r"\$ToolRoot\s*=\s*Split-Path -Parent \$Root",
        lambda _m: "$ToolRoot = '" + str(atk) + "'",
        text,
        count=1,
    )
    if not (n_root and n_tool):
        return None
    try:
        _RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
        out = _RUNTIME_DIR / "airoha_live_patched.ps1"
        # 必须带 BOM：原脚本含中文注释，PowerShell 5.1 读无 BOM 的 UTF-8 会按 GBK
        # 解析并把注释里的引号当成字符串边界，直接 ParserError。
        out.write_text(text, encoding="utf-8-sig")
    except OSError:
        return None
    return out


def log_start(filter: str | None = None) -> dict:
    """启动 pcapng 旁路解析器，把设备日志实时转成 live.log。

    优先级：`ai_live_log\\legacy\\airoha_live.ps1`（v3 旁路，工作区生成修正副本后运行）
    → `ai_live_log\\start_ai_live.bat`（旧入口，存在才用）。
    本工具只负责"解析"，不负责打开串口：需要 Airoha LOG 工具已经在写 log\\*.pcapng，
    否则脚本能跑但没有新数据。子进程标准流被丢掉，避免污染 MCP stdio。
    """
    import subprocess
    folder, err = _live()
    if err:
        return err
    script = _launcher_script(folder)
    if script is not None:
        argv = [util.win_bin("powershell"), "-NoProfile", "-ExecutionPolicy", "Bypass",
                "-File", str(script)]
        source = "legacy/airoha_live.ps1 (工作区修正副本)"
    else:
        bat = folder / "start_ai_live.bat"
        if not bat.is_file():
            return {
                "ok": False,
                "error": f"{folder} 下既没有 legacy\\airoha_live.ps1 也没有 start_ai_live.bat",
            }
        argv = ["cmd", "/c", str(bat)]
        source = "start_ai_live.bat"
    if filter:
        argv += ["-Filter", str(filter)]
    try:
        proc = subprocess.Popen(
            argv,
            cwd=str(folder),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            shell=False,
            creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
        )
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    _log_proc["proc"] = proc
    return {
        "ok": True,
        "pid": proc.pid,
        "argv": argv,
        "source": source,
        "note": "需要 Airoha LOG 工具已在往 log\\*.pcapng 写数据，否则不会有新日志。",
    }


def _orphan_parser_pids() -> list[int]:
    """找之前进程拉起、现在没人管的旁路解析器。

    只认命令行里带 airoha_live_patched.ps1 的 powershell，不会误杀用户手动开的官方脚本。
    """
    result = util.powershell_command(
        "$ErrorActionPreference='SilentlyContinue';"
        "Get-CimInstance Win32_Process -Filter \"Name='powershell.exe'\" |"
        " Where-Object { $_.ProcessId -ne $PID -and $_.CommandLine -like '*airoha_live_patched*' } |"
        " Select-Object -ExpandProperty ProcessId",
        timeout=30,
    )
    pids: list[int] = []
    for line in (result.get("stdout") or "").splitlines():
        line = line.strip()
        if line.isdigit():
            pids.append(int(line))
    return pids


def log_stop() -> dict:
    """结束日志旁路解析器。手动开的官方脚本不会被误杀。

    除了本进程自己 `log_start` 拉起的那个，还会顺手清理之前 MCP 进程遗留的
    解析器副本（命令行含 .runtime/airoha_live_patched.ps1），否则它们会一直占着
    pcapng 和 CPU。
    """
    proc = _log_proc.get("proc")
    orphans = _orphan_parser_pids()
    if (proc is None or proc.poll() is not None) and not orphans:
        _log_proc["proc"] = None
        return {
            "ok": False,
            "error": "当前没有在运行的日志解析器。若日志是手动启动的，请手动关闭。",
        }
    stopped: list[int] = []
    if proc is not None and proc.poll() is None:
        pid = proc.pid
        # powershell 会拉起 tshark 子进程；按进程树收，避免留下孤儿。
        util.kill_tree(pid)
        try:
            proc.wait(timeout=5)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        stopped.append(pid)
    for pid in orphans:
        if pid in stopped:
            continue
        util.kill_tree(pid)
        stopped.append(pid)
    _log_proc["proc"] = None
    return {"ok": True, "stopped": True, "pids": stopped, "pid": stopped[0] if stopped else None}


def log_decode_info() -> dict:
    """解析当前 ATK 目录的 logging.ini，列出 msgid bin 路径并检查文件是否存在。"""
    atk, err = config.require_dir("atk")
    if err:
        return err
    ini = atk / "logging.ini"
    if not ini.is_file():
        return {"ok": False, "error": f"找不到 {ini}"}
    parser = configparser.ConfigParser(interpolation=None)
    parser.optionxform = str
    try:
        parser.read(ini, encoding="utf-8-sig")
    except configparser.Error as exc:
        return {"ok": False, "error": f"logging.ini 解析失败: {exc}"}
    except UnicodeDecodeError:
        parser.read(ini, encoding="gbk")
    msgid = []
    for section in parser.sections():
        for key, value in parser.items(section):
            if "msgid" not in key.lower():
                continue
            text = (value or "").strip()
            item = {"section": section, "key": key, "value": text}
            if text and (":" in text or text.startswith("\\\\") or text[:1] in ("/", ".")):
                item["exists"] = Path(text).is_file()
            msgid.append(item)
    parser_py = atk / "app" / "exception_parser.py"
    return {
        "ok": True,
        "path": str(ini),
        "msgid": msgid,
        "exception_parser": {"path": str(parser_py), "exists": parser_py.is_file()},
        "hint": (
            "日志字符串解码依赖 msgid bin（通常是 mcu/dsp 的 log_str.bin）。"
            "bin 缺失或路径失效时，LOG 工具只能看到未解码的 raw。"
            "异常栈解析可参考 ATK 目录下 app/exception_parser.py（只读，不要改官方目录）。"
        ),
    }
