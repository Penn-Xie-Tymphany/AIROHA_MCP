# -*- coding: utf-8 -*-
"""btapi 直连通道：不开任何窗口地抓日志、发命令。

架构（实测依据见 docs/ATK_SILENT_AND_DIRECT_API.md 2.5）：

    32 位宿主 atk_direct_host.exe
        - 反射调用 Airoha.Project.dll 的 BtApiManager/BtApiHandle
        - openComport(port, "3000000", true, "RACE", null) 保持串口打开
        - 从 stdin 读命令，stdout 输出 JSON 行
    64 位 Python（本模块）
        - 管理宿主生命周期
        - 直接 tail btapi 的 slot0_*.txt，解析 [RxP] 行拿到原始帧
        - 用 race.race_parse 解析帧，从 0x0F40 提取明文日志

为什么日志从 btapi 的调试日志读：实测 regCallbackDevice 注册成功（
CallbackManager, register = DUT, filter = 0, cb = 0x...）但一次都不触发，
它管的是设备事件不是日志流；而 LogService 会把每一帧完整写进
log/slot0_*.txt 的 [RxP n] hex 行，20 秒采样 345 帧、长度 100% 匹配。
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time
from pathlib import Path

from airoha_mcp import config, race, util

_ROOT = Path(__file__).resolve().parent.parent
_HOST_SRC = _ROOT / "scripts" / "atk_probe" / "atk_direct_host.cs"
_HOST_EXE = _ROOT / ".runtime" / "atk_direct_host.exe"
_RX_RE = re.compile(r"\[RxP\s+(\d+)\]\s*([0-9A-Fa-f]+)")

_state: dict = {"proc": None, "log_path": None, "port": None, "offset": 0}


# ------------------------------------------------------------------ 宿主管理


def host_available() -> dict:
    """宿主 exe 是否就绪；缺失时自动用 32 位 csc 编译（ATK 全是 x86，必须 32 位）。"""
    if _HOST_EXE.is_file():
        return {"ok": True, "exe": str(_HOST_EXE)}
    if not _HOST_SRC.is_file():
        return {"ok": False, "error": f"找不到源码 {_HOST_SRC}"}
    csc = (Path(os.environ.get("WINDIR", r"C:\Windows"))
           / "Microsoft.NET" / "Framework" / "v4.0.30319" / "csc.exe")
    if not csc.is_file():
        return {"ok": False, "error": f"找不到 csc.exe: {csc}", "hint": "需要 .NET Framework 4.x"}
    _HOST_EXE.parent.mkdir(parents=True, exist_ok=True)
    result = util.run_cmd(
        [str(csc), "/nologo", "/platform:x86", f"/out:{_HOST_EXE}", str(_HOST_SRC)],
        timeout=120,
    )
    if not _HOST_EXE.is_file():
        return {
            "ok": False,
            "error": "编译失败",
            "stdout": (result.get("stdout") or "")[:500],
            "stderr": (result.get("stderr") or "")[:500],
        }
    return {"ok": True, "exe": str(_HOST_EXE), "compiled": True}


def start(port: str | None = None, timeout: float = 20.0) -> dict:
    """启动常驻宿主并打开串口。不创建任何窗口。"""
    ready = host_available()
    if not ready.get("ok"):
        return ready
    atk, err = config.require_dir("atk")
    if err:
        return err
    if _state.get("proc") is not None and _state["proc"].poll() is None:
        return {"ok": True, "already_running": True, "port": _state.get("port")}

    com = config.get_settings().get("com") or {}
    target = (port or com.get("phys") or "COM10").strip()

    try:
        proc = subprocess.Popen(
            [str(_HOST_EXE), str(atk), target],
            cwd=str(atk),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    deadline = time.time() + timeout
    log_path = None
    while time.time() < deadline:
        line = proc.stdout.readline()
        if not line:
            if proc.poll() is not None:
                break
            continue
        line = line.strip()
        if not line:
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if event.get("event") == "ready":
            log_path = event.get("log_path") or None
            break
        if event.get("event") == "error":
            proc.kill()
            return {"ok": False, "error": event.get("message") or "宿主启动失败"}

    if log_path is None and proc.poll() is not None:
        err_text = (proc.stderr.read() or "")[:400] if proc.stderr else ""
        return {"ok": False, "error": f"宿主退出: {err_text or '无输出'}"}

    _state.update({"proc": proc, "log_path": log_path, "port": target, "offset": 0})
    return {
        "ok": True,
        "port": target,
        "log_path": log_path,
        "pid": proc.pid,
        "note": "串口已由 btapi 独占；此时 GUI 打不开同一个口。",
    }


def stop(timeout: float = 8.0) -> dict:
    """发 close 命令并回收宿主。"""
    proc = _state.get("proc")
    if proc is None:
        return {"ok": False, "error": "当前没有运行中的直连宿主"}
    steps: list[str] = []
    try:
        if proc.poll() is None:
            proc.stdin.write("close\n")
            proc.stdin.flush()
            steps.append("sent close")
    except Exception:  # noqa: BLE001
        pass
    try:
        proc.wait(timeout=timeout)
        steps.append("exited")
    except Exception:  # noqa: BLE001
        util.kill_tree(proc.pid)
        steps.append("killed")
    _state.update({"proc": None, "log_path": None, "port": None, "offset": 0})
    return {"ok": True, "steps": steps}


def status() -> dict:
    proc = _state.get("proc")
    running = bool(proc is not None and proc.poll() is None)
    log = Path(_state["log_path"]) if _state.get("log_path") else None
    stat = util.file_stat(log) if log else {}
    return {
        "ok": True,
        "running": running,
        "pid": proc.pid if running else None,
        "port": _state.get("port"),
        "log_path": str(log) if log else None,
        "log_size": stat.get("size"),
        "log_mtime": stat.get("mtime"),
        "host_exe": str(_HOST_EXE),
    }


# ------------------------------------------------------------------ 发命令


def _call(cmd: str, timeout: float = 10.0) -> dict:
    proc = _state.get("proc")
    if proc is None or proc.poll() is not None:
        return {"ok": False, "error": "直连宿主没在运行，先 atk_direct_start"}
    try:
        proc.stdin.write(cmd + "\n")
        proc.stdin.flush()
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"写 stdin 失败: {exc}"}

    deadline = time.time() + timeout
    while time.time() < deadline:
        line = proc.stdout.readline()
        if not line:
            if proc.poll() is not None:
                return {"ok": False, "error": "宿主已退出"}
            continue
        try:
            event = json.loads(line.strip())
        except json.JSONDecodeError:
            continue
        if event.get("event") == "result":
            return {"ok": bool(event.get("ok")), **event}
        if event.get("event") == "error":
            return {"ok": False, "error": event.get("message")}
    return {"ok": False, "error": "等待宿主响应超时"}


def send_hex(hex_str: str) -> dict:
    """发送原始 RACE 帧（十六进制串）。"""
    text = str(hex_str or "").strip()
    if not text:
        return {"ok": False, "error": "hex 不能为空"}
    return _call(f"send {text}")


def send_at(at_cmd: str) -> dict:
    """发送 AT 命令（宿主自动包成 RACE_AT_CMD_WITH_RESPONSE 帧，raceid 0x0F92）。"""
    text = str(at_cmd or "").strip()
    if not text:
        return {"ok": False, "error": "at_cmd 不能为空"}
    return _call(f"at {text}")


# ------------------------------------------------------------------ 读日志


def read_frames(since_offset: int | None = None, max_bytes: int = 4_000_000) -> dict:
    """从 btapi 的 slot0 日志里读新增的 [RxP] 帧。

    返回原始帧（hex）和解析结果；0x0F40 帧会额外带 plaintext 字段。
    """
    log = Path(_state["log_path"]) if _state.get("log_path") else None
    if log is None or not log.is_file():
        return {"ok": False, "error": "还没有日志文件，先 atk_direct_start"}

    size = log.stat().st_size
    start = _state.get("offset", 0) if since_offset is None else int(since_offset)
    if size < start:  # 文件被轮转
        start = 0
    if size == start:
        return {"ok": True, "frames": [], "plaintext": [], "offset": size, "new_bytes": 0}

    with log.open("rb") as fh:
        fh.seek(start)
        raw = fh.read(min(size - start, max_bytes))
    text = raw.decode("utf-8", errors="replace")
    # 末尾可能是半行，回退到最后一个换行
    cut = text.rfind("\n")
    if cut >= 0:
        consumed = len(text[: cut + 1].encode("utf-8"))
        text = text[: cut + 1]
    else:
        consumed = 0
        text = ""

    frames: list[dict] = []
    plaintext: list[str] = []
    for line in text.splitlines():
        match = _RX_RE.search(line)
        if not match:
            continue
        parsed = race.race_parse(match.group(2))
        for fr in parsed.get("frames") or []:
            item = {
                "type": fr.get("type"),
                "raceid": fr.get("raceid"),
                "len": fr.get("len"),
                "hex": fr.get("hex"),
            }
            if str(fr.get("raceid")) == "0x0F40":
                body = bytes.fromhex((fr.get("payload_hex") or "").replace(" ", ""))
                idx = body.find(b"[M:")
                if idx >= 0:
                    msg = body[idx:].split(b"\x00")[0].decode("utf-8", errors="replace")
                    item["plaintext"] = msg
                    plaintext.append(msg)
            frames.append(item)

    _state["offset"] = start + consumed
    return {
        "ok": True,
        "frames": frames,
        "plaintext": plaintext,
        "frame_count": len(frames),
        "plaintext_count": len(plaintext),
        "offset": _state["offset"],
        "new_bytes": consumed,
    }


def search_plaintext(keywords: list[str] | str, since_offset: int | None = None) -> dict:
    """在新增的明文日志里搜关键词。"""
    words = [keywords] if isinstance(keywords, str) else list(keywords or [])
    words = [w for w in words if str(w).strip()]
    if not words:
        return {"ok": False, "error": "keywords 不能为空"}
    data = read_frames(since_offset=since_offset)
    if not data.get("ok"):
        return data
    low = [w.lower() for w in words]
    hits = [t for t in data["plaintext"] if any(w in t.lower() for w in low)]
    return {
        "ok": True,
        "keywords": words,
        "hits": hits,
        "hit_count": len(hits),
        "scanned_plaintext": data["plaintext_count"],
        "offset": data["offset"],
    }


def wait_for(keywords: list[str] | str, timeout_sec: float = 60.0,
             poll: float = 0.5) -> dict:
    """轮询等关键词出现在明文日志里。"""
    words = [keywords] if isinstance(keywords, str) else list(keywords or [])
    words = [w for w in words if str(w).strip()]
    if not words:
        return {"ok": False, "error": "keywords 不能为空"}
    deadline = time.time() + max(0.0, float(timeout_sec))
    seen = 0
    while True:
        data = read_frames()
        if data.get("ok"):
            seen += data.get("plaintext_count", 0)
            low = [w.lower() for w in words]
            hits = [t for t in data["plaintext"] if any(w in t.lower() for w in low)]
            if hits:
                return {"ok": True, "hits": hits, "hit_count": len(hits),
                        "scanned": seen, "offset": data["offset"]}
        if time.time() >= deadline:
            return {"ok": False, "error": f"{timeout_sec}s 内没等到 {words}",
                    "scanned": seen}
        time.sleep(poll)
