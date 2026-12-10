# -*- coding: utf-8 -*-
"""RACE 帧的本地解析/构造，以及经官方 exe 的设备命令。

device_send_* / device_reliable_send 会打开串口写数据，属于硬件操作。
race_parse / race_build_at / device_check 不发送。
"""
from __future__ import annotations

from airoha_mcp import config, util

TYPE_NAMES = {
    0x5A: "需响应",
    0x5B: "响应",
    0x5C: "无需响应",
    0x5D: "通知",
}

RACE_NAMES = {
    0x0F15: "版本握手",
    0x0F92: "ATCI",
    0x0D00: "relay查询",
    0x0D01: "relay",
    0x1111: "PMU电源模式",
    0x1112: "RTC电源模式",
    0x1113: "SLEEP电源模式",
}

_RELIABLE_RC = {
    0: "设备已确认",
    2: "重试耗尽",
    3: "resp管道失败",
    4: "inject失败",
    5: "参数错误",
}

_DCHS = ("local", "other", "both")


def _live_tool(name: str) -> tuple[str | None, dict | None]:
    folder, err = config.require_dir("live")
    if err:
        return None, err
    path = folder / name
    if not path.is_file():
        return None, {"ok": False, "error": f"找不到 {path}"}
    return str(path), None


def parse_hex(text: str) -> bytes:
    if text is None or not str(text).strip():
        raise ValueError("hex 为空")
    raw = str(text).replace("0x", "").replace("0X", "")
    hexonly = "".join(ch for ch in raw if ch not in " \t\r\n,:-")
    if not hexonly:
        raise ValueError("hex 为空")
    if len(hexonly) % 2:
        raise ValueError("hex 字符数为奇数")
    if any(ch not in "0123456789abcdefABCDEF" for ch in hexonly):
        raise ValueError("hex 含非法字符")
    return bytes.fromhex(hexonly)


def hex_spaced(data: bytes) -> str:
    return " ".join(f"{byte:02X}" for byte in data)


def build_frame(race_type: int, race_id: int, payload: bytes) -> bytes:
    length = 2 + len(payload)
    if length > 0xFFFF:
        raise ValueError("payload 过长")
    return bytes((
        0x05,
        race_type & 0xFF,
        length & 0xFF,
        (length >> 8) & 0xFF,
        race_id & 0xFF,
        (race_id >> 8) & 0xFF,
    )) + payload


def _ascii_hint(payload: bytes) -> str | None:
    if not payload:
        return None
    if all(byte in (9, 10, 13) or 32 <= byte < 127 for byte in payload):
        return payload.decode("ascii")
    return None


def _one_frame(data: bytes, index: int) -> tuple[dict | None, int, str | None]:
    """从 index 解析一帧。返回 (frame, 下一偏移, 警告)。解析失败时下一偏移 = index+1。"""
    if index >= len(data) or data[index] != 0x05:
        return None, index + 1, None
    if index + 6 > len(data):
        return None, len(data), "尾部不足一帧"
    race_type = data[index + 1]
    length = data[index + 2] | (data[index + 3] << 8)
    total = 4 + length
    if length < 2 or total < 6:
        return None, index + 1, f"offset {index}: len={length} 非法"
    if index + total > len(data):
        return None, len(data), f"offset {index}: 帧被截断 (需要 {total} 字节)"
    race_id = data[index + 4] | (data[index + 5] << 8)
    payload = data[index + 6:index + total]
    frame = {
        "offset": index,
        "type": f"0x{race_type:02X}",
        "type_name": TYPE_NAMES.get(race_type, "未知"),
        "raceid": f"0x{race_id:04X}",
        "raceid_name": RACE_NAMES.get(race_id, ""),
        "len": length,
        "len_ok": length == 2 + len(payload),
        "payload_hex": hex_spaced(payload),
        "ascii": _ascii_hint(payload),
        "hex": hex_spaced(data[index:index + total]),
    }
    if race_id == 0x0D01 and len(payload) >= 2:
        frame["relay_prefix"] = hex_spaced(payload[:2])
        inner = payload[2:]
        if inner.startswith(b"\x05") and len(inner) >= 6:
            inner_frame, _, _ = _one_frame(inner, 0)
            if inner_frame and inner_frame["offset"] == 0:
                frame["inner"] = inner_frame
    return frame, index + total, None


