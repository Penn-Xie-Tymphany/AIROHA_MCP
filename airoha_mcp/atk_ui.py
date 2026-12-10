# -*- coding: utf-8 -*-
"""ATK GUI 的 UIA 自动化底座。

Airoha.Tool.Kit.exe 没有提供"连串口 / 开录制 / 发命令"的命令行开关，
这些能力只存在于 WPF 窗口里，所以用 Windows UI Automation 驱动。

设计约束：
- 只点按钮、只选下拉，不改官方文件、不改注册表。
- 控件优先用 AutomationId 定位（实测这些 id 在 v5.2.0.2 稳定），
  找不到才退回按名称/顺序猜，避免版本升级直接崩。
- 所有 UI 操作都带超时，失败返回结构化错误，不抛异常给 MCP。
"""
from __future__ import annotations

import subprocess
import time
from pathlib import Path

from airoha_mcp import config, util

# uiautomation 首次 import 会初始化 COM，约 1s；延迟加载，避免拖慢不用的工具。
_auto = None


def _uia():
    global _auto
    if _auto is None:
        import uiautomation as auto  # noqa: PLC0415

        auto.SetGlobalSearchTimeout(3)
        _auto = auto
    return _auto


def available() -> dict:
    """UIA 依赖是否就绪。"""
    try:
        _uia()
        return {"ok": True, "backend": "uiautomation"}
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "error": f"{type(exc).__name__}: {exc}",
            "hint": "pip install uiautomation",
        }


# ---------------------------------------------------------------- 进程 / 窗口


SW_SHOWMINNOACTIVE = 7


def _silent_startupinfo():
    """让子进程的窗口一出生就是最小化且不激活。

    实测（ATK v5.2.0.2）：SW_SHOWMINNOACTIVE 下窗口直接最小化，
    前台焦点完全不动；而 UIA 仍能找到并 Invoke 所有控件，录制/连接都正常。
    对比 SW_HIDE：窗口会从 UIA 树里消失，之后既操作不了也恢复不了，不可用。
    """
    try:
        import subprocess as _sp  # noqa: PLC0415

        si = _sp.STARTUPINFO()
        si.dwFlags |= _sp.STARTF_USESHOWWINDOW
        si.wShowWindow = SW_SHOWMINNOACTIVE
        return si
    except Exception:  # noqa: BLE001
        return None


def launch_atk(flag: str, wait: float = 0.0, silent: bool = True) -> dict:
    """启动 Airoha.Tool.Kit.exe 的某个入口。

    工作目录必须是 ATK 根，否则 exe 找不到 entrance_description.xml，
    会弹 "There is no XML file" 对话框而不是目标窗口。

    silent=True（默认）时窗口最小化且不抢焦点，用户无感；UIA 仍可正常操作。
    """
    atk, err = config.require_dir("atk")
    if err:
        return err
    exe = atk / "Airoha.Tool.Kit.exe"
    if not exe.is_file():
        return {"ok": False, "error": f"找不到 {exe}"}
    argv = [str(exe), str(flag)]
    kwargs = {}
    if silent:
        si = _silent_startupinfo()
        if si is not None:
            kwargs["startupinfo"] = si
    try:
        proc = subprocess.Popen(
            argv,
            cwd=str(atk),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            shell=False,
            creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
            **kwargs,
        )
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    if wait:
        time.sleep(wait)
    return {"ok": True, "pid": proc.pid, "argv": argv, "cwd": str(atk), "silent": bool(silent)}


