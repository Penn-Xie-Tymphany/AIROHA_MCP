# -*- coding: utf-8 -*-
"""日志会话：一键开 LOG 工具 + 连串口 + 录制 + 旁路解析，以及定范围抓取。

把"硬件插好之后，AI 自己把日志跑起来"这件事封装成一个状态机：

    start()   -> 启动 ATK logging_tool -> 选端口 -> Connect -> Wireshark 录制
                 -> 启动 legacy/airoha_live.ps1 旁路（输出 live.log）
    mark()    -> 记下 live.log 当前字节偏移，作为"定范围抓取"的起点
    watch()   -> 从某个 mark 开始轮询 live.log，等关键词出现（带超时）
    slice()   -> 取两个 mark 之间的日志片段，可按关键词过滤
    stop()    -> 停录制 -> 断开 -> 关窗口 -> 停解析，不留孤儿进程

所有函数返回 dict，不抛异常。
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

from airoha_mcp import atk_ui, config, live_log, util, window_guard

LOG_TOOL_TITLE = "Logging Tool"

# 会话状态只保存进程/窗口句柄这类"本次运行内"的东西；不落盘，
# 避免 MCP 重启后拿着过期 pid 去操作别人的进程。
_state: dict = {
    "pid": None,
    "session_dir": None,
    "pcapng": None,
    "port": None,
    "started_at": None,
    "capture": False,
}


def _log_root() -> Path | None:
    atk, err = config.require_dir("atk")
    if err:
        return None
    return atk / "log"


def _sessions() -> list[Path]:
    root = _log_root()
    if root is None or not root.is_dir():
        return []
    return sorted(
        [p for p in root.glob("Logging*") if p.is_dir()],
        key=lambda p: p.stat().st_mtime,
    )


def _latest_pcapng(folder: Path | None = None) -> Path | None:
    candidates: list[Path] = []
    if folder is not None and folder.is_dir():
        candidates = list(folder.glob("*.pcapng"))
    else:
        for sess in _sessions()[-5:]:
            candidates.extend(sess.glob("*.pcapng"))
    if not candidates:
        return None
    return max(candidates, key=lambda p: p.stat().st_mtime)


def _port_from_session(name: str) -> str:
    match = re.search(r"_(COM\d+|Offline_Log)$", name or "", re.IGNORECASE)
    return match.group(1).upper() if match else ""


# ------------------------------------------------------------------ 会话控制


def session_start(
    port: str | None = None,
    *,
    start_capture: bool = True,
    window: str = "minimized",
    timeout: float = 30.0,
) -> dict:
    """一键启动日志会话。

    步骤：启动 ATK Logging Tool -> 选端口 -> Connect -> 点 Wireshark 开录制
    -> 启动旁路解析器。任一步失败就回滚已做的动作并给出原因。

    port        : 串口名（默认取 settings.com.log_mirror，再退到 phys）
    start_capture: 是否顺手开 Wireshark 录制（要抓 pcapng 就必须开）
    window      : 窗口形态 minimized / bottom / normal / hidden，默认 minimized。
                  实测最小化（SW_SHOWMINNOACTIVE）下 UIA 仍可操作所有控件，
                  且前台焦点完全不动；hidden 会让窗口从 UIA 树消失，不要用。
    """
    ready = atk_ui.available()
    if not ready.get("ok"):
        return ready

    atk, err = config.require_dir("atk")
    if err:
        return err

    com = config.get_settings().get("com") or {}
    # 默认用 phys（直连物理口）。log_mirror 是只读镜像口，LOG 工具连它握手会失败。
    target = (port or com.get("phys") or com.get("log_mirror") or "").strip()
    if not target:
        return {"ok": False, "error": "没有指定串口，settings.com 里也没有 log_mirror/phys"}

    # 已有本会话在跑就直接返回状态，避免拉起第二个窗口抢串口。
    if _state.get("pid") and _alive(_state["pid"]):
        return {
            "ok": True,
            "already_running": True,
            "pid": _state["pid"],
            "port": _state.get("port"),
            "session_dir": _state.get("session_dir"),
        }

    steps: list[dict] = []
    guard = atk_ui.foreground_hwnd()  # 记住用户当前在用的窗口，结束时还给他

    # 先挂窗口守卫：Wireshark 主窗一出现就最小化、ATK 弹窗一出现就点掉。
    wg = window_guard.start()
    steps.append({"step": "window_guard", **wg})

    launch = atk_ui.launch_atk("logging_tool")
    if not launch.get("ok"):
        return {"ok": False, "error": "启动 Logging Tool 失败", "steps": steps, "detail": launch}
    pid = launch["pid"]
    steps.append({"step": "launch", "ok": True, "pid": pid})

    win, title = atk_ui.find_window(pid, LOG_TOOL_TITLE, timeout=timeout)
    if win is None:
        atk_ui.close_window(pid)
        return {
            "ok": False,
            "error": f"{timeout}s 内没等到 Logging Tool 窗口",
            "windows": atk_ui.windows_of(pid),
            "steps": steps,
        }
    steps.append({"step": "window", "ok": True, "title": title})

    # 关键：先掐掉"会激活"的属性，后面所有 Invoke 都不会抢用户焦点。
    na = atk_ui.noactivate_all(pid)
    steps.append({"step": "noactivate", **na})

    before = {p.name for p in _sessions()}

    combo = atk_ui.find(win, "ComboBox", "cbPortName")
    sel = atk_ui.select_combo_item(combo, target)
    steps.append({"step": "select_port", **sel})
    if not sel.get("ok"):
        atk_ui.close_window(pid)
        return {"ok": False, "error": f"选不到端口 {target}", "steps": steps}

    connect = atk_ui.invoke(atk_ui.find(win, "Button", "btnConnect"), "btnConnect")
    steps.append({"step": "connect", **connect})
    time.sleep(0.5)
    atk_ui.dismiss_dialogs(pid)
    if not connect.get("ok"):
        atk_ui.close_window(pid)
        return {"ok": False, "error": "点 Connect 失败", "steps": steps}

    # 等新 session 目录出现（COM 口打开成功才会有）
    session_dir = None
    deadline = time.time() + timeout
    while time.time() < deadline:
        new = {p.name for p in _sessions()} - before
        if new:
            session_dir = _log_root() / sorted(new)[-1]
            break
        time.sleep(0.5)

    if session_dir is None:
        steps.append({"step": "session", "ok": False})
        atk_ui.invoke(atk_ui.find(win, "Button", "btnConnect"), "btnConnect")  # 尝试断开
        atk_ui.close_window(pid)
        return {
            "ok": False,
            "error": (
                f"连接 {target} 后 {timeout}s 内没有生成日志会话目录。"
                "常见原因：串口被别的进程占用（先关掉桥/其他工具），或端口选错。"
            ),
            "dialogs": atk_ui.dialogs_of(pid),
            "steps": steps,
        }
    steps.append({"step": "session", "ok": True, "dir": str(session_dir)})

    capture = False
    if start_capture:
        ws = atk_ui.invoke(atk_ui.find(win, "Button", "btnWireshark"), "btnWireshark")
        time.sleep(1.0)
        # msgid bin 与设备版本/时间不一致时 ATK 会弹确认框，点掉才能继续录制。
        dlg = atk_ui.dismiss_dialogs(pid)
        steps.append({"step": "wireshark", **ws, "dialog": dlg})
        capture = bool(ws.get("ok"))
        # 等 pcapng 落地
        deadline = time.time() + timeout
        while time.time() < deadline:
            pc = _latest_pcapng(session_dir)
            if pc is not None and pc.stat().st_size > 0:
                break
            time.sleep(0.5)

    parser = live_log.log_start()
    steps.append({"step": "parser", **{k: parser.get(k) for k in ("ok", "pid", "error")}})

    pcapng = _latest_pcapng(session_dir)
    _state.update(
        {
            "page": None,
            "pid": pid,
            "session_dir": str(session_dir),
            "pcapng": str(pcapng) if pcapng else None,
            "port": target,
            "started_at": time.time(),
            "capture": capture,
        }
    )

    shape = atk_ui.set_window_state(pid, window, LOG_TOOL_TITLE) if window else {"ok": True}
    steps.append({"step": "window_state", **shape})
    # 清掉 Wireshark 捕获窗/Error 对话框，把前台还给用户
    quiet = atk_ui.quiet_step(guard)
    steps.append({"step": "quiet", **quiet})

    return {
        "ok": True,
        "pid": pid,
        "port": target,
        "session_dir": str(session_dir),
        "pcapng": str(pcapng) if pcapng else None,
        "capture": capture,
        "parser_pid": parser.get("pid"),
        "live_log": str(live_log.live_path()),
        "steps": steps,
        "window_state": shape,
    }


def session_status() -> dict:
    """汇总当前日志会话状态（进程 / 录制 / 解析 / 文件增长）。"""
    pid = _state.get("pid")
    alive = _alive(pid) if pid else False
    session_dir = Path(_state["session_dir"]) if _state.get("session_dir") else None
    pcapng = _latest_pcapng(session_dir) if session_dir else None
    log = live_log.live_path()
    log_stat = util.file_stat(log) if log else {}
    status = live_log.log_status()

    return {
        "ok": True,
        "tool_pid": pid,
        "tool_running": alive,
        "other_tool_pids": [p for p in atk_ui.running_atk_pids() if p != pid],
        "port": _state.get("port"),
        "session_dir": str(session_dir) if session_dir else None,
        "pcapng": str(pcapng) if pcapng else None,
        "pcapng_size": pcapng.stat().st_size if pcapng else 0,
        "capture": _state.get("capture", False),
        "parser_running": (status.get("started_by_us") if status.get("ok") else False),
        "live_log": str(log) if log else None,
        "live_log_size": log_stat.get("size"),
        "live_log_mtime": log_stat.get("mtime"),
        "uptime_sec": round(time.time() - _state["started_at"], 1) if _state.get("started_at") else None,
    }


def session_stop(*, close_tool: bool = True, stop_capture: bool = True) -> dict:
    """关日志：停录制 -> 断开 -> 停解析 -> 关窗口。只动本会话拉起的进程。"""
    steps: list[dict] = []
    guard = atk_ui.foreground_hwnd()  # 关窗口会让焦点乱跳，最后要还回去
    pid = _state.get("pid")

    if stop_capture and pid and _alive(pid):
        win, _ = atk_ui.find_window(pid, LOG_TOOL_TITLE, timeout=3)
        if win is not None:
            steps.append({"step": "stop_wireshark",
                          **atk_ui.invoke(atk_ui.find(win, "Button", "btnWireshark"), "btnWireshark")})
            steps.append({"step": "disconnect",
                          **atk_ui.invoke(atk_ui.find(win, "Button", "btnConnect"), "btnConnect")})

    steps.append({"step": "parser", **{k: v for k, v in live_log.log_stop().items() if k in ("ok", "pid", "error")}})

    if close_tool and pid and _alive(pid):
        steps.append({"step": "close_tool", **atk_ui.close_window(pid, LOG_TOOL_TITLE)})

    _state.update({"pid": None, "session_dir": None, "pcapng": None, "capture": False, "started_at": None})
    atk_ui.clear_find_cache()
    wg = window_guard.stop()
    steps.append({"step": "window_guard_stop", **wg})
    quiet = atk_ui.quiet_step(guard)
    steps.append({"step": "quiet", **quiet})
    return {"ok": True, "steps": steps}


def session_recover(port: str | None = None, *, restart_capture: bool = True) -> dict:
    """设备重启/掉线后恢复日志：停录制 -> 断开 -> 重连 -> 重开录制。

    实测发现：设备复位会让 btapi 的 logging callback 失效——GUI 仍显示 connected，
    但 pcapng 再也不增长、live.log 也停了。只有"断开再重连"才能重新注册回调。
    所以抓"重启后开机日志"时，重启动作之后要立刻调一次本函数。
    """
    pid = _state.get("pid")
    if not pid:
        pids = atk_ui.running_atk_pids()
        pid = pids[0] if pids else None
    if not pid or not _alive(pid):
        return {"ok": False, "error": "没有正在运行的 Logging Tool，请用 log_session_start"}

    win, title = atk_ui.find_window(pid, LOG_TOOL_TITLE, timeout=5)
    if win is None:
        return {"ok": False, "error": "找不到 Logging Tool 窗口", "windows": atk_ui.windows_of(pid)}

    steps: list[dict] = []
    guard = atk_ui.foreground_hwnd()
    # 不还原窗口；确保 NOACTIVATE 仍在（重连后窗口可能重建）。
    atk_ui.noactivate_all(pid)
    atk_ui.dismiss_dialogs(pid)

    target = port or _state.get("port") or (config.get_settings().get("com") or {}).get("log_mirror")
    if target:
        steps.append({"step": "select_port", **atk_ui.select_combo_item(
            atk_ui.find(win, "ComboBox", "cbPortName"), target)})

    # 停录制
    steps.append({"step": "capture_off",
                  **atk_ui.invoke(atk_ui.find(win, "Button", "btnWireshark"), "btnWireshark")})
    time.sleep(1.0)
    # 断开
    steps.append({"step": "disconnect",
                  **atk_ui.invoke(atk_ui.find(win, "Button", "btnConnect"), "btnConnect")})
    time.sleep(2.0)
    atk_ui.dismiss_dialogs(pid)
    # 重连
    steps.append({"step": "connect",
                  **atk_ui.invoke(atk_ui.find(win, "Button", "btnConnect"), "btnConnect")})
    time.sleep(2.5)
    dlg = atk_ui.dismiss_dialogs(pid)

    capture = False
    if restart_capture:
        steps.append({"step": "capture_on",
                      **atk_ui.invoke(atk_ui.find(win, "Button", "btnWireshark"), "btnWireshark")})
        time.sleep(1.5)
        atk_ui.dismiss_dialogs(pid)
        capture = True

    if guard and atk_ui.foreground_hwnd() != guard:
        atk_ui.quiet_step(guard)
    _state["capture"] = capture
    if not _state.get("session_dir"):
        sess = _sessions()
        if sess:
            _state["session_dir"] = str(sess[-1])
    return {
        "ok": True,
        "pid": pid,
        "port": target,
        "capture": capture,
        "dialog": dlg,
        "steps": steps,
        "note": "已重新注册 logging callback；接下来就能收到设备重启后的开机日志。",
    }


def _alive(pid) -> bool:
    if not pid:
        return False
    try:
        return util.pid_running(int(pid))
    except Exception:  # noqa: BLE001
        return False


# ------------------------------------------------------------------ 定范围抓取


def mark(label: str = "") -> dict:
    """记录 live.log 当前位置，作为后续 watch/slice 的起点。"""
    log = live_log.live_path()
    if log is None or not log.is_file():
        return {"ok": False, "error": "live.log 还不存在，先 log_session_start 再 mark"}
    stat = log.stat()
    return {
        "ok": True,
        "offset": stat.st_size,
        "mtime": _iso(stat.st_mtime),
        "label": label or None,
    }


def _read_since(log: Path, offset: int, max_bytes: int = 8_000_000) -> str:
    """从 offset 读到文件尾。超大时只取尾部，避免一次读爆内存。"""
    size = log.stat().st_size
    if size <= offset:
        return ""
    start = offset
    if size - offset > max_bytes:
        start = size - max_bytes
    with log.open("rb") as fh:
        fh.seek(start)
        raw = fh.read()
    return raw.decode("utf-8", errors="replace")


def watch(
    keywords: list[str] | str,
    *,
    timeout_sec: float = 60.0,
    since_offset: int | None = None,
    poll: float = 0.5,
    context: int = 3,
    all_keywords: bool = False,
) -> dict:
    """从某个偏移开始轮询 live.log，等关键词出现。

    all_keywords=True 表示所有关键词都要出现才算命中（默认命中任一即可）。
    命中时返回匹配行 + 前后 context 行，以及命中时的文件偏移（可继续往下 watch）。
    """
    words = [keywords] if isinstance(keywords, str) else list(keywords)
    words = [w for w in (words or []) if str(w).strip()]
    if not words:
        return {"ok": False, "error": "keywords 不能为空"}

    log = live_log.live_path()
    if log is None or not log.is_file():
        return {"ok": False, "error": "live.log 还不存在，先 log_session_start"}

    offset = since_offset if since_offset is not None else log.stat().st_size
    deadline = time.time() + max(0.0, float(timeout_sec))
    pattern = re.compile("|".join(re.escape(w) for w in words), re.IGNORECASE)

    while True:
        text = _read_since(log, offset)
        if text:
            lines = text.splitlines()
            hits: list[dict] = []
            matched_words: set[str] = set()
            for idx, line in enumerate(lines):
                found = pattern.search(line)
                if not found:
                    continue
                matched_words.add(found.group(0))
                hits.append(
                    {
                        "line_no": idx + 1,
                        "line": line.strip(),
                        "context_before": [s.strip() for s in lines[max(0, idx - context): idx]],
                        "context_after": [s.strip() for s in lines[idx + 1: idx + 1 + context]],
                    }
                )
            enough = (
                len(matched_words) >= len({w.lower() for w in words})
                if all_keywords
                else bool(hits)
            )
            if enough:
                return {
                    "ok": True,
                    "matched": sorted(matched_words),
                    "hits": hits[:50],
                    "hit_count": len(hits),
                    "offset": log.stat().st_size,
                    "elapsed_sec": round(float(timeout_sec) - max(0.0, deadline - time.time()), 1),
                }
        if time.time() >= deadline:
            return {
                "ok": False,
                "error": f"{timeout_sec}s 内没等到 {words}",
                "matched": [],
                "offset": log.stat().st_size,
                "live_log_size": log.stat().st_size,
                "grew_bytes": log.stat().st_size - offset,
            }
        time.sleep(poll)


def slice_log(
    start_offset: int,
    end_offset: int | None = None,
    *,
    keywords: list[str] | str | None = None,
    max_lines: int = 5000,
    context: int = 0,
) -> dict:
    """截取 [start_offset, end_offset) 之间的日志，可按关键词过滤。

    这就是"定范围抓取"：先 mark() 拿 start_offset，跑完动作再 mark() 拿 end_offset，
    然后把这一段取出来。带关键词时只返回命中行（可带前后各 context 行）。
    """
    log = live_log.live_path()
    if log is None or not log.is_file():
        return {"ok": False, "error": "live.log 还不存在"}
    size = log.stat().st_size
    start = max(0, int(start_offset))
    end = size if end_offset is None else min(size, int(end_offset))
    if end <= start:
        return {"ok": False, "error": f"空范围 start={start} end={end} size={size}"}
    with log.open("rb") as fh:
        fh.seek(start)
        raw = fh.read(end - start)
    text = raw.decode("utf-8", errors="replace")
    lines = text.splitlines()

    if keywords:
        words = [keywords] if isinstance(keywords, str) else list(keywords)
        pattern = re.compile("|".join(re.escape(w) for w in words if str(w).strip()), re.IGNORECASE)
        picked: list[str] = []
        keep: set[int] = set()
        for idx, line in enumerate(lines):
            if pattern.search(line):
                for j in range(max(0, idx - context), min(len(lines), idx + 1 + context)):
                    keep.add(j)
        picked = [lines[i].strip() for i in sorted(keep)]
        out_lines = picked
    else:
        out_lines = [s.strip() for s in lines]

    truncated = len(out_lines) > max_lines
    # 超限时保留**尾部**：调用方通常关心"刚才发生了什么"，
    # 切掉开头比切掉结尾更有用。
    kept = out_lines[-max_lines:] if truncated else out_lines
    return {
        "ok": True,
        "start_offset": start,
        "end_offset": end,
        "bytes": end - start,
        "total_lines": len(lines),
        "returned_lines": len(kept),
        "truncated": truncated,
        "truncated_side": "head" if truncated else None,
        "lines": kept,
    }


def _iso(ts: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(ts))


# ------------------------------------------------------------------ ATK 发指令


def send_via_gui(
    payload: str,
    *,
    page: str = "auto",
    hex_mode: bool = True,
    wait_after: float = 0.5,
) -> dict:
    """通过 Logging Tool 窗口里的输入框给设备发指令。

    LOG 工具独占物理串口时，这是唯一还能下发命令的通道（别的进程打不开同一个口）。
    page 决定先切到哪个页面：
      raw  - 切到 "Raw Command" 页，输入十六进制字节串
      at   - 切到 "AT Command" 页，输入 AT 文本
      auto - 含空格/纯十六进制按 raw，其它按 at
    """
    ready = atk_ui.available()
    if not ready.get("ok"):
        return ready

    pid = _state.get("pid")
    if not pid or not _alive(pid):
        pids = atk_ui.running_atk_pids()
        if not pids:
            return {"ok": False, "error": "没有正在运行的 Logging Tool，先 log_session_start"}
        pid = pids[0]

    win, title = atk_ui.find_window(pid, LOG_TOOL_TITLE, timeout=3)
    if win is None:
        # ConfigTool 等其它 ATK 窗口也是同一套控件（tbxInputCmd / btnSendCmd），
        # 标题不同而已，退回"任意 ATK 窗口"。
        win, title = atk_ui.find_window(pid, "", timeout=3)
    if win is None:
        return {"ok": False, "error": "找不到 ATK 窗口", "windows": atk_ui.windows_of(pid)}

    text = str(payload or "").strip()
    if not text:
        # 参数校验放在最前面：不碰 UI、不改窗口状态，立刻返回。
        return {"ok": False, "error": "payload 为空"}

    # 保持最小化，不要还原到前台；确保窗口带 NOACTIVATE（幂等）。
    guard = atk_ui.foreground_hwnd()
    atk_ui.noactivate_all(pid)
    atk_ui.dismiss_dialogs(pid)
    if page == "auto":
        looks_hex = bool(re.fullmatch(r"[0-9A-Fa-f\s,]+", text))
        page = "raw" if looks_hex else "at"

    want_page = "Raw Command" if page == "raw" else "AT Command"
    if _state.get("page") != want_page:
        atk_ui.select_tree_item(win, want_page)
        _state["page"] = want_page
        time.sleep(0.15)

    # Raw Command 和 AT Command 两页共用同一组控件：
    #   tbxInputCmd（输入框） + btnSendCmd（Send Command） + textboxResponse（响应）
    # 注意别用 Input/Submit —— 那是另一个隐藏面板，rect 恒为 0x0，点了没反应。
    box = atk_ui.find(win, "Edit", "tbxInputCmd")
    if box is None:
        return {"ok": False, "error": "找不到命令输入框 tbxInputCmd", "page": page,
                "dialogs": atk_ui.dialogs_of(pid)}
    # 响应框是只读的，SetValue("") 不生效；改成记住上次长度，只取本轮新增部分。
    resp_box = atk_ui.find(win, "Edit", "textboxResponse")
    resp_before = ""
    if resp_box is not None:
        try:
            resp_before = resp_box.GetValuePattern().Value or ""
        except Exception:  # noqa: BLE001
            resp_before = ""

    set_res = atk_ui.set_text(box, text)
    if not set_res.get("ok"):
        return {"ok": False, "error": "写输入框失败", "detail": set_res, "page": page}

    submit = atk_ui.invoke(atk_ui.find(win, "Button", "btnSendCmd"), "btnSendCmd")
    time.sleep(max(0.0, wait_after))
    dlg = atk_ui.dismiss_dialogs(pid)
    # 只有前台真的被抢了才做收尾（quiet_step 约 1.3s，绝大多数时候用不上）。
    if guard and atk_ui.foreground_hwnd() != guard:
        atk_ui.quiet_step(guard)

    response = ""
    if resp_box is not None:
        try:
            full = resp_box.GetValuePattern().Value or ""
        except Exception:  # noqa: BLE001
            try:
                full = resp_box.GetTextPattern().GetText(4000) or ""
            except Exception:  # noqa: BLE001
                full = ""
        # 只返回本轮新增的部分
        response = full[len(resp_before):] if full.startswith(resp_before) else full

    return {
        "ok": bool(submit.get("ok")),
        "pid": pid,
        "page": page,
        "payload": text,
        "submit": submit,
        "dialog": dlg,
        "response": response[-2000:],
    }


def gui_connect(
    port: str,
    *,
    pid: int | None = None,
    connect: bool = True,
    capture: bool | None = None,
    window: str = "",
) -> dict:
    """在任意 ATK 窗口里连/断串口，可选开关 Wireshark 录制。

    Logging Tool 和 ConfigTool 用的是同一套工具栏控件（cbPortName / btnConnect /
    btnWireshark），所以一个函数就能覆盖两者。ConfigTool 的用法：
    toolkit_launch("config_tool_7x") 之后调 gui_connect("COM10", capture=True)。
    """
    ready = atk_ui.available()
    if not ready.get("ok"):
        return ready

    if pid is None:
        pids = atk_ui.running_atk_pids()
        if not pids:
            return {"ok": False, "error": "没有正在运行的 ATK 窗口"}
        pid = pids[-1]
    win, title = atk_ui.find_window(pid, "", timeout=8)
    if win is None:
        return {"ok": False, "error": "找不到 ATK 窗口", "windows": atk_ui.windows_of(pid)}

    steps: list[dict] = []
    # 保持窗口原状（通常是最小化），避免抢焦点。
    atk_ui.dismiss_dialogs(pid)

    combo = atk_ui.find(win, "ComboBox", "cbPortName")
    if combo is not None:
        steps.append({"step": "select_port", **atk_ui.select_combo_item(combo, port)})
    conn = atk_ui.invoke(atk_ui.find(win, "Button", "btnConnect"), "btnConnect")
    steps.append({"step": "connect" if connect else "disconnect", **conn})
    time.sleep(1.5)
    atk_ui.dismiss_dialogs(pid)

    if capture is not None:
        ws = atk_ui.invoke(atk_ui.find(win, "Button", "btnWireshark"), "btnWireshark")
        time.sleep(1.0)
        atk_ui.dismiss_dialogs(pid)
        steps.append({"step": "capture_on" if capture else "capture_off", **ws})

    if window:
        atk_ui.set_window_state(pid, window, title)
    return {"ok": True, "pid": pid, "title": title, "port": port, "steps": steps}


def read_gui_log(tail_chars: int = 4000) -> dict:
    """读 Logging Tool 消息区的当前文本（DUT1 那个 TextBox）。"""
    pid = _state.get("pid")
    if not pid or not _alive(pid):
        pids = atk_ui.running_atk_pids()
        if not pids:
            return {"ok": False, "error": "没有正在运行的 Logging Tool"}
        pid = pids[0]
    win, _ = atk_ui.find_window(pid, LOG_TOOL_TITLE, timeout=3)
    if win is None:
        win, _ = atk_ui.find_window(pid, "", timeout=3)
    if win is None:
        return {"ok": False, "error": "找不到 ATK 窗口"}
    box = atk_ui.find(win, "Edit", "DUT1")
    if box is None:
        return {"ok": False, "error": "找不到消息区 DUT1"}

    value = ""
    source = ""
    try:
        value = box.GetValuePattern().Value or ""
        source = "ValuePattern"
    except Exception:  # noqa: BLE001
        pass
    if not value:
        try:
            value = box.GetTextPattern().GetText(4000) or ""
            source = "TextPattern"
        except Exception:  # noqa: BLE001
            pass
    if not value:
        # 窗口最小化时 TextBox 的 Value 可能为空，但外层 ScrollViewer 的 Name
        # 就是整段文本（实测有效），退回它。
        try:
            import uiautomation as auto  # noqa: PLC0415

            pane = auto.PaneControl(searchFromControl=win, AutomationId="scrollViewerMain")
            if pane.Exists(1):
                value = pane.Name or ""
                source = "scrollViewerMain.Name"
        except Exception:  # noqa: BLE001
            pass
    if not value:
        return {"ok": False, "error": "消息区读不到内容（窗口可能被隐藏）"}
    return {"ok": True, "tail": value[-tail_chars:], "length": len(value), "source": source}


def gui_state() -> dict:
    """窗口形态与基本可见信息。"""
    pids = atk_ui.running_atk_pids()
    out = []
    for pid in pids:
        win, title = atk_ui.find_window(pid, "", timeout=1)
        rect = None
        if win is not None:
            try:
                r = win.BoundingRectangle
                rect = {"left": r.left, "top": r.top, "right": r.right, "bottom": r.bottom}
            except Exception:  # noqa: BLE001
                pass
        out.append({"pid": pid, "title": title, "rect": rect})
    return {"ok": True, "windows": out, "count": len(out)}
