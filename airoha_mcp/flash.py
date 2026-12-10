# -*- coding: utf-8 -*-
"""AIROHA Flash Tool：状态、配置、dry-run、正式烧录。

flash_run / flash_dry_run 会启动官方 GUI。flash_run 默认会真的点 Start。
"""
from __future__ import annotations

import re
import subprocess
import time
from pathlib import Path

from airoha_mcp import config, race, util

_RC = {0: "PASS", 1: "ERROR", 2: "FAIL", 3: "TIMEOUT"}
_SUSPECT = re.compile(r"fail|error|unable|timeout|exception", re.IGNORECASE)
_PASS_FAIL = re.compile(r"pass_fail\s*=\s*(\d+)", re.IGNORECASE)


def _flash_root() -> tuple[Path | None, dict | None]:
    return config.require_dir("flash")


def _latest_slot(folder: Path) -> Path | None:
    log_dir = folder / "log"
    if not log_dir.is_dir():
        return None
    files = [item for item in log_dir.glob("slot0_*.txt") if item.is_file()]
    if not files:
        return None
    return max(files, key=lambda item: item.stat().st_mtime)


def _summarize_log(path: Path | None, lines: int = 40) -> dict:
    if path is None or not path.is_file():
        return {"path": None, "exists": False, "pass_fail": None, "suspects": [], "tail": []}
    tail = util.tail_lines(path, lines, max_bytes=512_000)
    text = "\n".join(tail)
    found = _PASS_FAIL.findall(text)
    suspects = [line for line in tail if _SUSPECT.search(line)]
    return {
        "path": str(path),
        "exists": True,
        "file": util.file_stat(path),
        "pass_fail": int(found[-1]) if found else None,
        "suspects": suspects[:40],
        "tail": tail,
    }


def _read_config(folder: Path) -> dict:
    ini = folder / "Config.ini"
    if not ini.is_file():
        return {"ok": False, "error": f"找不到 {ini}", "path": str(ini)}
    text = util.decode_output(ini.read_bytes())
    return {"ok": True, "path": str(ini), "text": text, "user": _parse_user(text)}


def _parse_user(text: str) -> dict:
    section = None
    user: dict[str, str] = {}
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            section = stripped[1:-1].strip().lower()
            continue
        if section == "user" and "=" in line and not stripped.startswith((";", "#")):
            key, value = line.split("=", 1)
            user[key.strip()] = value.strip()
    return user


def _write_user(text: str, updates: dict[str, str]) -> str:
    newline = "\r\n" if "\r\n" in text else "\n"
    lines = text.splitlines()
    section = None
    seen: set[str] = set()
    out: list[str] = []
    inserted = False

    def flush_missing() -> None:
        nonlocal inserted
        for key, value in updates.items():
            if key not in seen:
                out.append(f"{key}={value}")
                seen.add(key)
        inserted = True

    for line in lines:
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            if section == "user" and not inserted:
                flush_missing()
            section = stripped[1:-1].strip().lower()
            out.append(line)
            continue
        if section == "user" and "=" in line and not stripped.startswith((";", "#")):
            key = line.split("=", 1)[0].strip()
            if key in updates:
                out.append(f"{key}={updates[key]}")
                seen.add(key)
                continue
        out.append(line)
    if section == "user" and not inserted:
        flush_missing()
    if not seen:
        if out and out[-1] != "":
            pass
        out.append("[user]")
        for key, value in updates.items():
            out.append(f"{key}={value}")
    body = newline.join(out)
    if text.endswith(("\n", "\r\n")):
        body += newline
    return body


def flash_status() -> dict:
    """烧录目录是否齐全、GUI 进程是否在跑、Config.ini、最新 slot 日志摘要。"""
    folder, err = _flash_root()
    if err:
        return err
    files = {
        "AIROHA_Flash_Tool.exe": (folder / "AIROHA_Flash_Tool.exe").is_file(),
        "auto_flash.ps1": (folder / "auto_flash.ps1").is_file(),
        "Config.ini": (folder / "Config.ini").is_file(),
        "flash.bat": (folder / "flash.bat").is_file(),
    }
    ready = files["AIROHA_Flash_Tool.exe"] and files["auto_flash.ps1"]
    proc = util.process_running("AIROHA_Flash_Tool.exe")
    config_info = _read_config(folder)
    latest = _summarize_log(_latest_slot(folder), lines=12)
    result = {
        "ok": ready,
        "dir": str(folder),
        "ready": ready,
        "running": bool(proc.get("running")),
        "files": files,
        "config": config_info if config_info.get("ok") else {"error": config_info.get("error")},
        "latest_log": {
            "path": latest.get("path"),
            "pass_fail": latest.get("pass_fail"),
            "suspects": latest.get("suspects"),
            "tail": latest.get("tail"),
        },
    }
    if not ready:
        result["error"] = "烧录目录不完整（需要 AIROHA_Flash_Tool.exe 与 auto_flash.ps1）"
    return result