def find_window(pid: int, title_hint: str = "", timeout: float = 20.0):
    """按进程号找顶层窗口。

    标题会随状态变化（未连接是 "Logging Tool-5.2.0.2"，连上后变成
    "Logging Tool-5.2.0.2 - COM10 (3000000/XOnXOff)"），所以按 title_hint 做子串匹配，
    并且要遍历所有顶层窗口——同一进程可能同时有主窗口和一个 #32770 错误对话框，
    只取第一个会拿到对话框。
    """
    auto = _uia()
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            root = auto.GetRootControl()
            fallback = None
            for child in root.GetChildren():
                try:
                    if child.ProcessId != pid:
                        continue
                    name = child.Name or ""
                    cls = child.ClassName or ""
                except Exception:  # noqa: BLE001
                    continue
                if cls == "#32770":  # 对话框，不能当主窗口
                    continue
                if not title_hint or title_hint.lower() in name.lower():
                    return child, name
                if fallback is None:
                    fallback = (child, name)
            if fallback is not None and not title_hint:
                return fallback
        except Exception:  # noqa: BLE001
            pass
        time.sleep(0.5)
    return None, ""


def _has_dialog(pid: int) -> bool:
    """用 Win32 快速判断进程有没有 #32770 对话框。

    UIA 递归遍历整棵窗口树要 4 秒以上；而绝大多数调用时根本没有对话框。
    先用 EnumWindows + GetClassName 做 O(n) 检查，没有就直接返回。
    """
    try:
        import win32gui  # noqa: PLC0415
        import win32process  # noqa: PLC0415
    except Exception:  # noqa: BLE001
        return True  # 拿不到就退回慢路径，保证正确性
    found = [False]

    def cb(hwnd, _):
        try:
            _, wpid = win32process.GetWindowThreadProcessId(hwnd)
            if wpid == pid and (win32gui.GetClassName(hwnd) or "") == "#32770":
                found[0] = True
                return False
        except Exception:  # noqa: BLE001
            pass
        return True

    try:
        win32gui.EnumWindows(cb, None)
    except Exception:  # noqa: BLE001
        return True
    return found[0]


def _find_dialog_buttons(pid: int) -> list:
    """递归找出进程下所有 #32770 对话框里的按钮。

    对话框不一定挂在 RootElement 的直接子级（ATK 的确认框就是嵌在窗口树里的），
    所以按 pid 从 root 逐层向下找，命中 #32770 就收下它的按钮。
    """
    auto = _uia()
    found: list = []

    def walk(el, depth: int) -> None:
        if depth > 4:
            return
        try:
            children = el.GetChildren()
        except Exception:  # noqa: BLE001
            return
        for child in children:
            try:
                if (child.ClassName or "") == "#32770":
                    for sub in child.GetChildren():
                        try:
                            if sub.ControlTypeName == "ButtonControl":
                                found.append(sub)
                        except Exception:  # noqa: BLE001
                            continue
                    continue
                if child.ProcessId == pid or depth < 2:
                    walk(child, depth + 1)
            except Exception:  # noqa: BLE001
                continue

    try:
        walk(auto.GetRootControl(), 0)
    except Exception:  # noqa: BLE001
        pass
    return found


def dialogs_of(pid: int) -> list[str]:
    """列出进程当前弹出的对话框文本（含嵌套的确认框）。"""
    auto = _uia()
    out: list[str] = []

    def walk(el, depth: int) -> None:
        if depth > 4:
            return
        try:
            children = el.GetChildren()
        except Exception:  # noqa: BLE001
            return
        for child in children:
            try:
                cls = child.ClassName or ""
                if cls == "#32770":
                    texts = []
                    for sub in child.GetChildren():
                        try:
                            if sub.Name:
                                texts.append(sub.Name)
                        except Exception:  # noqa: BLE001
                            continue
                    out.append(" | ".join(texts) or "(空对话框)")
                    continue
                if child.ProcessId == pid or depth < 2:
                    walk(child, depth + 1)
            except Exception:  # noqa: BLE001
                continue

    try:
        walk(auto.GetRootControl(), 0)
    except Exception:  # noqa: BLE001
        pass
    return out


