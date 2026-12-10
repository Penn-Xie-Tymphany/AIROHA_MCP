# -*- coding: utf-8 -*-
"""serial_bridge 启停。start/stop 会改变谁占用物理串口。"""
from __future__ import annotations

from airoha_mcp import config, util


def _script(name: str) -> tuple[str | None, dict | None]:
    folder, err = config.require_dir("live")
    if err:
        return None, err
    path = folder / name
    if not path.is_file():
        return None, {"ok": False, "error": f"找不到 {path}"}
    return str(path), None


def serialbridge_status() -> dict:
    """serial_bridge.exe 是否在跑、bridge.log 尾部、以及 settings.com 描述的拓扑。"""
    folder, err = config.require_dir("live")
    if err:
        return err
    running = util.process_running("serial_bridge.exe")
    com = (config.get_settings().get("com") or {})
    mode = str(com.get("mode") or "A").upper()
    if mode == "B":
        topology = (
            f"模式 B: 桥应独占 phys={com.get('phys')}，命令走 ctrl={com.get('ctrl')}，"
            f"LOG 工具看 log_mirror={com.get('log_mirror')}（只读）。"
            "官方 start_bridge_final.ps1 内部写死了它自己的端口，改 settings.com 不会改那个脚本。"
        )
    else:
        topology = (
            f"模式 A: 命令直接打开 phys={com.get('phys')}，不需要桥。"
            f"桥若在跑会独占该口，inject 会打开失败。ctrl={com.get('ctrl')} "
            f"log_mirror={com.get('log_mirror')} 只在模式 B 使用。"
        )
    log_path = folder / "bridge.log"
    return {
        "ok": True if running.get("ok", True) else False,
        "running": bool(running.get("running")),
        "process": running,
        "dir": str(folder),
        "bridge_log": util.file_stat(log_path),
        "bridge_log_tail": util.tail_lines(log_path, 30) if log_path.is_file() else [],
        "com": com,
        "topology": topology,
        "error": running.get("error"),
    }


def serialbridge_start() -> dict:
    """运行 start_bridge_final.ps1。会启动 serial_bridge 并占用物理串口。

    模式 B 需要事先用管理员跑过 ai_live_log/setup_com0com_full.bat 建立虚拟串口对。
    脚本里的 COM 号是脚本自己的，与 settings.com 独立。
    """
    script, err = _script("start_bridge_final.ps1")
    if err:
        return err
    folder, _ = config.require_dir("live")
    result = util.powershell_file(script, [], timeout=40, cwd=str(folder) if folder else None)
    status = util.process_running("serial_bridge.exe")
    result["running_after"] = bool(status.get("running"))
    if result.get("ok") and not result["running_after"]:
        result["warning"] = "脚本返回成功，但随后没有看到 serial_bridge.exe。请看 bridge.log。"
    return result


def serialbridge_stop() -> dict:
    """运行 stop_bridge.ps1，结束 serial_bridge.exe，释放物理串口。"""
    script, err = _script("stop_bridge.ps1")
    if err:
        return err
    folder, _ = config.require_dir("live")
    result = util.powershell_file(script, [], timeout=30, cwd=str(folder) if folder else None)
    status = util.process_running("serial_bridge.exe")
    result["running_after"] = bool(status.get("running"))
    return result
