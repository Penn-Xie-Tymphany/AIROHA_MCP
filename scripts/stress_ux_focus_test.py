# -*- coding: utf-8 -*-
"""压力 + 前台焦点干扰实测（COM10）。

安全红线：只发 AT+EBTAT=dut / 握手帧 05 5A 02 00 15 0F 00；
不 flash / 不 serialbridge / 不杀 AIROHA_Flash_Tool / 12 分钟硬上限。
"""
from __future__ import annotations

import json
import sys
import threading
import time
import traceback
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from airoha_mcp import atk_direct, atk_ui, live_log, log_session, race  # noqa: E402
from airoha_mcp import util  # noqa: E402

PORT = "COM10"
SAFE_AT = "AT+EBTAT=dut"
SAFE_RAW = "05 5A 02 00 15 0F 00"
DEADLINE = time.time() + 12 * 60
WHOLE_FILE_CAP = 60.0
FLASH_PID_KEEP = 15068
OUT = ROOT / ".runtime" / "stress_ux_focus_report.json"

holder: dict = {}
focus_log: list[dict] = []
api_rows: list[dict] = []
channel_rows: list[dict] = []
issues: list[dict] = []
error_rows: list[dict] = []
phase_notes: list[str] = []


def _now() -> str:
    return datetime.now().strftime("%H:%M:%S")


def _left() -> float:
    return DEADLINE - time.time()


def _snap(label: str = "") -> dict:
    hwnd = atk_ui.foreground_hwnd()
    title = atk_ui.foreground_title()
    atk_pids = atk_ui.running_atk_pids()
    return {
        "t": _now(),
        "label": label,
        "hwnd": hwnd,
        "title": title or "",
        "atk_pids": list(atk_pids),
        "fg_is_atk": False,  # filled after comparing to ATK/Wireshark
    }


def _is_tool_title(title: str) -> bool:
    t = (title or "").lower()
    keys = ("logging tool", "airoha", "wireshark", "tshark", "正在捕获", "capturing")
    return any(k in t for k in keys)


def _probe_wireshark() -> list[str]:
    names = []
    for img in ("Wireshark.exe", "tshark.exe", "dumpcap.exe"):
        r = util.process_running(img)
        if r.get("running"):
            names.append(img)
    return names


def _refocus_user():
    """把 USER_WORK_WINDOW 拉回前台，保证每次操作从同一基线测干扰。"""
    hwnd = holder.get("hwnd")
    entry = holder.get("entry")
    if not hwnd:
        return
    try:
        import win32gui

        win32gui.SetForegroundWindow(int(hwnd))
    except Exception:  # noqa: BLE001
        try:
            # AttachThreadInput 绕过前台锁
            atk_ui.restore_foreground(int(hwnd))
        except Exception:  # noqa: BLE001
            pass
    try:
        if entry is not None:
            entry.focus_force()
    except Exception:  # noqa: BLE001
        pass
    time.sleep(0.25)