def dismiss_dialogs(pid: int, prefer: tuple[str, ...] = ("是", "Yes", "OK", "确定")) -> dict:
    """点掉进程弹出的对话框，让流程继续。

    ATK 在 msgid bin 与设备版本/时间不一致时会弹 "MSGID logbin[0] is not matched
    with device." 的是/否确认框，不点掉后面所有 UIA 操作都会被它挡住。
    优先点"是/Yes/OK"，找不到就点第一个按钮。
    """
    closed: list[str] = []
    if not _has_dialog(pid):
        return {"ok": True, "dismissed": 0, "buttons": [], "fast_path": True}

    # 先用 Win32 直接给按钮发 BM_CLICK，比 UIA 递归查找快得多（4.4s -> 几十 ms）。
    try:
        import win32con  # noqa: PLC0415
        import win32gui  # noqa: PLC0415
        import win32process  # noqa: PLC0415

        targets: list[int] = []

        def find_buttons(hwnd, _):
            try:
                _, wpid = win32process.GetWindowThreadProcessId(hwnd)
                if wpid != pid or (win32gui.GetClassName(hwnd) or "") != "#32770":
                    return True
                kids: list[int] = []

                def child_cb(ch, _2):
                    try:
                        if (win32gui.GetClassName(ch) or "").lower() == "button":
                            kids.append(ch)
                    except Exception:  # noqa: BLE001
                        pass
                    return True

                win32gui.EnumChildWindows(hwnd, child_cb, None)
                if kids:
                    # 优先点"是/Yes/OK"，否则点第一个
                    pick = kids[0]
                    for ch in kids:
                        try:
                            text = (win32gui.GetWindowText(ch) or "").lower()
                        except Exception:  # noqa: BLE001
                            continue
                        if any(w in text for w in ("是", "yes", "ok", "确定")):
                            pick = ch
                            break
                    targets.append(pick)
            except Exception:  # noqa: BLE001
                pass
            return True

        win32gui.EnumWindows(find_buttons, None)
        for hbtn in targets[:4]:
            try:
                win32gui.SendMessage(hbtn, win32con.BM_CLICK, 0, 0)
                closed.append(win32gui.GetWindowText(hbtn) or "?")
                time.sleep(0.15)
            except Exception:  # noqa: BLE001
                pass
        if closed:
            return {"ok": True, "dismissed": len(closed), "buttons": closed, "how": "win32"}
    except Exception:  # noqa: BLE001
        pass

    for _ in range(4):  # UIA 兜底
        buttons = _find_dialog_buttons(pid)
        if not buttons:
            break
        target = None
        for want in prefer:
            for btn in buttons:
                try:
                    if want.lower() in (btn.Name or "").lower():
                        target = btn
                        break
                except Exception:  # noqa: BLE001
                    continue
            if target is not None:
                break
        if target is None:
            target = buttons[0]
        try:
            label = target.Name or ""
            target.GetInvokePattern().Invoke()
            closed.append(label)
            time.sleep(0.6)
        except Exception:  # noqa: BLE001
            break
    return {"ok": True, "dismissed": len(closed), "buttons": closed}


def windows_of(pid: int) -> list[str]:
    """列出进程的所有顶层窗口标题（排查弹窗用）。"""
    auto = _uia()
    out: list[str] = []
    try:
        root = auto.GetRootControl()
        for child in root.GetChildren():
            try:
                if child.ProcessId == pid:
                    out.append(f"{child.Name!r} ({child.ClassName})")
            except Exception:  # noqa: BLE001
                continue
    except Exception:  # noqa: BLE001
        pass
    return out


# ---------------------------------------------------------------- 控件操作


_FIND_CACHE: dict = {}


def find(win, control_type: str, automation_id: str, timeout: float = 5.0):
    """按 AutomationId 找控件；control_type 传 'Button'/'ComboBox'/'Edit' 等。

    UIA 每次搜索都要遍历整棵控件树（实测 0.6~1.5s），而同一个会话里控件是稳定的。
    这里按 (窗口句柄, 类型, id) 缓存，命中就直接返回；控件失效时自动重建。
    """
    auto = _uia()
    try:
        cls = getattr(auto, f"{control_type}Control")
    except AttributeError:
        return None
    try:
        key = (int(win.NativeWindowHandle), control_type, automation_id)
    except Exception:  # noqa: BLE001
        key = None
    if key is not None:
        cached = _FIND_CACHE.get(key)
        if cached is not None:
            # 不要用 Exists(0)：超时为 0 时几乎总是 False，会让缓存永远失效。
            # 直接摸一个属性来探活，失效时会抛异常。
            try:
                _ = cached.IsEnabled
                return cached
            except Exception:  # noqa: BLE001
                _FIND_CACHE.pop(key, None)
    control = cls(searchFromControl=win, AutomationId=automation_id)
    try:
        if control.Exists(timeout):
            if key is not None:
                _FIND_CACHE[key] = control
            return control
    except Exception:  # noqa: BLE001
        pass
    return None


