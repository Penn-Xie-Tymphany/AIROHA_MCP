# -*- coding: utf-8 -*-
"""把仓库里的文档暴露给 MCP 客户端。

README 只留最短的安装说明，细节都放在 docs/ 里；
Agent 需要的时候调 docs_list / docs_read 现拉，不用人肉贴文档。
"""
from __future__ import annotations

from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_DOC_DIRS = (_ROOT, _ROOT / "docs")

# 一句话说明：让 Agent 只看列表就知道该拉哪篇
_SUMMARY = {
    "readme": "安装、更新、客户端配置（最短路径）",
    "mcp_tools": "全部 MCP 工具的参数 / 返回 / 示例",
    "install": "前置条件、平台支持、install.py 参数、WSL 细节",
    "sdk_loop": "编译 → 同步 → 烧录 → 抓日志的完整闭环",
    "tooldirs": "官方工具目录注册表、串口模式、重启帧配置",
    "register": "各 MCP 客户端（Cursor / Claude / WSL）的配置写法",
    "atk_gui_automation": "UIA 自动化：控件表 + 踩过的坑",
    "atk_silent_and_direct_api": "静默方案 + btapi 直连调研结论",
}

_ALIASES = {
    "readme": "README.md",
    "mcp_tools": "docs/MCP_TOOLS.md",
    "install": "docs/INSTALL.md",
    "sdk_loop": "docs/SDK_LOOP.md",
    "tooldirs": "docs/TOOLDIRS.md",
    "register": "docs/REGISTER.md",
    "atk_gui_automation": "docs/ATK_GUI_AUTOMATION.md",
    "atk_silent_and_direct_api": "docs/ATK_SILENT_AND_DIRECT_API.md",
}


def _title(path: Path) -> str:
    try:
        with path.open(encoding="utf-8") as fh:
            for _ in range(20):
                line = fh.readline()
                if not line:
                    break
                if line.startswith("# "):
                    return line[2:].strip()
    except OSError:
        pass
    return path.stem


def _rel(path: Path) -> str:
    return path.relative_to(_ROOT).as_posix()


def list_docs() -> dict:
    """列出仓库内可读文档。"""
    items = []
    for folder in _DOC_DIRS:
        if not folder.is_dir():
            continue
        for path in sorted(folder.glob("*.md")):
            rel = _rel(path)
            key = path.stem.lower()
            try:
                size = path.stat().st_size
            except OSError:
                size = 0
            items.append({
                "name": key,
                "path": rel,
                "title": _title(path),
                "summary": _SUMMARY.get(key, ""),
                "bytes": size,
            })
    return {"ok": True, "count": len(items), "docs": items,
            "hint": "docs_read(name='mcp_tools') 取全文；name 也可直接给 path。"}


def _resolve(name: str) -> Path | None:
    raw = (name or "").strip().replace("\\", "/")
    if not raw:
        return None
    key = raw.lower()
    if key.endswith(".md"):
        key = key[:-3]
    key = key.replace("docs/", "")
    if key in _ALIASES:
        candidate = _ROOT / _ALIASES[key]
    else:
        candidate = None
        for folder in _DOC_DIRS:
            for path in folder.glob("*.md"):
                if path.stem.lower() == key:
                    candidate = path
                    break
            if candidate:
                break
    if candidate is None:
        return None
    try:
        candidate = candidate.resolve()
        candidate.relative_to(_ROOT.resolve())
    except (OSError, ValueError):
        return None
    return candidate if candidate.is_file() else None


def read_doc(name: str, max_chars: int = 60000) -> dict:
    """按名字取一篇文档的 markdown 全文。"""
    path = _resolve(name)
    if path is None:
        return {"ok": False, "error": f"没找到文档 {name!r}，先用 docs_list 看有哪些",
                "available": sorted(_ALIASES)}
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return {"ok": False, "error": f"读取失败: {exc}"}
    try:
        limit = max(1000, int(max_chars))
    except (TypeError, ValueError):
        limit = 60000
    truncated = len(text) > limit
    return {
        "ok": True,
        "name": path.stem.lower(),
        "path": _rel(path),
        "title": _title(path),
        "chars": len(text),
        "truncated": truncated,
        "content": text[:limit],
    }
