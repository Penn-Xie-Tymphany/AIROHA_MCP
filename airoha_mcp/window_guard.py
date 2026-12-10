# -*- coding: utf-8 -*-
"""窗口守卫：后台监听 ATK / Wireshark 的窗口事件，即时压掉弹窗、最小化新窗口。

解决两个实际痛点（用户反馈）：
1. 点录制时 Wireshark 主窗会全屏弹出来闪一下 —— 现在一出现就最小化 + 加 NOACTIVATE，
   用户最多在任务栏看到一下。
2. ATK 的 msgid bin 不匹配确认框会跳到顶层 —— 现在检测到 #32770 立刻 BM_CLICK 点掉，
   基本上看不到。

实现用 SetWinEventHook(EVENT_OBJECT_SHOW, WINEVENT_OUTOFCONTEXT) + 消息泵，
在独立线程里跑，不影响主流程。
"""
from __future__ import annotations

import threading
import time

from airoha_mcp import util

GWL_EXSTYLE = -20
WS_EX_NOACTIVATE = 0x08000000


class WindowGuard(threading.Thread):
    """后台线程：盯住指定进程的窗口，出现即处理。"""

    def __init__(self, images: tuple[str, ...] = ("airoha.tool.kit.exe", "wireshark.exe", "tshark.exe"),
                 interval: float = 1.0):
        super().__init__(daemon=True, name="atk-window-guard")
        self._images = tuple(x.lower() for x in images)
        self._stop = threading.Event()
        self._interval = interval
        self._pids: set[int] = set()
        self._pids_ts = 0.0
        self.stats = {"dismissed": 0, "minimized": 0, "events": 0, "errors": 0}
        self._seen: set[int] = set()

    # ---------------------------------------------------------------- 生命周期

    def stop(self) -> None:
        self._stop.set()

    def _refresh_pids(self) -> None:
        now = time.time()
        if now - self._pids_ts < self._interval and self._pids:
            return
        text = _tasklist_text()
        pids: set[int] = set()
        for line in text.splitlines():
            parts = [x.strip('"') for x in line.split('","')]
            if len(parts) >= 2 and parts[0].lower() in self._images:
                try:
                    pids.add(int(parts[1]))
                except ValueError:
                    continue
        self._pids = pids
        self._pids_ts = now

    # ---------------------------------------------------------------- 事件处理

    def _handle(self, hwnd: int) -> None:
        try:
            import win32con  # noqa: PLC0415
            import win32gui  # noqa: PLC0415
            import win32process  # noqa: PLC0415

            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            if pid not in self._pids:
                return
            if not win32gui.IsWindowVisible(hwnd):
                return
            cls = (win32gui.GetClassName(hwnd) or "").lower()
            title = win32gui.GetWindowText(hwnd) or ""

            if cls == "#32770":
                # 弹窗：立刻点掉（优先"是/Yes/OK"），并加 NOACTIVATE 防止它抢焦点
                _add_noactivate(hwnd)
                kids: list[int] = []

                def child_cb(ch, _):
                    try:
                        if (win32gui.GetClassName(ch) or "").lower() == "button":
                            kids.append(ch)
                    except Exception:  # noqa: BLE001
                        pass
                    return True

                win32gui.EnumChildWindows(hwnd, child_cb, None)
                if kids:
                    pick = kids[0]
                    for ch in kids:
                        try:
                            text = (win32gui.GetWindowText(ch) or "").lower()
                        except Exception:  # noqa: BLE001
                            continue
                        if any(w in text for w in ("是", "yes", "ok", "确定")):
                            pick = ch
                            break
                    win32gui.SendMessage(pick, win32con.BM_CLICK, 0, 0)
                    self.stats["dismissed"] += 1
                return

            if not title:
                return
            # 普通窗口（Wireshark 主窗等）：最小化 + 不激活
            if pid != _own_pid():
                win32gui.ShowWindow(hwnd, win32con.SW_SHOWMINNOACTIVE)
                _add_noactivate(hwnd)
                self.stats["minimized"] += 1
        except Exception:  # noqa: BLE001
            self.stats["errors"] += 1

    def _scan_once(self) -> None:
        """扫一遍所有顶层窗口，处理目标进程的弹窗与新建窗口。

        用轮询而不是 SetWinEventHook：hook 要求线程有消息队列，在 daemon 线程里
        实测收不到事件（events=0）。50ms 轮询对"弹窗秒点"已经足够。
        """
        try:
            import win32gui  # noqa: PLC0415
            import win32process  # noqa: PLC0415
        except Exception:  # noqa: BLE001
            return
        self._refresh_pids()
        if not self._pids:
            return

        def cb(hwnd, _):
            try:
                _, pid = win32process.GetWindowThreadProcessId(hwnd)
                if pid not in self._pids:
                    return True
                if not win32gui.IsWindowVisible(hwnd):
                    return True
                key = int(hwnd)
                if key in self._seen:
                    return True
                cls = (win32gui.GetClassName(hwnd) or "").lower()
                title = win32gui.GetWindowText(hwnd) or ""
                # 弹窗优先：立刻点掉
                if cls == "#32770":
                    self._seen.add(key)
                    self._handle(hwnd)
                    return True
                # 普通窗口：等它有标题再处理（避免处理半成品窗口）
                if not title:
                    return True
                self._seen.add(key)
                self._handle(hwnd)
            except Exception:  # noqa: BLE001
                self.stats["errors"] += 1
            return True

        try:
            win32gui.EnumWindows(cb, None)
        except Exception:  # noqa: BLE001
            self.stats["errors"] += 1

    # ---------------------------------------------------------------- 主循环

    def run(self) -> None:
        # _seen 记录已处理过的 hwnd，避免重复最小化/重复点按钮
        self._seen: set[int] = set()
        while not self._stop.is_set():
            try:
                self._scan_once()
            except Exception:  # noqa: BLE001
                self.stats["errors"] += 1
            time.sleep(0.05)