def run_op(name: str, fn, *, sample_after: float = 0.6, record_api: bool = True):
    """执行一次操作，前后紧跟采样前台。失败不中断。"""
    if _left() < 5:
        phase_notes.append(f"SKIP {name}: deadline near ({_left():.0f}s left)")
        return {"ok": False, "error": "deadline", "skipped": True}

    _refocus_user()
    before = _snap("before:" + name)
    t0 = time.perf_counter()
    exc = None
    result = None
    try:
        result = fn()
    except Exception as e:  # noqa: BLE001
        exc = f"{type(e).__name__}: {e}"
        result = {"ok": False, "error": exc, "traceback": traceback.format_exc()[-800:]}
    elapsed = round(time.perf_counter() - t0, 3)
    time.sleep(max(0.0, sample_after))
    after = _snap("after:" + name)

    stolen = before["hwnd"] != after["hwnd"]
    severe = _is_tool_title(after["title"]) or (
        after["hwnd"] != before["hwnd"] and bool(after["atk_pids"])
        and _is_tool_title(after["title"])
    )
    # also flag if foreground belongs to ATK pid via title heuristics
    if stolen and _is_tool_title(after["title"]):
        severe = True

    row = {
        "t": before["t"],
        "op": name,
        "before_title": before["title"],
        "before_hwnd": before["hwnd"],
        "after_title": after["title"],
        "after_hwnd": after["hwnd"],
        "stolen": stolen,
        "severe_atk_or_ws": severe,
        "elapsed_sec": elapsed,
        "ok": bool(result.get("ok")) if isinstance(result, dict) else result is not None,
        "result_summary": _summarize(result),
        "error": (result or {}).get("error") if isinstance(result, dict) else exc,
    }
    focus_log.append(row)
    print(
        f"[{row['t']}] {name}  elapsed={elapsed}s  stolen={stolen}  "
        f"before={before['title']!r} -> after={after['title']!r}  "
        f"ok={row['ok']}  err={row['error']!r}",
        flush=True,
    )
    if isinstance(result, dict):
        # print truncated real return
        dump = json.dumps(result, ensure_ascii=False, default=str)
        if len(dump) > 1200:
            dump = dump[:1200] + "…(trunc)"
        print(f"  RET: {dump}", flush=True)

    if record_api:
        api_rows.append(
            {
                "api": name,
                "ok": row["ok"],
                "reasonable": _reasonable(name, result),
                "elapsed_sec": elapsed,
                "stolen": stolen,
                "problem": row["error"] or (_issue_hint(name, result) if isinstance(result, dict) else None),
                "summary": row["result_summary"],
            }
        )

    if stolen:
        issues.append(
            {
                "sev": "P0" if severe else "P1",
                "title": f"抢焦点: {name}",
                "现象": f"前台从 {before['title']!r}({before['hwnd']}) 变成 {after['title']!r}({after['hwnd']})",
                "复现": name,
                "期望": "USER_WORK_WINDOW 保持前台",
                "实际": after["title"],
                "影响面": "用户打字/浏览被打断",
            }
        )
    return result if isinstance(result, dict) else {"ok": False, "error": exc}


def _summarize(result) -> str:
    if not isinstance(result, dict):
        return repr(result)[:200]
    keys = (
        "ok", "offset", "count", "hit_count", "returned_lines", "matched",
        "response", "error", "already_running", "pid", "port", "seconds",
        "scanned", "truncated", "bytes", "path", "elapsed_sec", "grew_bytes",
        "frames", "plaintext_chars", "msgid_bin", "running", "steps",
        "page", "payload", "length", "source", "scope",
    )
    out = {k: result[k] for k in keys if k in result}
    # shorten long fields
    for k in ("response", "path"):
        if k in out and isinstance(out[k], str) and len(out[k]) > 120:
            out[k] = out[k][:120] + "…"
    if "matches" in result and "count" not in out:
        out["count"] = len(result.get("matches") or [])
    if "lines" in result and "count" not in out and "returned_lines" not in out:
        out["lines"] = len(result.get("lines") or [])
    if "hits" in result and "hit_count" not in out:
        out["hits"] = len(result.get("hits") or [])
    if "frames" in result and isinstance(result["frames"], list):
        out["frames"] = len(result["frames"])
    s = json.dumps(out, ensure_ascii=False, default=str)
    return s[:400]


def _reasonable(name: str, result) -> bool:
    if not isinstance(result, dict):
        return False
    if result.get("skipped"):
        return False
    # expected failures still "handled"
    if name.startswith("ERR_") or "empty" in name.lower() or "illegal" in name.lower():
        return result.get("ok") is False and bool(result.get("error"))
    return bool(result.get("ok"))


def _issue_hint(name: str, result: dict) -> str | None:
    if not result.get("ok") and result.get("error"):
        return str(result.get("error"))[:200]
    return None


def ensure_user_window():
    import tkinter as tk
    import win32gui

    def run_ui():
        root = tk.Tk()
        root.title("USER_WORK_WINDOW")
        root.geometry("420x140+100+100")
        e = tk.Entry(root, width=48)
        e.pack(pady=20)
        e.insert(0, "typing as user…")
        root.update()
        holder["root"] = root
        holder["entry"] = e
        root.mainloop()

    threading.Thread(target=run_ui, daemon=True).start()
    time.sleep(2.5)
    root = holder["root"]
    hwnd = win32gui.GetAncestor(int(root.winfo_id()), 2) or int(root.winfo_id())
    try:
        win32gui.SetForegroundWindow(hwnd)
    except Exception as exc:  # noqa: BLE001
        phase_notes.append(f"SetForegroundWindow warn: {exc}")
    holder["entry"].focus_force()
    holder["hwnd"] = hwnd
    time.sleep(0.5)
    return hwnd