def flash_config(cfg_path: str | None = None, port: str | None = None) -> dict:
    """读或写注册 flash 目录里的 Config.ini，只动 [user] 的 cfg_path / port。

    两个参数都省略时只读。传入任一参数会改写文件。会改写官方工具配置。
    """
    folder, err = _flash_root()
    if err:
        return err
    current = _read_config(folder)
    if not current.get("ok"):
        return current
    if cfg_path is None and port is None:
        current["ok"] = True
        return current
    updates = {}
    if cfg_path is not None:
        updates["cfg_path"] = str(cfg_path)
    if port is not None:
        updates["port"] = str(port)
    ini = folder / "Config.ini"
    try:
        ini.write_text(_write_user(current["text"], updates), encoding="utf-8")
    except OSError as exc:
        return {"ok": False, "error": f"写入 Config.ini 失败: {exc}"}
    return _read_config(folder) | {"written": updates}


def flash_latest_log(lines: int = 80) -> dict:
    """读最新 log/slot0_*.txt 的尾部，并抽出 pass_fail 与可疑错误行。"""
    try:
        lines = max(1, min(int(lines), 400))
    except (TypeError, ValueError):
        return {"ok": False, "error": "lines 必须是整数"}
    folder, err = _flash_root()
    if err:
        return err
    summary = _summarize_log(_latest_slot(folder), lines=lines)
    if not summary.get("exists"):
        return {"ok": False, "error": f"没有 log/slot0_*.txt（目录 {folder / 'log'}）", **summary}
    summary["ok"] = True
    return summary


def flash_dry_run(timeout_sec: int = 90) -> dict:
    """auto_flash.ps1 -DryRun。会启动 GUI 并确认 Start 按钮，不点击、不烧录、不重启设备。"""
    return _execute(
        reboot=False,
        dry_run=True,
        keep_open=False,
        no_launch=False,
        timeout_sec=timeout_sec,
        reboot_delay=None,
        wait=None,
    )


def flash_run(reboot: bool = False, dry_run: bool = False, keep_open: bool = False,
              no_launch: bool = False, timeout_sec: int = 90,
              reboot_delay: float | None = None, wait: float | None = None) -> dict:
    """先启动 auto_flash.ps1，再按需发重启帧。会操作硬件。

    dry_run=true 等价于只确认 Start，不烧录。
    reboot=true 且 settings 里配置了 reboot_frame 或 reboot_at 时：
    先等 reboot_delay 秒（给工具打开并点 Start），再经串口发送，然后等 wait 秒。
    两者都没配置则 reboot_sent=false，并在 warning 里说明，烧录流程仍会继续。
    退出码: 0 PASS / 2 FAIL / 3 TIMEOUT。ok 仅在 PASS 时为 true。
    """
    return _execute(
        reboot=bool(reboot),
        dry_run=bool(dry_run),
        keep_open=bool(keep_open),
        no_launch=bool(no_launch),
        timeout_sec=timeout_sec,
        reboot_delay=reboot_delay,
        wait=wait,
    )


def reboot_only(wait: float = 1.0) -> dict:
    """只发重启帧/AT，不启动烧录。未配置时 ok=false。会操作硬件。"""
    sent = _send_reboot()
    if sent.get("reboot_sent") and wait and float(wait) > 0:
        time.sleep(float(wait))
    return sent


def _send_reboot() -> dict:
    settings = config.get_settings()
    frame = settings.get("reboot_frame")
    at = settings.get("reboot_at")
    if not frame and not at:
        return {
            "ok": False,
            "reboot_sent": False,
            "needs_user_input": True,
            "ask_user": (
                "重启帧是板级语义，只有用户知道目标板该发什么。"
                "请先问用户，再用 tooldirs_update_settings 写入 reboot_frame / reboot_at。"
            ),
            "warning": (
                "未配置 reboot_frame / reboot_at，未发送重启指令。"
                "重启帧是板级语义，通用默认是 null。ATK 官方命令表里 reboot 是 055a02001606（0x1606）；"
                "055a0300111101 是 0x1111 PMUOFF_MODE（关机），别拿它当重启用。"
                "确认目标板后再用 tooldirs_update_settings 写入。"
            ),
        }
    if frame:
        detail = race.device_send_raw(str(frame), handshake=False, read_back_ms=800)
    else:
        detail = race.device_send_at(str(at), handshake=True, read_back_ms=800)
    sent = bool(detail.get("ok"))
    out = {
        "ok": sent,
        "reboot_sent": sent,
        "via": "reboot_frame" if frame else "reboot_at",
        "returncode": detail.get("returncode"),
        "stdout": util.truncate(detail.get("stdout") or "", 1500),
        "stderr": util.truncate(detail.get("stderr") or "", 800),
        "com": detail.get("com"),
    }
    if not sent:
        out["error"] = detail.get("error") or detail.get("stderr") or detail.get("stdout") or "重启指令发送失败"
        out["warning"] = out["error"]
    return out