# ---------------------------------------------------------------- 辅助


def _own_pid() -> int:
    import os  # noqa: PLC0415

    return os.getpid()


def _add_noactivate(hwnd: int) -> None:
    try:
        import win32con  # noqa: PLC0415
        import win32gui  # noqa: PLC0415

        ex = win32gui.GetWindowLong(hwnd, GWL_EXSTYLE)
        if not (ex & WS_EX_NOACTIVATE):
            win32gui.SetWindowLong(hwnd, GWL_EXSTYLE, ex | WS_EX_NOACTIVATE)
            win32gui.SetWindowPos(
                hwnd, 0, 0, 0, 0, 0,
                win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_NOZORDER
                | win32con.SWP_NOACTIVATE | win32con.SWP_FRAMECHANGED,
            )
    except Exception:  # noqa: BLE001
        pass


_TASKLIST = {"text": "", "ts": 0.0}


def _tasklist_text(ttl: float = 2.0) -> str:
    now = time.time()
    if _TASKLIST["text"] and now - _TASKLIST["ts"] < ttl:
        return _TASKLIST["text"]
    result = util.run_cmd([util.win_bin("tasklist"), "/FO", "CSV", "/NH"], timeout=15)
    text = result.get("stdout") or ""
    _TASKLIST.update({"text": text, "ts": now})
    return text


# ---------------------------------------------------------------- 全局守卫

_guard: WindowGuard | None = None


def start() -> dict:
    """启动全局窗口守卫（幂等）。"""
    global _guard
    if _guard is not None and _guard.is_alive():
        return {"ok": True, "already_running": True, "stats": dict(_guard.stats)}
    _guard = WindowGuard()
    _guard.start()
    time.sleep(0.3)  # 等 hook 装好
    return {"ok": True, "started": True}


def stop() -> dict:
    global _guard
    if _guard is None:
        return {"ok": True, "stopped": False, "reason": "未运行"}
    stats = dict(_guard.stats)
    _guard.stop()
    try:
        _guard.join(timeout=2)
    except Exception:  # noqa: BLE001
        pass
    _guard = None
    return {"ok": True, "stopped": True, "stats": stats}


def status() -> dict:
    if _guard is None or not _guard.is_alive():
        return {"ok": True, "running": False}
    return {"ok": True, "running": True, "stats": dict(_guard.stats)}