def close_user_window():
    root = holder.get("root")
    if root is not None:
        try:
            root.after(0, root.destroy)
        except Exception:  # noqa: BLE001
            pass
        time.sleep(0.5)


def phase0():
    print("\n=== PHASE 0: user work window ===", flush=True)
    hwnd = ensure_user_window()
    snap = _snap("baseline")
    print(f"user hwnd={hwnd} fg={snap}", flush=True)
    if "USER_WORK_WINDOW" not in (snap["title"] or ""):
        issues.append(
            {
                "sev": "P2",
                "title": "无法把 USER_WORK_WINDOW 置前",
                "现象": f"基线前台={snap['title']!r}",
                "复现": "phase0 SetForegroundWindow",
                "期望": "USER_WORK_WINDOW",
                "实际": snap["title"],
                "影响面": "干扰判定可能偏噪（用户本就不在目标窗）",
            }
        )
    return snap


def phase1_log_apis():
    print("\n=== PHASE 1: log APIs in one session ===", flush=True)
    start = run_op(
        "session_start(COM10)",
        lambda: log_session.session_start(port=PORT, start_capture=True, window="minimized"),
        sample_after=0.8,
    )
    if not start.get("ok"):
        issues.append(
            {
                "sev": "P0",
                "title": "session_start 失败",
                "现象": start.get("error"),
                "复现": 'log_session.session_start(port="COM10")',
                "期望": "ok=True 且开始录制",
                "实际": _summarize(start),
                "影响面": "日志抓取链路不可用",
            }
        )
        # continue anyway — some read APIs may still work on old live.log

    m = run_op("mark(t)", lambda: log_session.mark("t"))
    mark_offset = m.get("offset") if isinstance(m, dict) else None

    # read_frames: NOT on log_session — document missing API
    def _missing_read_frames():
        if hasattr(log_session, "read_frames"):
            return log_session.read_frames()
        return {
            "ok": False,
            "error": "API_MISSING: log_session.read_frames 不存在（仅 atk_direct.read_frames）",
        }

    run_op("log_session.read_frames(缺失探测)", _missing_read_frames)
    issues.append(
        {
            "sev": "P2",
            "title": "log_session.read_frames API 不存在",
            "现象": "任务要求调用 log_session.read_frames，模块无此函数",
            "复现": "hasattr(log_session,'read_frames')",
            "期望": "会话内增量读帧 API",
            "实际": "只有 atk_direct.read_frames（btapi 通道）",
            "影响面": "文档/任务与实现不一致，GUI 会话无法用同名 API 读帧",
        }
    )

    run_op("log_tail(20)", lambda: live_log.log_tail(lines=20))
    run_op("log_search(PMU,500)", lambda: live_log.log_search("PMU", lines=500))

    if mark_offset is not None:
        run_op(
            "log_search(PMU,since_offset)",
            lambda: live_log.log_search("PMU", since_offset=mark_offset),
        )
    else:
        phase_notes.append("skip since_offset search: mark failed")

    # whole_file with hard cap
    def _whole():
        box: dict = {}

        def worker():
            try:
                box["r"] = live_log.log_search("Boot Reason", whole_file=True)
            except Exception as e:  # noqa: BLE001
                box["r"] = {"ok": False, "error": f"{type(e).__name__}: {e}"}

        th = threading.Thread(target=worker, daemon=True)
        th.start()
        th.join(WHOLE_FILE_CAP)
        if th.is_alive():
            return {
                "ok": False,
                "error": f"whole_file search exceeded {WHOLE_FILE_CAP}s — aborted wait",
                "timeout": True,
            }
        return box.get("r") or {"ok": False, "error": "no result"}

    wf = run_op("log_search(Boot Reason,whole_file)", _whole, sample_after=0.5)
    if isinstance(wf, dict) and wf.get("timeout"):
        issues.append(
            {
                "sev": "P1",
                "title": "whole_file 搜索超过 60s",
                "现象": wf.get("error"),
                "复现": 'live_log.log_search("Boot Reason", whole_file=True)',
                "期望": "可接受时间内返回或可取消",
                "实际": f">{WHOLE_FILE_CAP}s 仍未返回",
                "影响面": "大 live.log 时阻塞 MCP 工具线程",
            }
        )

    run_op("log_read(50)", lambda: live_log.log_read(max_lines=50))
    run_op("log_follow(3,PMU)", lambda: live_log.log_follow(seconds=3, pattern="PMU"), sample_after=0.3)

    if mark_offset is not None:
        run_op(
            "log_watch(PMU,5s)",
            lambda: log_session.watch(["PMU"], timeout_sec=5, since_offset=mark_offset),
            sample_after=0.3,
        )
        run_op(
            "slice_log(PMU,30)",
            lambda: log_session.slice_log(mark_offset, keywords=["PMU"], max_lines=30),
        )
    run_op("log_decode_info", lambda: live_log.log_decode_info())
    run_op("log_session_status", lambda: log_session.session_status())
    run_op("read_gui_log", lambda: log_session.read_gui_log())