def race_parse(hex: str) -> dict:
    """本地拆多帧 RACE，不调用外部程序。

    帧格式: 05 <type> <len LE 2B> <raceid LE 2B> <payload>，len = 2 + payload。
    type: 5A 需响应 / 5B 响应 / 5C 无需响应 / 5D 通知。
    """
    try:
        data = parse_hex(hex)
    except ValueError as exc:
        return {"ok": False, "error": str(exc), "frames": []}
    frames: list[dict] = []
    warnings: list[str] = []
    index = 0
    while index < len(data):
        if data[index] != 0x05:
            warnings.append(f"offset {index}: 跳过非 0x05 字节 0x{data[index]:02X}")
            index += 1
            continue
        frame, nxt, warning = _one_frame(data, index)
        if warning:
            warnings.append(warning)
        if frame is None:
            if nxt <= index:
                break
            index = nxt
            continue
        frames.append(frame)
        index = nxt
    if not frames:
        return {"ok": False, "error": "没有解析出完整 RACE 帧", "frames": [], "warnings": warnings}
    return {
        "ok": True,
        "count": len(frames),
        "frames": frames,
        "warnings": warnings,
        "remaining_hex": hex_spaced(data[index:]) if index < len(data) else "",
    }


def _at_payload(at: str) -> bytes:
    if at is None or not str(at).strip():
        raise ValueError("at 不能为空")
    text = str(at)
    if not text.isascii():
        raise ValueError("AT 文本必须是 ASCII")
    if text.endswith("\r\n"):
        payload = text
    elif text.endswith("\n"):
        payload = text[:-1] + "\r\n"
    else:
        payload = text + "\r\n"
    return payload.encode("ascii")


def race_build_at(at: str, handshake: bool = True) -> dict:
    """本地构造 ATCI 帧（raceid 0x0F92），可选前置两条 0x0F15 握手帧。

    这是明文帧预览，不含 --dchs both 时 inject 额外发送的 0x0D01 relay 副本。
    AT 文本若没有结尾换行，会补上 CRLF（与设备要求的 ATCI payload 一致）。
    本函数不发送。
    """
    try:
        payload = _at_payload(at)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    frames = []
    if handshake:
        frames.append(("handshake_cpu0", build_frame(0x5A, 0x0F15, b"\x00")))
        frames.append(("handshake_cpu1", build_frame(0x5A, 0x0F15, b"\x01")))
    frames.append(("atci", build_frame(0x5A, 0x0F92, payload)))
    blob = b"".join(item[1] for item in frames)
    return {
        "ok": True,
        "at": at,
        "handshake": bool(handshake),
        "note": "仅明文帧。device_send_at 在 dchs=both 时还会由 inject 再发一份 relay 封装。",
        "frames": [{"name": name, "hex": hex_spaced(raw)} for name, raw in frames],
        "hex": hex_spaced(blob),
    }


def device_check(hex: str | None = None, at: str | None = None) -> dict:
    """调用 race_check.exe 做本地校验，不打开串口、不发送。退出码 0 表示合法。"""
    if not hex and not at:
        return {"ok": False, "error": "需要 hex 或 at"}
    if hex and at:
        return {"ok": False, "error": "hex 与 at 只能给一个"}
    exe, err = _live_tool("race_check.exe")
    if err:
        return err
    argv = [exe]
    if hex:
        argv += ["--hex", hex]
    else:
        argv += ["--at", at]
    folder, _ = config.require_dir("live")
    result = util.run_cmd(argv, timeout=20, cwd=str(folder) if folder else None)
    result["valid"] = bool(result.get("ok"))
    return result