def clear_find_cache() -> None:
    """会话结束时清掉控件缓存，避免拿到已销毁窗口的旧引用。"""
    _FIND_CACHE.clear()


def invoke(control, label: str = "") -> dict:
    """点按钮。优先 InvokePattern（不动鼠标、不抢焦点），退化为 Click。"""
    if control is None:
        return {"ok": False, "error": f"找不到控件 {label}"}
    try:
        pattern = control.GetInvokePattern()
        if pattern is not None:
            pattern.Invoke()
            return {"ok": True, "how": "invoke", "label": label}
    except Exception:  # noqa: BLE001
        pass
    try:
        control.Click(simulateMove=False)
        return {"ok": True, "how": "click", "label": label}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"{label}: {type(exc).__name__}: {exc}"}


def selected_item(combo) -> str:
    try:
        sel = combo.GetSelectionPattern().GetSelection()
        return sel[0].Name if sel else ""
    except Exception:  # noqa: BLE001
        return ""


def combo_items(combo) -> list[str]:
    """展开下拉读出所有选项名，然后收起。"""
    try:
        combo.GetExpandCollapsePattern().Expand()
        time.sleep(0.4)
        try:
            names = [child.Name for child in combo.GetChildren()]
        finally:
            combo.GetExpandCollapsePattern().Collapse()
        return [n for n in names if n]
    except Exception:  # noqa: BLE001
        return []


def select_combo_item(combo, name: str) -> dict:
    """把下拉框选到指定项。先看当前值，避免无谓点击。"""
    if combo is None:
        return {"ok": False, "error": "找不到下拉框"}
    current = selected_item(combo)
    if current and current.upper() == str(name).upper():
        return {"ok": True, "unchanged": True, "selected": current}
    try:
        combo.GetExpandCollapsePattern().Expand()
        time.sleep(0.4)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"展开下拉失败: {exc}"}
    try:
        target = None
        for child in combo.GetChildren():
            try:
                if (child.Name or "").upper() == str(name).upper():
                    target = child
                    break
            except Exception:  # noqa: BLE001
                continue
        if target is None:
            names = []
            for child in combo.GetChildren():
                try:
                    names.append(child.Name)
                except Exception:  # noqa: BLE001
                    continue
            return {"ok": False, "error": f"下拉里没有 {name}", "items": names}
        target.GetSelectionItemPattern().Select()
        time.sleep(0.3)
    finally:
        try:
            combo.GetExpandCollapsePattern().Collapse()
        except Exception:  # noqa: BLE001
            pass
    return {"ok": True, "selected": selected_item(combo) or str(name)}


def tree_item(win, name: str, timeout: float = 3.0):
    """按名字找左侧页面树的节点（Logging Setting / Raw Command / AT Command）。"""
    auto = _uia()
    control = auto.TreeItemControl(searchFromControl=win, Name=name)
    try:
        if control.Exists(timeout):
            return control
    except Exception:  # noqa: BLE001
        pass
    return None