def phase2_channels():
    print("\n=== PHASE 2: command channels ===", flush=True)

    # 1) GUI AT x3 rapid
    for i in range(3):
        r = run_op(
            f"send_via_gui AT#{i+1}",
            lambda: log_session.send_via_gui(SAFE_AT, page="at", wait_after=0.8),
            sample_after=0.5,
            record_api=False,
        )
        channel_rows.append(
            {
                "channel": "GUI AT",
                "trial": i + 1,
                "ok": bool(r.get("ok")),
                "response": (r.get("response") or "")[:200],
                "stolen": focus_log[-1]["stolen"] if focus_log else None,
                "elapsed_sec": focus_log[-1]["elapsed_sec"] if focus_log else None,
                "error": r.get("error"),
            }
        )

    # 2) GUI Raw handshake
    r = run_op(
        "send_via_gui RAW handshake",
        lambda: log_session.send_via_gui(SAFE_RAW, page="raw", wait_after=1.0),
        sample_after=0.5,
        record_api=False,
    )
    channel_rows.append(
        {
            "channel": "GUI Raw",
            "trial": 1,
            "ok": bool(r.get("ok")),
            "response": (r.get("response") or "")[:200],
            "stolen": focus_log[-1]["stolen"] if focus_log else None,
            "elapsed_sec": focus_log[-1]["elapsed_sec"] if focus_log else None,
            "error": r.get("error"),
        }
    )

    # 3) btapi direct — must stop GUI session first
    run_op("session_stop(for btapi)", lambda: log_session.session_stop(close_tool=True, stop_capture=True))
    time.sleep(1.0)

    r_start = run_op(
        "atk_direct.start(COM10)",
        lambda: atk_direct.start(port=PORT),
        record_api=False,
    )
    r_at = {"ok": False, "error": "skipped: start failed"}
    if r_start.get("ok"):
        r_at = run_op(
            "atk_direct.send_at",
            lambda: atk_direct.send_at(SAFE_AT),
            record_api=False,
        )
    r_stop = run_op("atk_direct.stop", lambda: atk_direct.stop(), record_api=False)
    channel_rows.append(
        {
            "channel": "btapi direct",
            "trial": 1,
            "ok": bool(r_at.get("ok")),
            "response": _summarize(r_at),
            "stolen": any(
                x["stolen"]
                for x in focus_log
                if x["op"].startswith("atk_direct")
            ),
            "elapsed_sec": sum(
                x["elapsed_sec"]
                for x in focus_log
                if x["op"].startswith("atk_direct")
            ),
            "error": r_at.get("error") or r_start.get("error") or r_stop.get("error"),
            "start_ok": r_start.get("ok"),
            "stop_ok": r_stop.get("ok"),
        }
    )

    # 4) inject channel — session still stopped
    r_inj = run_op(
        "race.device_send_at inject",
        lambda: race.device_send_at(SAFE_AT, com=PORT),
        record_api=False,
    )
    channel_rows.append(
        {
            "channel": "inject",
            "trial": 1,
            "ok": bool(r_inj.get("ok")),
            "response": _summarize(r_inj),
            "stolen": focus_log[-1]["stolen"] if focus_log else None,
            "elapsed_sec": focus_log[-1]["elapsed_sec"] if focus_log else None,
            "error": r_inj.get("error"),
        }
    )


