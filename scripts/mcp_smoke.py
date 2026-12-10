# -*- coding: utf-8 -*-
"""stdio MCP 冒烟测试。只调用不碰硬件的工具。

禁止：真烧录、向串口发命令、启动 GUI。
device_check 只跑 race_check.exe 做本地校验。
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "airoha_mcp" / "server.py"

CALLS = [
    ("tooldirs_list", {}),
    ("airoha_info", {}),
    ("serial_list", {}),
    ("at_catalog", {}),
    ("raw_catalog", {}),
    ("toolkit_list", {}),
    ("race_parse", {"hex": "05 5A 03 00 15 0F 00"}),
    ("race_build_at", {"at": "AT+EBTAT=dut"}),
    ("device_check", {"at": "AT+EBTAT=dut"}),
    ("flash_status", {}),
    ("log_status", {}),
    # 日志会话的只读接口：不启动 GUI、不连串口、不发命令
    ("log_session_status", {}),
    ("log_mark", {"label": "smoke"}),
    ("log_search", {"pattern": "PMU", "lines": 50}),
    ("atk_gui_windows", {}),
    ("docs_list", {}),
    ("docs_read", {"name": "install", "max_chars": 2000}),
]


def _as_dict(result) -> dict:
    if getattr(result, "is_error", False):
        texts = [getattr(block, "text", str(block)) for block in (result.content or [])]
        raise RuntimeError("is_error: " + " | ".join(texts))
    chunks = []
    for block in result.content or []:
        text = getattr(block, "text", None)
        if text:
            chunks.append(text)
    raw = "\n".join(chunks).strip()
    if raw:
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            data = None
        else:
            if isinstance(data, dict) and "ok" not in data and isinstance(data.get("result"), dict):
                data = data["result"]
            if isinstance(data, dict):
                return data
    structured = getattr(result, "structured_content", None)
    if isinstance(structured, dict):
        if "ok" in structured:
            return structured
        inner = structured.get("result")
        if isinstance(inner, dict):
            return inner
    raise RuntimeError(f"无法解析结果: {raw[:400]!r}")


def _brief(name: str, data: dict) -> str:
    if name == "tooldirs_list":
        return f"dirs={len(data.get('dirs') or [])} candidates={len(data.get('candidates') or [])}"
    if name == "airoha_info":
        py = str(data.get("python") or "").split()[0]
        caps = data.get("capabilities") or {}
        return f"python={py} flash={'yes' if caps.get('flash') else 'no'} live={'yes' if caps.get('log') else 'no'}"
    if name == "serial_list":
        return (f"ports={data.get('count', len(data.get('ports') or []))} "
                f"candidates={len(data.get('candidates') or [])} "
                f"virtual={len(data.get('virtual') or [])}")
    if name == "docs_list":
        return f"docs={data.get('count', len(data.get('docs') or []))}"
    if name == "docs_read":
        return f"chars={data.get('chars')} truncated={data.get('truncated')}"
    if name in ("at_catalog", "raw_catalog", "toolkit_list"):
        return f"count={data.get('count', len(data.get('items') or []))}"
    if name == "race_parse":
        frames = data.get("frames") or []
        rid = frames[0].get("raceid") if frames else "-"
        return f"frames={len(frames)} raceid={rid}"
    if name == "race_build_at":
        return f"frames={len(data.get('frames') or [])}"
    if name == "device_check":
        line = (data.get("stdout") or "").splitlines()
        head = line[0] if line else ""
        return f"rc={data.get('returncode')} {head[:80]}"
    if name == "flash_status":
        return f"ready={data.get('ready')} running={data.get('running')}"
    if name == "log_status":
        return f"dir_ok={bool(data.get('dir'))} warn={data.get('warning')}"
    return "ok"


async def _amain() -> int:
    env = {key: value for key, value in os.environ.items() if isinstance(value, str)}
    params = StdioServerParameters(
        command=sys.executable,
        args=[str(SERVER)],
        cwd=str(ROOT),
        env=env,
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write, read_timeout_seconds=90) as session:
            await session.initialize()
            listed = await session.list_tools()
            tools = list(listed.tools)
            print(f"tools/list: {len(tools)}")
            names = [tool.name for tool in tools]
            if len(names) < 25:
                print("FAIL: tools/list < 25", file=sys.stderr)
                print(", ".join(names))
                return 1
            missing = [name for name, _args in CALLS if name not in names]
            if missing:
                print("FAIL: 缺少工具 " + ", ".join(missing), file=sys.stderr)
                return 1
            for name, arguments in CALLS:
                result = await session.call_tool(name, arguments)
                data = _as_dict(result)
                if not data.get("ok"):
                    print(f"FAIL {name}: {json.dumps(data, ensure_ascii=False)[:800]}", file=sys.stderr)
                    return 1
                print(f"[ok] {name} {_brief(name, data)}")
    print("SMOKE PASS")
    return 0


def main() -> int:
    try:
        return asyncio.run(_amain())
    except Exception as exc:  # noqa: BLE001
        print(f"FAIL: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