def select_tree_item(win, name: str) -> dict:
    item = tree_item(win, name)
    if item is None:
        return {"ok": False, "error": f"找不到树节点 {name}"}
    try:
        item.GetSelectionItemPattern().Select()
        return {"ok": True, "selected": name}
    except Exception:  # noqa: BLE001
        pass
    try:
        item.Click(simulateMove=False)
        return {"ok": True, "selected": name, "how": "click"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


def set_text(control, text: str) -> dict:
    if control is None:
        return {"ok": False, "error": "找不到输入框"}
    try:
        control.GetValuePattern().SetValue(str(text))
        return {"ok": True, "value": str(text)}
    except Exception:  # noqa: BLE001
        pass
    try:
        control.SetFocus()
        control.SendKeys("{CTRL}a{DEL}" + str(text), waitTime=0.02)
        return {"ok": True, "value": str(text), "how": "keys"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


# ---------------------------------------------------------------- 窗口形态


def set_window_state(pid: int, state: str, title_hint: str = "") -> dict:
    """调整窗口形态，让 GUI 不打扰用户。

    state:
      hidden    - SW_HIDE。实测会让窗口从 UIA 树里消失，之后既不能操作也不能恢复，
                  不建议用；要"看不见"请用 minimized。
      minimized - SW_SHOWMINNOACTIVE：最小化且不抢焦点，UIA 仍可正常操作（推荐）
      bottom    - 不激活、置底（HWND_BOTTOM），保留可见
      normal    - 还原
    """
    win, name = find_window(pid, title_hint, timeout=3)
    if win is None:
        return {"ok": False, "error": "找不到窗口"}
    try:
        hwnd = win.NativeWindowHandle
    except Exception:  # noqa: BLE001
        return {"ok": False, "error": "拿不到 HWND"}
    if not hwnd:
        return {"ok": False, "error": "HWND 为空"}
    try:
        import win32con  # noqa: PLC0415
        import win32gui  # noqa: PLC0415
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"pywin32 不可用: {exc}"}
    state = (state or "").lower()
    try:
        if state == "hidden":
            win32gui.ShowWindow(hwnd, win32con.SW_HIDE)
        elif state in ("minimized", "minimized_noactivate"):
            # SW_SHOWMINNOACTIVE 不会把焦点抢走；SW_MINIMIZE 有时会激活一下。
            win32gui.ShowWindow(hwnd, win32con.SW_SHOWMINNOACTIVE)
        elif state == "normal":
            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
        elif state == "bottom":
            win32gui.ShowWindow(hwnd, win32con.SW_SHOWNOACTIVATE)
            win32gui.SetWindowPos(
                hwnd, win32con.HWND_BOTTOM, 0, 0, 0, 0,
                win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_NOACTIVATE,
            )
        else:
            return {"ok": False, "error": f"未知状态 {state}"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    return {"ok": True, "state": state, "hwnd": int(hwnd), "title": name}


def close_window(pid: int, title_hint: str = "") -> dict:
    """关窗口（等同点 X），进程没跟着退出就按进程树收掉。"""
    win, name = find_window(pid, title_hint, timeout=3)
    closed = False
    if win is not None:
        try:
            win.GetWindowPattern().Close()
            closed = True
        except Exception:  # noqa: BLE001
            closed = False
    # WPF 关掉主窗口后进程常常还挂着（后台线程 / 其它窗口），
    # 只报 closed=True 会造成"看起来关了其实还在占串口"。
    for _ in range(6):
        if not util.pid_running(pid):
            return {"ok": True, "closed": closed, "exited": True, "title": name}
        time.sleep(0.5)
    util.kill_tree(pid)
    time.sleep(0.5)
    return {
        "ok": True,
        "closed": closed,
        "exited": not util.pid_running(pid),
        "killed": True,
        "title": name,
    }


# ---------------------------------------------------------------- 永不激活

GWL_EXSTYLE = -20
WS_EX_NOACTIVATE = 0x08000000


def set_noactivate(hwnd: int) -> bool:
    """给窗口加 WS_EX_NOACTIVATE：它再也不会因为点击/程序调用而抢前台焦点。

    实测这是解决"用户在打字、AI 一操作输入就丢了"的关键手段：
    - InvokePattern.Invoke() 在 WPF 上会让窗口 Activate()，前台被抢；
    - 事后 SetForegroundWindow 抢回来会被前台锁拒绝（除非 AttachThreadInput 绕）；
    - 而加上 NOACTIVATE 后窗口根本不会激活，从源头消除问题。
    UIA 操作完全不受影响（选口/连接/录制/发命令全部实测通过）。
    """
    try:
        import win32con  # noqa: PLC0415
        import win32gui  # noqa: PLC0415
    except Exception:  # noqa: BLE001
        return False
    try:
        if not win32gui.IsWindow(hwnd):
            return False
        ex = win32gui.GetWindowLong(hwnd, GWL_EXSTYLE)
        if ex & WS_EX_NOACTIVATE:
            return True
        win32gui.SetWindowLong(hwnd, GWL_EXSTYLE, ex | WS_EX_NOACTIVATE)
        win32gui.SetWindowPos(
            hwnd, 0, 0, 0, 0, 0,
            win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_NOZORDER
            | win32con.SWP_NOACTIVATE | win32con.SWP_FRAMECHANGED,
        )
        return True
    except Exception:  # noqa: BLE001
        return False


def noactivate_all(pid: int | None = None, extra_process_names: tuple[str, ...] = ()) -> dict:
    """把某个进程（默认所有 ATK 进程）和额外进程的所有可见顶层窗口设为不激活。

    ATK 点录制会拉起 Wireshark 捕获窗，那个窗口也会抢焦点，所以一并处理。
    """
    try:
        import win32gui  # noqa: PLC0415
        import win32process  # noqa: PLC0415
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"pywin32 不可用: {exc}"}

    pids: set[int] = set()
    if pid:
        pids.add(int(pid))
    else:
        pids.update(running_atk_pids())
    if extra_process_names:
        pids.update(_pids_of_images(extra_process_names))

    done: list[str] = []

    def cb(hwnd, _):
        try:
            _, wpid = win32process.GetWindowThreadProcessId(hwnd)
            if wpid not in pids:
                return
            if not win32gui.IsWindowVisible(hwnd):
                return
            title = win32gui.GetWindowText(hwnd)
            if not title:
                return
            if set_noactivate(hwnd):
                done.append(title[:50])
        except Exception:  # noqa: BLE001
            pass

    try:
        win32gui.EnumWindows(cb, None)
    except Exception:  # noqa: BLE001
        pass
    return {"ok": True, "pids": sorted(pids), "noactivate": done}


_TASKLIST_CACHE = {"text": "", "ts": 0.0}


def _tasklist_cached(ttl: float = 5.0) -> str:
    """tasklist 一次约 1s，5 秒内复用同一份结果。"""
    now = time.time()
    if _TASKLIST_CACHE["text"] and now - _TASKLIST_CACHE["ts"] < ttl:
        return _TASKLIST_CACHE["text"]
    try:
        import subprocess as _sp  # noqa: PLC0415

        out = _sp.run([util.win_bin("tasklist"), "/FO", "CSV", "/NH"], capture_output=True, timeout=15)
        text = out.stdout.decode("gbk", errors="replace")
    except Exception:  # noqa: BLE001
        return _TASKLIST_CACHE["text"]
    _TASKLIST_CACHE.update({"text": text, "ts": now})
    return text


def _pids_of_images(names: tuple[str, ...]) -> list[int]:
    """按镜像名批量取 pid（一次 tasklist，别在窗口回调里反复调）。"""
    text = _tasklist_cached()
    wanted = {n.lower() for n in names}
    out: list[int] = []
    for line in text.splitlines():
        parts = [x.strip('"') for x in line.split('","')]
        if len(parts) >= 2 and parts[0].lower() in wanted:
            try:
                out.append(int(parts[1]))
            except ValueError:
                continue
    return out


# ---------------------------------------------------------------- 前台守卫


def foreground_hwnd() -> int:
    """当前前台窗口句柄。拿不到返回 0。"""
    try:
        import win32gui  # noqa: PLC0415

        return int(win32gui.GetForegroundWindow() or 0)
    except Exception:  # noqa: BLE001
        return 0


def foreground_title() -> str:
    try:
        import win32gui  # noqa: PLC0415

        return win32gui.GetWindowText(foreground_hwnd()) or ""
    except Exception:  # noqa: BLE001
        return ""


def restore_foreground(hwnd: int) -> dict:
    """把前台还给指定窗口。

    SetForegroundWindow 受"前台锁"限制：只有当前前台进程才能直接设前台。
    这里用 AttachThreadInput 把自己的输入队列挂到当前前台线程上绕过限制，
    是这类工具的标准做法。
    """
    if not hwnd:
        return {"ok": False, "error": "hwnd 为空"}
    try:
        import win32api  # noqa: PLC0415
        import win32gui  # noqa: PLC0415
        import win32process  # noqa: PLC0415
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"pywin32 不可用: {exc}"}
    if not win32gui.IsWindow(hwnd):
        return {"ok": False, "error": "目标窗口已不存在"}
    cur = win32gui.GetForegroundWindow()
    if cur == hwnd:
        return {"ok": True, "unchanged": True}
    try:
        cur_tid = win32process.GetWindowThreadProcessId(cur)[0]
        my_tid = win32api.GetCurrentThreadId()
        attached = False
        if cur_tid and cur_tid != my_tid:
            win32process.AttachThreadInput(my_tid, cur_tid, True)
            attached = True
        try:
            win32gui.SetForegroundWindow(hwnd)
        finally:
            if attached:
                win32process.AttachThreadInput(my_tid, cur_tid, False)
        return {"ok": win32gui.GetForegroundWindow() == hwnd}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