def phase3_stress():
    print("\n=== PHASE 3: stress & boundaries ===", flush=True)

    # restart session for GUI burst + concurrent
    run_op(
        "session_start(again)",
        lambda: log_session.session_start(port=PORT, start_capture=True, window="minimized"),
        sample_after=0.8,
    )

    # rapid 5x send
    for i in range(5):
        run_op(
            f"burst_send_via_gui#{i+1}",
            lambda: log_session.send_via_gui(SAFE_AT, page="at", wait_after=0.3),
            sample_after=0.2,
            record_api=False,
        )
        time.sleep(0.5)

    # start/stop x3
    for i in range(3):
        if _left() < 40:
            phase_notes.append(f"skip remaining start/stop loops at i={i}")
            break
        run_op(
            f"cycle_stop#{i+1}",
            lambda: log_session.session_stop(close_tool=True, stop_capture=True),
            sample_after=0.5,
            record_api=False,
        )
        time.sleep(0.8)
        orphan = live_log._orphan_parser_pids()
        atk = atk_ui.running_atk_pids()
        ws = _probe_wireshark()
        print(f"  after stop#{i+1}: atk={atk} orphan={orphan} ws={ws}", flush=True)
        if atk or orphan or ws:
            issues.append(
                {
                    "sev": "P1",
                    "title": f"启停循环残留 after stop#{i+1}",
                    "现象": f"atk={atk} orphan={orphan} wireshark={ws}",
                    "复现": "session_start/stop x3",
                    "期望": "残留为空",
                    "实际": f"atk={atk} orphan={orphan} ws={ws}",
                    "影响面": "串口占用/资源泄漏",
                }
            )
        run_op(
            f"cycle_start#{i+1}",
            lambda: log_session.session_start(port=PORT, start_capture=True, window="minimized"),
            sample_after=0.8,
            record_api=False,
        )

    # concurrent reads
    def _conc():
        box: dict = {"errs": []}

        def t_tail():
            try:
                box["tail"] = live_log.log_tail(lines=10)
            except Exception as e:  # noqa: BLE001
                box["errs"].append(f"tail:{e}")

        def t_search():
            try:
                box["search"] = live_log.log_search("PMU", lines=200)
            except Exception as e:  # noqa: BLE001
                box["errs"].append(f"search:{e}")

        def t_frames():
            try:
                # best available "frames-ish": mark+slice or status
                m = log_session.mark("conc")
                box["frames_proxy"] = {
                    "mark": m,
                    "status": log_session.session_status(),
                }
            except Exception as e:  # noqa: BLE001
                box["errs"].append(f"frames:{e}")

        ts = [threading.Thread(target=f, daemon=True) for f in (t_tail, t_search, t_frames)]
        for t in ts:
            t.start()
        for t in ts:
            t.join(15)
        alive = [t.name for t in ts if t.is_alive()]
        return {
            "ok": not box["errs"] and not alive,
            "errs": box["errs"],
            "alive": alive,
            "tail_ok": bool((box.get("tail") or {}).get("ok")),
            "search_ok": bool((box.get("search") or {}).get("ok")),
            "proxy": _summarize(box.get("frames_proxy") or {}),
        }

    run_op("concurrent_tail+search+status", _conc)

    # whole_file again if time
    if _left() > 70:
        def _whole2():
            box: dict = {}

            def worker():
                try:
                    box["r"] = live_log.log_search("Boot Reason", whole_file=True)
                except Exception as e:  # noqa: BLE001
                    box["r"] = {"ok": False, "error": str(e)}

            th = threading.Thread(target=worker, daemon=True)
            th.start()
            th.join(WHOLE_FILE_CAP)
            if th.is_alive():
                return {"ok": False, "error": f"timeout>{WHOLE_FILE_CAP}s", "timeout": True}
            return box.get("r") or {"ok": False, "error": "empty"}

        run_op("log_search whole_file#2", _whole2)
    else:
        phase_notes.append(f"skip whole_file#2, left={_left():.0f}s")

    # error paths
    e1 = run_op(
        "ERR_send_via_gui empty",
        lambda: log_session.send_via_gui("", page="at"),
        record_api=False,
    )
    error_rows.append({"case": "empty AT payload", "result": _summarize(e1), "graceful": bool(e1.get("error")) and not e1.get("traceback")})

    e2 = run_op(
        "ERR_slice_log illegal offset",
        lambda: log_session.slice_log(10**15, keywords=["PMU"], max_lines=5),
        record_api=False,
    )
    error_rows.append({"case": "illegal huge offset", "result": _summarize(e2), "graceful": bool(e2.get("error")) or e2.get("ok") is False})

    e3 = run_op(
        "ERR_log_watch empty keywords",
        lambda: log_session.watch([], timeout_sec=1),
        record_api=False,
    )
    error_rows.append({"case": "empty watch keywords", "result": _summarize(e3), "graceful": bool(e3.get("error"))})


