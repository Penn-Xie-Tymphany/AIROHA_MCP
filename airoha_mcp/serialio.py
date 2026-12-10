# -*- coding: utf-8 -*-
"""串口枚举，以及桥接协议仍要用的命名管道读取。"""
from __future__ import annotations

import json
import re
import time

from airoha_mcp import util

# 端口提取必须严格：com0com / COM0COM\... 这类名字里也含 "COM0"，
# 宽松的 COM\d+ 会把两台 com0com 都挤成 COM0。只认括号里的 (COMn) 或独立词 COMn。
_PORT_RE_PAREN = re.compile(r"\((COM\d+)\)", re.IGNORECASE)
_PORT_RE_WORD = re.compile(r"\b(COM\d+)\b", re.IGNORECASE)


def _port_of(*texts) -> str:
    """从候选文本提取规范化的 COMn；提不到返回空串（不会把整段 DeviceID 当 key）。"""
    for text in texts:
        s = str(text or "")
        if not s:
            continue
        match = _PORT_RE_PAREN.search(s) or _PORT_RE_WORD.search(s)
        if match:
            return match.group(1).upper()
    return ""

_PS_PORTS = r"""
$ErrorActionPreference = 'Continue'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false
$items = @()
$err = ''
try {
  # Win32_PnPEntity 的类别字段是 PNPClass；Class='Ports' 会报无效查询。
  $items = @(Get-CimInstance Win32_PnPEntity -Filter "PNPClass='Ports'" |
    Select-Object Name, DeviceID, Manufacturer, Status)
} catch {
  $err = $_.Exception.Message
  $items = @()
}
$names = @()
try {
  # System.IO.Ports 在 .NET Framework 里就在 System 程序集里，不需要 Add-Type。
  $names = @([System.IO.Ports.SerialPort]::GetPortNames())
} catch {
  if (-not $err) { $err = $_.Exception.Message }
}
$payload = @{ source = 'PNPClass+GetPortNames'; items = $items; names = $names; error = $err }
$json = ConvertTo-Json -InputObject $payload -Compress -Depth 4
Write-Output $json
exit 0
"""


def serial_list() -> dict:
    """枚举本机串口。PNP 提供友好名，GetPortNames 提供完整清单，两边合并去重。"""
    result = util.powershell_command(_PS_PORTS, timeout=40)
    text = (result.get("stdout") or "").strip()
    if not text:
        return {
            "ok": False,
            "error": result.get("error") or result.get("stderr") or "枚举串口失败",
            "ports": [],
        }
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        return {"ok": False, "error": f"无法解析串口枚举输出: {text[:300]}", "ports": []}

    # key: 规范化的 COMn（com0com 的 (COM4) 也能正确归到 COM4）；
    # 非 COM 命名（如 CNCA2）用大写原名做 key，port 留空。
    merged: dict[str, dict] = {}

    def _sort_key(item: dict):
        port = str(item.get("port") or "")
        match = re.match(r"COM(\d+)$", port, re.IGNORECASE)
        if match:
            return (0, int(match.group(1)), "")
        return (1, 0, str(item.get("name") or "").lower())

    items = payload.get("items") or []
    if isinstance(items, dict):
        items = [items]
    for item in items:
        if not isinstance(item, dict):
            continue
        name = str(item.get("Name") or "")
        device_id = str(item.get("DeviceID") or "")
        port = _port_of(name, device_id)
        key = port or name.strip().upper()
        if not key:
            continue
        friendly = {
            "port": port,
            "name": name or key,
            "device_id": device_id,
            "manufacturer": str(item.get("Manufacturer") or ""),
            "status": str(item.get("Status") or ""),
        }
        entry = merged.get(key)
        if entry is None:
            merged[key] = friendly
        else:
            # 同一端口已有记录时，只补空缺字段，保留先到的 PNP 友好名。
            for field, value in friendly.items():
                if value and not entry.get(field):
                    entry[field] = value

    names = payload.get("names") or []
    if isinstance(names, str):
        names = [names]
    for raw in names:
        s = str(raw or "").strip()
        if not s:
            continue
        port = _port_of(s)
        key = port or s.upper()
        if key not in merged:
            merged[key] = {
                "port": port,
                "name": s,
                "device_id": "",
                "manufacturer": "",
                "status": "",
            }

    ports = sorted(merged.values(), key=_sort_key)
    warning = payload.get("error") or ""
    if not ports:
        warning = (warning + "；未枚举到任何串口").strip("；")
    return {
        "ok": True,
        "source": payload.get("source") or "",
        "count": len(ports),
        "ports": ports,
        "warning": warning or None,
    }