def minimize_windows_of(process_names: list[str]) -> dict:
    """把指定进程名的所有可见窗口最小化（不激活）。

    实测：ATK 点 Wireshark 会拉起 Wireshark 的捕获窗口并抢前台，
    这个窗口不归我们控制启动参数，只能事后最小化。
    """
    try:
        import win32con  # noqa: PLC0415
        import win32gui  # noqa: PLC0415
        import win32process  # noqa: PLC0415
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"pywin32 不可用: {exc}"}
    text = _tasklist_cached()
    wanted = {n.lower() for n in process_names}
    pids = set()
    for line in text.splitlines():
        parts = [x.strip('"') for x in line.split('","')]
        if len(parts) >= 2 and parts[0].lower() in wanted:
            try:
                pids.add(int(parts[1]))
            except ValueError:
                continue
    minimized: list[str] = []
    if not pids:
        return {"ok": True, "minimized": [], "pids": []}

    def cb(hwnd, _):
        try:
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            if pid in pids and win32gui.IsWindowVisible(hwnd):
                title = win32gui.GetWindowText(hwnd)
                if title:
                    win32gui.ShowWindow(hwnd, win32con.SW_SHOWMINNOACTIVE)
                    minimized.append(title[:60])
        except Exception:  # noqa: BLE001
            pass

    try:
        win32gui.EnumWindows(cb, None)
    except Exception:  # noqa: BLE001
        pass
    return {"ok": True, "minimized": minimized, "pids": sorted(pids)}