def phase4_cleanup():
    print("\n=== PHASE 4: cleanup ===", flush=True)
    try:
        atk_direct.stop()
    except Exception:  # noqa: BLE001
        pass
    run_op(
        "final_session_stop",
        lambda: log_session.session_stop(close_tool=True, stop_capture=True),
        sample_after=0.8,
        record_api=False,
    )
    close_user_window()
    time.sleep(1.0)

    # kill orphan parsers if any (not flash tool)
    orphans = live_log._orphan_parser_pids()
    for pid in orphans:
        if pid == FLASH_PID_KEEP:
            continue
        try:
            util.kill_tree(pid)
        except Exception:  # noqa: BLE001
            pass
    # close leftover ATK (not flash)
    for pid in atk_ui.running_atk_pids():
        if pid == FLASH_PID_KEEP:
            continue
        try:
            atk_ui.close_window(pid)
        except Exception:  # noqa: BLE001
            pass
        try:
            util.kill_tree(pid)
        except Exception:  # noqa: BLE001
            pass

    time.sleep(1.5)
    residual = {
        "atk_pids": atk_ui.running_atk_pids(),
        "orphan_parsers": live_log._orphan_parser_pids(),
        "wireshark": _probe_wireshark(),
        "flash_still_alive": util.pid_running(FLASH_PID_KEEP),
    }
    print(f"residual={residual}", flush=True)
    return residual


def main():
    OUT.parent.mkdir(parents=True, exist_ok=True)
    print(f"START stress_ux_focus_test port={PORT} deadline=12m", flush=True)
    baseline = phase0()
    try:
        phase1_log_apis()
        if _left() > 30:
            phase2_channels()
        else:
            phase_notes.append("skip phase2: low time")
        if _left() > 40:
            phase3_stress()
        else:
            phase_notes.append("skip phase3: low time")
    finally:
        residual = phase4_cleanup()

    total = len(focus_log)
    stolen_n = sum(1 for x in focus_log if x["stolen"])
    severe_n = sum(1 for x in focus_log if x.get("severe_atk_or_ws"))

    report = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "port": PORT,
        "baseline": baseline,
        "stats": {
            "ops": total,
            "stolen": stolen_n,
            "severe_atk_or_ws": severe_n,
            "ratio": f"{stolen_n}/{total}",
        },
        "focus_log": focus_log,
        "api_rows": api_rows,
        "channel_rows": channel_rows,
        "error_rows": error_rows,
        "issues": sorted(issues, key=lambda x: x.get("sev", "P9")),
        "residual": residual,
        "phase_notes": phase_notes,
        "elapsed_total_sec": round(12 * 60 - _left(), 1),
    }
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nREPORT written: {OUT}", flush=True)
    print(f"STATS stolen={stolen_n}/{total} severe={severe_n}", flush=True)
    return report


if __name__ == "__main__":
    main()