def _check_dchs(dchs: str) -> str | dict:
    value = (dchs or "both").strip().lower()
    if value not in _DCHS:
        return {"ok": False, "error": "dchs 只能是 local / other / both"}
    return value


def device_send_at(at: str, com: str | None = None, read_back_ms: int = 2500,
                   handshake: bool = True, dchs: str = "both") -> dict:
    """airoha_inject --com --at。会操作硬件：打开串口并把 AT 写给设备。

    com 省略时按 settings.com：模式 A 用 phys，模式 B 用 ctrl。
    handshake=true 保持 inject 默认握手；false 追加 --no-handshake。
    模式 A 会独占物理口，LOG 工具不能同时打开同一端口。
    """
    return _inject(at=at, hex_text=None, com=com, read_back_ms=read_back_ms,
                   handshake=handshake, dchs=dchs, flag="--at")


def device_send_raw(hex: str, com: str | None = None, read_back_ms: int = 2500,
                    handshake: bool = False, dchs: str = "both") -> dict:
    """airoha_inject --com --raw。会操作硬件：把给定字节原样写到串口。

    默认 handshake=false（原始帧通常已自带握手）。电源类 raceid（0x1111 等）也会照发。
    """
    return _inject(at=None, hex_text=hex, com=com, read_back_ms=read_back_ms,
                   handshake=handshake, dchs=dchs, flag="--raw")


def _inject(at, hex_text, com, read_back_ms, handshake, dchs, flag: str) -> dict:
    checked = _check_dchs(dchs)
    if isinstance(checked, dict):
        return checked
    payload = at if flag == "--at" else hex_text
    if payload is None or not str(payload).strip():
        return {"ok": False, "error": "发送内容为空"}
    try:
        read_back_ms = int(read_back_ms)
    except (TypeError, ValueError):
        return {"ok": False, "error": "read_back_ms 必须是整数"}
    if read_back_ms < 0:
        return {"ok": False, "error": "read_back_ms 不能为负"}
    port, mode, com_cfg = config.resolve_com(com)
    if not port:
        return {"ok": False, "error": "没有可用串口。请在 settings.com 配置 phys/ctrl，或显式传 com"}
    exe, err = _live_tool("airoha_inject.exe")
    if err:
        return err
    argv = [exe, "--com", port, flag, str(payload), "--dchs", checked,
            "--read-back", str(read_back_ms)]
    if not handshake:
        argv.append("--no-handshake")
    folder, _ = config.require_dir("live")
    timeout = max(15.0, read_back_ms / 1000.0 + 20.0)
    result = util.run_cmd(argv, timeout=timeout, cwd=str(folder) if folder else None)
    result["com"] = port
    result["mode"] = mode
    result["baud"] = com_cfg.get("baud")
    result["handshake"] = bool(handshake)
    result["dchs"] = checked
    return result