def classify_ports(result: dict) -> dict:
    """把 serial_list 的结果分成「真实设备候选」和「虚拟口」。

    实测特征：
      - com0com 虚拟口：name 含 "com0com"，manufacturer 是 "Vyacheslav Frolov"，
        或者干脆没有 manufacturer 且 name 就是 "COMn"
      - 真实 USB 串口：manufacturer 有值（wch.cn / FTDI / Silicon Labs ...），
        name 含 "USB" / 芯片型号（CH9111、CP210x、FT232 ...）
    """
    cands: list[dict] = []
    virtual: list[dict] = []
    for p in result.get("ports") or []:
        port = str(p.get("port") or "").strip()
        if not port:
            continue
        name = str(p.get("name") or "").lower()
        mfr = str(p.get("manufacturer") or "").lower()
        if "com0com" in name or "frolov" in mfr:
            virtual.append(p)
            continue
        # 无 manufacturer 且名字就是纯 COMn -> 大概率是虚拟口/其它工具占位
        if not mfr and name.strip() == port.lower():
            virtual.append(p)
            continue
        cands.append(p)
    return {"candidates": cands, "virtual": virtual}


def guess_device_ports() -> dict:
    """猜哪个串口是真实设备（排除 com0com 虚拟口）。

    返回 candidates（真实设备候选）与 virtual（被排除的虚拟口），
    让调用方决定是自动选还是让用户确认。
    """
    r = serial_list()
    if not r.get("ok"):
        return r
    cls = classify_ports(r)
    cands = cls["candidates"]
    virtual = cls["virtual"]

    return {
        "ok": True,
        "candidates": cands,
        "virtual": virtual,
        "all": r.get("ports") or [],
        "count": len(cands),
        "note": "candidates 是真实 USB 串口；virtual 是被排除的 com0com 等虚拟口。",
    }


def read_resp_pipe(pipe_name: str = "airoha_resp", timeout_ms: int = 3000,
                   max_bytes: int = 8192) -> dict:
    """读 Windows 命名管道里的设备响应字节。桥接协议 cmd.read_resp_pipe 使用。

    不向管道写入。管道不存在时返回 ok=false。
    """
    import ctypes
    from ctypes import wintypes

    try:
        k32 = ctypes.windll.kernel32
        path = rf"\\.\pipe\{pipe_name}"
        generic_read = 0x80000000
        share = 0x3
        open_existing = 3
        invalid = ctypes.c_void_p(-1).value
        handle = k32.CreateFileW(path, generic_read, share, None, open_existing, 0, None)
        if not handle or handle == invalid:
            err = k32.GetLastError()
            if err == 231:
                k32.WaitNamedPipeW(path, int(timeout_ms))
                handle = k32.CreateFileW(path, generic_read, share, None, open_existing, 0, None)
            if not handle or handle == invalid:
                return {
                    "ok": False,
                    "error": f"管道 {path} 不可用 (err={err})",
                    "bytes": [],
                    "total": 0,
                }
        buf = ctypes.create_string_buffer(max_bytes)
        avail = wintypes.DWORD(0)
        read = wintypes.DWORD(0)
        data = bytearray()
        deadline = time.monotonic() + max(0, int(timeout_ms)) / 1000.0
        try:
            while time.monotonic() < deadline and len(data) < max_bytes:
                ok = k32.PeekNamedPipe(handle, None, 0, None, ctypes.byref(avail), None)
                if ok and avail.value > 0:
                    n = min(avail.value, max_bytes - len(data))
                    if n <= 0:
                        break
                    k32.ReadFile(handle, buf, n, ctypes.byref(read), None)
                    data += buf.raw[:read.value]
                else:
                    time.sleep(0.05)
        finally:
            k32.CloseHandle(handle)
        return {"ok": True, "total": len(data), "bytes": list(data)}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}", "bytes": [], "total": 0}
