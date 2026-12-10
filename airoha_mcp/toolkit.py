# -*- coding: utf-8 -*-
"""ATK 的命令目录、入口清单，以及 GUI 启动。"""
from __future__ import annotations

import xml.etree.ElementTree as ET

from airoha_mcp import config, util


def _atk():
    return config.require_dir("atk")


def _load_root(path) -> ET.Element:
    return ET.fromstring(util.read_xml_text(path))


def at_catalog() -> dict:
    """解析 ListAtCommand.xml（utf-16），丢掉 command 为空的条目。"""
    folder, err = _atk()
    if err:
        return err
    path = folder / "ListAtCommand.xml"
    if not path.is_file():
        return {"ok": False, "error": f"找不到 {path}", "items": []}
    try:
        root = _load_root(path)
    except ET.ParseError as exc:
        return {"ok": False, "error": f"XML 解析失败: {exc}", "items": []}
    items = _command_items(root)
    return {"ok": True, "path": str(path), "count": len(items), "items": items}


def raw_catalog() -> dict:
    """解析 ListRawCommand.xml（utf-16），丢掉 command 为空的条目。"""
    folder, err = _atk()
    if err:
        return err
    path = folder / "ListRawCommand.xml"
    if not path.is_file():
        return {"ok": False, "error": f"找不到 {path}", "items": []}
    try:
        root = _load_root(path)
    except ET.ParseError as exc:
        return {"ok": False, "error": f"XML 解析失败: {exc}", "items": []}
    items = _command_items(root)
    return {"ok": True, "path": str(path), "count": len(items), "items": items}


def _command_items(root: ET.Element) -> list[dict]:
    items = []
    for node in root.findall("CommandItem"):
        command = (node.findtext("command") or "").strip()
        if not command:
            continue
        raw_id = node.attrib.get("id")
        try:
            item_id = int(raw_id) if raw_id is not None else None
        except ValueError:
            item_id = raw_id
        items.append({
            "id": item_id,
            "command": command,
            "description": (node.findtext("description") or "").strip(),
        })
    return items


def toolkit_list() -> dict:
    """解析 entrance_description.xml，列出 title / console_flag / is_console_only。"""
    folder, err = _atk()
    if err:
        return err
    path = folder / "entrance_description.xml"
    if not path.is_file():
        return {"ok": False, "error": f"找不到 {path}", "items": []}
    try:
        root = _load_root(path)
    except ET.ParseError as exc:
        return {"ok": False, "error": f"XML 解析失败: {exc}", "items": []}
    items = []
    for node in root.findall("Entrance"):
        title = node.attrib.get("title") or ""
        flag = node.attrib.get("console_flag") or node.attrib.get("consoleFlag") or ""
        if not title and not flag:
            continue
        only = (node.findtext("is_console_only") or "").strip().lower()
        items.append({
            "title": title,
            "console_flag": flag,
            "is_console_only": only in ("true", "1", "yes"),
        })
    return {"ok": True, "path": str(path), "count": len(items), "items": items}


def toolkit_launch(console_flag: str, extra_args: list[str] | None = None) -> dict:
    """后台启动 Airoha.Tool.Kit.exe <console_flag>。会打开 GUI，不等待退出。

    console_flag 来自 toolkit_list，例如 logging_tool、extend_mp_tool。
    标准流已与 MCP 进程隔开，避免 GUI 把协议写坏。返回 pid。
    """
    import subprocess
    if not console_flag or not str(console_flag).strip():
        return {"ok": False, "error": "console_flag 不能为空"}
    folder, err = _atk()
    if err:
        return err
    exe = folder / "Airoha.Tool.Kit.exe"
    if not exe.is_file():
        return {"ok": False, "error": f"找不到 {exe}"}
    argv = [str(exe), str(console_flag).strip()]
    if extra_args:
        argv.extend(str(item) for item in extra_args)
    flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
    kwargs = {}
    try:
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = 7  # SW_SHOWMINNOACTIVE：最小化且不抢焦点
        kwargs["startupinfo"] = si
    except Exception:  # noqa: BLE001
        pass
    try:
        proc = subprocess.Popen(
            argv,
            cwd=str(folder),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            shell=False,
            creationflags=flags,
            **kwargs,
        )
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    return {"ok": True, "pid": proc.pid, "argv": argv}