def device_reliable_send(at: str | None = None, hex: str | None = None,
                         com: str | None = None, retry: int = 3,
                         timeout_ms: int = 2000, dchs: str = "both",
                         pattern: str | None = None) -> dict:
    """调用 send_reliable_com.ps1。会操作硬件。

    退出码: 0 设备已确认 / 2 重试耗尽 / 3 resp 管道失败 / 4 inject 失败 / 5 参数错。
    ok 仅在退出码 0 时为 true。响应尾部来自 resp_reliable_last.log。

    该脚本在发送前会连接命名管道 airoha_resp（由 serial_bridge 抄送设备响应）。
    管道不在时退出码 3。模式 B（桥独占物理口、命令走 ctrl）才是它的设计路径；
    模式 A 的闭环确认请用 device_send_at / device_send_raw 的 read_back。
    """
    checked = _check_dchs(dchs)
    if isinstance(checked, dict):
        return checked
    if bool(at) == bool(hex):
        return {"ok": False, "error": "at 与 hex 必须且只能给一个"}
    try:
        retry = int(retry)
        timeout_ms = int(timeout_ms)
    except (TypeError, ValueError):
        return {"ok": False, "error": "retry / timeout_ms 必须是整数"}
    if retry < 1 or timeout_ms < 1:
        return {"ok": False, "error": "retry 与 timeout_ms 必须 >= 1"}
    port, mode, _com_cfg = config.resolve_com(com)
    if not port:
        return {"ok": False, "error": "没有可用串口。请配置 settings.com 或显式传 com"}
    script, err = _live_tool("send_reliable_com.ps1")
    if err:
        return err
    extra = ["-Com", port, "-Retry", str(retry), "-TimeoutMs", str(timeout_ms), "-DCHS", checked]
    if at:
        extra = ["-At", str(at), *extra]
    else:
        extra = ["-Raw", str(hex), *extra]
    if pattern:
        extra += ["-Pattern", str(pattern)]
    folder, _ = config.require_dir("live")
    timeout = (retry + 1) * (timeout_ms / 1000.0 + 8.0) + 20.0
    result = util.powershell_file(script, extra, timeout=timeout, cwd=str(folder) if folder else None)
    rc = result.get("returncode")
    reason = _RELIABLE_RC.get(rc, f"未知退出码 {rc}")
    result["ok"] = rc == 0
    result["reason"] = reason
    result["com"] = port
    result["mode"] = mode
    result["resp_tail"] = _resp_tail(80)
    if mode == "A":
        result["warning"] = (
            "当前为模式 A（直连物理口）。send_reliable_com.ps1 仍要连接 airoha_resp 管道，"
            "通常需要 serial_bridge 已运行；管道不在时退出码为 3。"
            "模式 A 更适合 device_send_at/device_send_raw 的 read_back。"
        )
    return result


def _resp_tail(lines: int) -> list[str]:
    folder, err = config.require_dir("live")
    if err or folder is None:
        return []
    for name in ("resp_reliable_last.log", "resp_capture.log"):
        path = folder / name
        if path.is_file():
            return util.tail_lines(path, lines)
    return []


def device_read_resp(lines: int = 100) -> dict:
    """读最近一次可靠发送的响应日志。优先 resp_reliable_last.log，否则 resp_capture.log。"""
    try:
        lines = max(1, min(int(lines), 2000))
    except (TypeError, ValueError):
        return {"ok": False, "error": "lines 必须是整数"}
    folder, err = config.require_dir("live")
    if err:
        return err
    for name in ("resp_reliable_last.log", "resp_capture.log"):
        path = folder / name
        if path.is_file():
            data = util.tail_lines(path, lines)
            return {
                "ok": True,
                "path": str(path),
                "file": util.file_stat(path),
                "total_returned": len(data),
                "lines": data,
            }
    return {
        "ok": False,
        "error": f"找不到 resp_reliable_last.log / resp_capture.log（目录 {folder}）",
        "lines": [],
    }


def send_for_bridge(hex_str: str | None = None, at: str | None = None,
                    plain: str | None = None, handshake: bool = False,
                    check_first: bool = False) -> dict:
    """桥接协议 cmd.send：转到 v3 串口通道。plain 不再支持。"""
    if at is not None:
        if check_first:
            checked = device_check(at=at)
            if not checked.get("ok"):
                return {"ok": False, "error": "RACE 校验未通过", "check": checked}
        return device_send_at(at, handshake=bool(handshake))
    if hex_str is not None:
        if check_first:
            checked = device_check(hex=hex_str)
            if not checked.get("ok"):
                return {"ok": False, "error": "RACE 校验未通过", "check": checked}
        return device_send_raw(hex_str, handshake=bool(handshake))
    if plain is not None:
        return {"ok": False, "error": "plain 发送不在 v3 串口通道内，请改用 at 或 hex"}
    return {"ok": False, "error": "send 需要 hex 或 at"}