def _execute(reboot: bool, dry_run: bool, keep_open: bool, no_launch: bool,
             timeout_sec, reboot_delay, wait) -> dict:
    folder, err = _flash_root()
    if err:
        return err
    ps1 = folder / "auto_flash.ps1"
    if not ps1.is_file():
        return {"ok": False, "error": f"找不到 {ps1}", "result": "ERROR"}
    settings = config.get_settings().get("flash") or {}
    try:
        if timeout_sec is None:
            timeout_sec = int(settings.get("timeout_sec") or 90)
        timeout_sec = int(timeout_sec)
    except (TypeError, ValueError):
        return {"ok": False, "error": "timeout_sec 必须是整数", "result": "ERROR"}
    if reboot_delay is None:
        reboot_delay = float(settings.get("reboot_delay") or 7.0)
    if wait is None:
        wait = float(settings.get("wait") or 1.0)
    argv = [util.win_bin("powershell"), "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps1)]
    if no_launch:
        argv.append("-NoLaunch")
    if keep_open:
        argv.append("-KeepOpen")
    if dry_run:
        argv.append("-DryRun")
    argv += ["-TimeoutSec", str(timeout_sec)]
    start = time.monotonic()
    try:
        proc = subprocess.Popen(
            argv,
            cwd=str(folder),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            shell=False,
        )
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "stage": "launch", "result": "ERROR",
                "error": f"启动 auto_flash.ps1 失败: {exc}", "argv": argv}

    reboot_info = {"reboot_sent": False}
    warning = None
    if reboot and not dry_run:
        time.sleep(max(0.0, float(reboot_delay)))
        if proc.poll() is not None:
            warning = "auto_flash 在重启延时结束前已经退出，未发送重启指令"
            reboot_info = {"reboot_sent": False, "warning": warning}
        else:
            reboot_info = _send_reboot()
            if not reboot_info.get("reboot_sent"):
                warning = reboot_info.get("warning") or reboot_info.get("error")
            elif float(wait) > 0:
                time.sleep(float(wait))

    if dry_run:
        proc_timeout = float(timeout_sec) + 45.0
    else:
        proc_timeout = float(timeout_sec) + 30 * 60 + 120
    try:
        out, _ = proc.communicate(timeout=proc_timeout)
    except subprocess.TimeoutExpired:
        util.kill_tree(proc.pid)
        try:
            proc.kill()
        except Exception:
            pass
        out, _ = proc.communicate()
        return {
            "ok": False,
            "result": "TIMEOUT",
            "returncode": None,
            "reboot_sent": bool(reboot_info.get("reboot_sent")),
            "warning": warning,
            "reboot": reboot_info,
            "cost_s": round(time.monotonic() - start, 1),
            "error": f"烧录脚本超时 (> {proc_timeout:.0f}s)",
            "output_tail": util.decode_output(out).splitlines()[-30:],
            "log": _summarize_log(_latest_slot(folder), lines=40),
        }
    text = util.decode_output(out).strip()
    rc = proc.returncode
    result_name = _RC.get(rc, "UNKNOWN")
    log_summary = _summarize_log(_latest_slot(folder), lines=40)
    output_lines = text.splitlines()
    suspects = [line for line in output_lines if _SUSPECT.search(line)]
    suspects.extend(log_summary.get("suspects") or [])
    ok = rc == 0
    return {
        "ok": ok,
        "result": result_name,
        "returncode": rc,
        "dry_run": dry_run,
        "reboot_sent": bool(reboot_info.get("reboot_sent")),
        "warning": warning,
        "reboot": reboot_info,
        "cost_s": round(time.monotonic() - start, 1),
        "output_tail": output_lines[-30:],
        "suspects": suspects[:40],
        "log": log_summary,
        "error": None if ok else (text[-500:] or f"退出码 {rc}"),
        "argv": argv,
    }