def quiet_step(guard_hwnd: int = 0) -> dict:
    """一步静默收尾：先掐掉会抢焦点的窗口，再把前台还给用户。

    顺序很重要——先 NOACTIVATE（防未来），再最小化 Wireshark（收现状），
    最后才 restore（兜底）。
    """
    na = noactivate_all(extra_process_names=("wireshark.exe", "tshark.exe"))
    m = minimize_windows_of(["wireshark.exe", "tshark.exe"])
    r = restore_foreground(guard_hwnd) if guard_hwnd else {"ok": False, "error": "无 guard"}
    return {"noactivate": na, "minimized": m, "foreground": r}


def running_atk_pids() -> list[int]:
    """当前所有 Airoha.Tool.Kit.exe 的 pid。"""
    out = util.run_cmd(
        [util.win_bin("tasklist"), "/FI", "IMAGENAME eq Airoha.Tool.Kit.exe", "/FO", "CSV", "/NH"],
        timeout=15,
    )
    pids: list[int] = []
    for line in (out.get("stdout") or "").splitlines():
        parts = [p.strip('"') for p in line.split('","')]
        if len(parts) >= 2 and parts[0].lower().startswith("airoha.tool.kit"):
            try:
                pids.append(int(parts[1]))
            except ValueError:
                continue
    return pids
