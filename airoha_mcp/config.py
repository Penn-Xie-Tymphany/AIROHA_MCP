# -*- coding: utf-8 -*-
"""官方工具目录注册表。

代码里不写死任何具体版本路径。目录来自 config/tooldirs.json，
可用 AIROHA_TOOLDIRS 换注册表文件、用 AIROHA_ROOT 换扫描根。
"""
from __future__ import annotations

import copy
import json
import os
import sys
import threading
from pathlib import Path

from airoha_mcp import util

REGISTRY_VERSION = 1

DEFAULT_SETTINGS: dict = {
    "com": {
        "mode": "A",
        # 串口不写死：换一台机器 COM 号会变。由 install.py 探测后写入，
        # 或运行时用 serial_list（带 candidates/virtual 分类）查，再显式传给工具。
        "phys": None,
        "ctrl": None,
        "log_mirror": None,
        "baud": 3000000,
    },
    # 重启帧保持 null：板级语义不同。注意 055a0300111101 是 RACE_SYSTEM_PMUOFF_MODE
    # （关机，0x1111），不是重启；ATK 官方 ListRawCommand.xml 里 description=reboot 的是
    # 055a02001606（0x1606），可作为多数板子的推荐值，但仍需按板确认后再写入。
    "reboot_frame": None,
    "reboot_at": None,
    "flash": {
        "reboot_delay": 7.0,
        "wait": 1.0,
        "timeout_sec": 90,
    },
}

_COM_KEYS = ("mode", "phys", "ctrl", "log_mirror", "baud")
_FLASH_KEYS = ("reboot_delay", "wait", "timeout_sec")
_LOCK = threading.Lock()


class ConfigError(Exception):
    """注册表损坏或参数不合法。由 MCP 工具转成 ok=false。"""


def workspace_root() -> Path:
    return Path(__file__).resolve().parents[1]


def registry_path() -> Path:
    override = util.which_env("AIROHA_TOOLDIRS")
    if override:
        return Path(override)
    return workspace_root() / "config" / "tooldirs.json"


def norm_path(path: str | Path) -> str:
    return os.path.normcase(os.path.abspath(os.path.normpath(str(path))))


def display_path(path: str | Path) -> str:
    return os.path.abspath(os.path.normpath(str(path)))


def _empty_registry() -> dict:
    return {
        "version": REGISTRY_VERSION,
        "roots": [],
        "dirs": [],
        "active": {},
        "settings": copy.deepcopy(DEFAULT_SETTINGS),
    }


def _merge_settings(raw: object) -> dict:
    settings = copy.deepcopy(DEFAULT_SETTINGS)
    if not isinstance(raw, dict):
        return settings
    com = raw.get("com")
    if isinstance(com, dict):
        settings["com"].update(com)
    flash = raw.get("flash")
    if isinstance(flash, dict):
        settings["flash"].update(flash)
    if "reboot_frame" in raw:
        settings["reboot_frame"] = raw.get("reboot_frame")
    if "reboot_at" in raw:
        settings["reboot_at"] = raw.get("reboot_at")
    return settings


def _load_unlocked() -> dict:
    path = registry_path()
    if not path.is_file():
        data = _empty_registry()
        data["_missing"] = True
        return data
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ConfigError(f"注册表不是合法 JSON: {path} ({exc})") from exc
    if not isinstance(raw, dict):
        raise ConfigError(f"注册表根节点必须是对象: {path}")
    data = _empty_registry()
    roots = raw.get("roots") or []
    if not isinstance(roots, list):
        raise ConfigError("roots 必须是数组")
    data["roots"] = [str(item) for item in roots]
    dirs = raw.get("dirs") or []
    if not isinstance(dirs, list):
        raise ConfigError("dirs 必须是数组")
    cleaned = []
    for item in dirs:
        if not isinstance(item, dict) or not item.get("path"):
            continue
        cleaned.append({
            "path": display_path(item["path"]),
            "type": item.get("type") or "",
            "alias": item.get("alias") or "",
            "enabled": bool(item.get("enabled", True)),
        })
    data["dirs"] = cleaned
    active = raw.get("active") or {}
    if not isinstance(active, dict):
        active = {}
    data["active"] = {str(k): display_path(v) for k, v in active.items() if v}
    data["settings"] = _merge_settings(raw.get("settings"))
    data["version"] = raw.get("version") or REGISTRY_VERSION
    return data


def _save_unlocked(data: dict) -> None:
    path = registry_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": REGISTRY_VERSION,
        "roots": list(data.get("roots") or []),
        "dirs": [
            {
                "path": item["path"],
                "type": item.get("type") or "",
                "alias": item.get("alias") or "",
                "enabled": bool(item.get("enabled", True)),
            }
            for item in data.get("dirs") or []
        ],
        "active": dict(data.get("active") or {}),
        "settings": data.get("settings") or copy.deepcopy(DEFAULT_SETTINGS),
    }
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def load() -> dict:
    with _LOCK:
        return _load_unlocked()


def get_settings() -> dict:
    return copy.deepcopy(load().get("settings") or DEFAULT_SETTINGS)


def scan_roots(data: dict | None = None) -> list[str]:
    """AIROHA_ROOT 覆盖注册表里的 roots。多个根用 os.pathsep（Windows 上是分号）分隔。"""
    env = util.which_env("AIROHA_ROOT")
    if env:
        return [display_path(part) for part in env.split(os.pathsep) if part.strip()]
    data = data if data is not None else load()
    return [display_path(part) for part in (data.get("roots") or [])]


def suggest_alias(path: str, kind: str) -> str:
    """从目录名里抽版本号做别名，不把具体版本写进源码。"""
    import re
    name = Path(path).name
    match = re.search(r"(\d+\.\d+\.\d+(?:\.\d+)?)", name)
    if match:
        return f"{kind}-{match.group(1)}"
    return f"{kind}-{name}"


def inspect_dir(path: str | Path) -> dict | None:
    """识别一个目录是 flash 还是 atk，并给出能力。

    识别规则：
    - 含 AIROHA_Flash_Tool.exe → flash
    - 含 Airoha.Tool.Kit.exe 或 Airoha.Console.exe → atk
    - 子目录 ai_live_log/airoha_inject.exe 存在 → 该目录具备 live_log（log/race/bridge）
    两者都不是则返回 None（单纯的 ai_live_log 子目录不会单独注册）。
    """
    folder = Path(path)
    try:
        if not folder.is_dir():
            return None
    except OSError:
        return None
    flash_exe = (folder / "AIROHA_Flash_Tool.exe").is_file()
    toolkit_exe = (folder / "Airoha.Tool.Kit.exe").is_file()
    console_exe = (folder / "Airoha.Console.exe").is_file()
    live = (folder / "ai_live_log" / "airoha_inject.exe").is_file()
    if flash_exe and not (toolkit_exe or console_exe):
        kind = "flash"
    elif toolkit_exe or console_exe:
        kind = "atk"
    elif flash_exe:
        kind = "flash"
    else:
        return None
    caps: list[str] = []
    if kind == "flash":
        caps.append("flash")
    if console_exe:
        caps.append("console")
    if toolkit_exe:
        caps.append("toolkit")
    if live:
        caps.extend(["log", "race", "bridge"])
    return {
        "type": kind,
        "capabilities": caps,
        "markers": {
            "flash_exe": flash_exe,
            "toolkit_exe": toolkit_exe,
            "console_exe": console_exe,
            "live_log": live,
        },
    }


def _find_entry(data: dict, path: str) -> dict | None:
    key = norm_path(path)
    for item in data.get("dirs") or []:
        try:
            if norm_path(item["path"]) == key:
                return item
        except OSError:
            continue
    return None


def resolve_active(data: dict | None = None) -> dict:
    """每个 type 的实际使用目录：优先 active 且 enabled 且存在，否则退到同 type 的第一个可用项。"""
    data = data if data is not None else load()
    active = data.get("active") or {}
    resolved: dict[str, str | None] = {"atk": None, "flash": None}
    for kind in ("atk", "flash"):
        wanted = active.get(kind)
        entry = _find_entry(data, wanted) if wanted else None
        if entry and entry.get("enabled", True) and Path(entry["path"]).is_dir():
            resolved[kind] = entry["path"]
            continue
        for item in data.get("dirs") or []:
            if item.get("type") != kind or not item.get("enabled", True):
                continue
            if Path(item["path"]).is_dir():
                resolved[kind] = item["path"]
                break
    return resolved


def live_log_dir(data: dict | None = None) -> str | None:
    """log/race/bridge 指向含 ai_live_log/airoha_inject.exe 的目录。

    先看当前 atk；没有则在已启用目录里找第一个带 ai_live_log 的。
    """
    data = data if data is not None else load()
    resolved = resolve_active(data)
    ordered: list[str] = []
    if resolved.get("atk"):
        ordered.append(resolved["atk"])
    for item in data.get("dirs") or []:
        if item.get("enabled", True):
            ordered.append(item["path"])
    seen = set()
    for folder in ordered:
        key = norm_path(folder)
        if key in seen:
            continue
        seen.add(key)
        live = Path(folder) / "ai_live_log" / "airoha_inject.exe"
        if live.is_file():
            return str(live.parent)
    return None


def flash_dir(data: dict | None = None) -> str | None:
    data = data if data is not None else load()
    return resolve_active(data).get("flash")


def atk_dir(data: dict | None = None) -> str | None:
    data = data if data is not None else load()
    return resolve_active(data).get("atk")


def require_dir(kind: str) -> tuple[Path | None, dict | None]:
    data = load()
    if kind == "flash":
        found = flash_dir(data)
        label = "flash"
    elif kind == "atk":
        found = atk_dir(data)
        label = "atk"
    elif kind == "live":
        found = live_log_dir(data)
        label = "ai_live_log"
    else:
        return None, {"ok": False, "error": f"未知目录类型: {kind}"}
    if not found:
        return None, {
            "ok": False,
            "error": f"没有可用的 {label} 目录。请用 tooldirs_add / tooldirs_use 注册并激活。",
        }
    path = Path(found)
    if not path.is_dir():
        return None, {"ok": False, "error": f"{label} 目录不存在: {found}"}
    return path, None


def _scan_candidates(data: dict) -> tuple[list[dict], list[str]]:
    registered = set()
    for item in data.get("dirs") or []:
        try:
            registered.add(norm_path(item["path"]))
        except OSError:
            continue
    found: list[dict] = []
    warnings: list[str] = []
    seen = set()
    for root in scan_roots(data):
        root_path = Path(root)
        if not root_path.is_dir():
            warnings.append(f"扫描根不存在: {root}")
            continue
        probe = [root_path]
        try:
            probe.extend(child for child in root_path.iterdir() if child.is_dir())
        except OSError as exc:
            warnings.append(f"无法列出 {root}: {exc}")
        for folder in probe:
            try:
                key = norm_path(folder)
            except OSError:
                continue
            if key in seen or key in registered:
                continue
            info = inspect_dir(folder)
            if not info:
                continue
            seen.add(key)
            found.append({
                "path": display_path(folder),
                "type": info["type"],
                "alias": suggest_alias(str(folder), info["type"]),
                "capabilities": info["capabilities"],
                "markers": info["markers"],
            })
    return found, warnings


def tooldirs_list() -> dict:
    """已注册目录、能力、激活状态，以及扫描根下尚未注册的候选。"""
    try:
        data = load()
    except ConfigError as exc:
        return {"ok": False, "error": str(exc)}
    active_map = data.get("active") or {}
    dirs = []
    for item in data.get("dirs") or []:
        info = inspect_dir(item["path"])
        kind = item.get("type") or (info["type"] if info else "")
        is_active = bool(kind) and norm_path(item["path"]) == norm_path(active_map.get(kind, "") or "\0")
        dirs.append({
            "path": item["path"],
            "type": kind,
            "alias": item.get("alias") or "",
            "enabled": bool(item.get("enabled", True)),
            "exists": Path(item["path"]).is_dir(),
            "active": is_active,
            "capabilities": (info["capabilities"] if info else []),
            "markers": (info or {}).get("markers") or {},
        })
    candidates, warnings = _scan_candidates(data)
    if data.get("_missing"):
        warnings.append(f"注册表文件不存在: {registry_path()}")
    return {
        "ok": True,
        "registry": str(registry_path()),
        "roots": list(data.get("roots") or []),
        "scan_roots": scan_roots(data),
        "dirs": dirs,
        "active": dict(active_map),
        "resolved": resolve_active(data),
        "candidates": candidates,
        "warnings": warnings,
    }


def tooldirs_add(path: str, type: str | None = None, alias: str | None = None,
                 activate: bool = False, enabled: bool | None = None) -> dict:
    """添加或更新一个官方工具目录。type 可省略（自动探测）。

    已存在的路径会就地更新（用来启用/禁用或改别名），不会插成重复项。
    activate=true 时把它设为该 type 的激活目录，并强制 enabled=true。
    """
    if not path or not str(path).strip():
        return {"ok": False, "error": "path 不能为空"}
    folder = Path(path)
    if not folder.is_dir():
        return {"ok": False, "error": f"目录不存在: {path}"}
    detected = inspect_dir(folder)
    kind = (type or "").strip().lower() or None
    if kind is not None and kind not in ("atk", "flash"):
        return {"ok": False, "error": "type 只能是 atk 或 flash"}
    if kind is None:
        if not detected:
            return {
                "ok": False,
                "error": "无法识别该目录（需要 AIROHA_Flash_Tool.exe，或 Airoha.Tool.Kit.exe / Airoha.Console.exe）。"
                         "也可以显式传入 type。",
            }
        kind = detected["type"]
    elif detected and detected["type"] != kind:
        return {
            "ok": False,
            "error": f"指定 type={kind} 与自动探测结果 {detected['type']} 不一致",
        }
    shown = display_path(folder)
    alias_text = (alias or "").strip() or suggest_alias(shown, kind)

    def mutate(data: dict) -> tuple[dict, bool]:
        entry = _find_entry(data, shown)
        created = entry is None
        if entry is None:
            entry = {
                "path": shown,
                "type": kind,
                "alias": alias_text,
                "enabled": True if enabled is None else bool(enabled),
            }
            data.setdefault("dirs", []).append(entry)
        else:
            entry["type"] = kind
            if alias is not None or not entry.get("alias"):
                entry["alias"] = alias_text
            if enabled is not None:
                entry["enabled"] = bool(enabled)
        if activate:
            entry["enabled"] = True
            data.setdefault("active", {})[kind] = entry["path"]
        elif enabled is False:
            active = data.setdefault("active", {})
            current = active.get(kind)
            if current and norm_path(current) == norm_path(entry["path"]):
                active.pop(kind, None)
        return {"ok": True, "created": created, "entry": dict(entry),
                "active": dict(data.get("active") or {})}, True

    try:
        return _mutate(mutate)
    except ConfigError as exc:
        return {"ok": False, "error": str(exc)}


def tooldirs_remove(path: str) -> dict:
    """从注册表移除目录。若它正是激活项，则改指向同 type 的下一个已启用目录（没有则为空）。"""
    if not path or not str(path).strip():
        return {"ok": False, "error": "path 不能为空"}

    def mutate(data: dict) -> tuple[dict, bool]:
        entry = _find_entry(data, path)
        if entry is None:
            return {"ok": False, "error": f"未注册: {path}"}, False
        kind = entry.get("type")
        data["dirs"] = [item for item in data["dirs"] if item is not entry]
        active = data.setdefault("active", {})
        if kind and active.get(kind) and norm_path(active[kind]) == norm_path(entry["path"]):
            replacement = None
            for item in data["dirs"]:
                if item.get("type") == kind and item.get("enabled", True) and Path(item["path"]).is_dir():
                    replacement = item["path"]
                    break
            if replacement:
                active[kind] = replacement
            else:
                active.pop(kind, None)
        return {
            "ok": True,
            "removed": entry["path"],
            "active": dict(active),
        }, True

    try:
        return _mutate(mutate)
    except ConfigError as exc:
        return {"ok": False, "error": str(exc)}


def tooldirs_use(path: str) -> dict:
    """把已注册目录设为它所属 type 的激活目录，并启用它。"""
    if not path or not str(path).strip():
        return {"ok": False, "error": "path 不能为空"}

    def mutate(data: dict) -> tuple[dict, bool]:
        entry = _find_entry(data, path)
        if entry is None:
            return {"ok": False, "error": f"未注册，请先 tooldirs_add: {path}"}, False
        kind = entry.get("type")
        if kind not in ("atk", "flash"):
            return {"ok": False, "error": f"目录 type 无效: {kind!r}"}, False
        entry["enabled"] = True
        data.setdefault("active", {})[kind] = entry["path"]
        return {"ok": True, "type": kind, "path": entry["path"],
                "active": dict(data.get("active") or {})}, True

    try:
        return _mutate(mutate)
    except ConfigError as exc:
        return {"ok": False, "error": str(exc)}


def _coerce_value(value):
    """MCP 客户端有时把对象收成 JSON 字符串，这里解开一层。"""
    if isinstance(value, str):
        text = value.strip()
        if text in ("", "null"):
            return None if text == "null" else value
        if text[:1] in "[{":
            try:
                return json.loads(text)
            except json.JSONDecodeError:
                return value
    return value


def tooldirs_update_settings(section: str, value) -> dict:
    """修改 settings 的一节，返回更新后的全部 settings。

    section:
      com            对象，按键合并（mode/phys/ctrl/log_mirror/baud）
      flash          对象，按键合并（reboot_delay/wait/timeout_sec）
      reboot_frame   字符串或 null。null 表示烧录时不发重启帧
      reboot_at      字符串或 null
    """
    value = _coerce_value(value)
    section = (section or "").strip()

    def mutate(data: dict) -> tuple[dict, bool]:
        settings = data.setdefault("settings", copy.deepcopy(DEFAULT_SETTINGS))
        settings["com"] = dict(settings.get("com") or {})
        settings["flash"] = dict(settings.get("flash") or {})
        # 写回前与旧值对比：内容没变就不落盘，避免 90 被规范化成 90.0 之类的无意义改动。
        old = copy.deepcopy(settings)
        if section == "com":
            if not isinstance(value, dict):
                return {"ok": False, "error": "com 的 value 必须是对象"}, False
            unknown = [key for key in value if key not in _COM_KEYS]
            if unknown:
                return {"ok": False, "error": f"com 不认识的字段: {unknown}"}, False
            if "mode" in value and str(value["mode"]).upper() not in ("A", "B"):
                return {"ok": False, "error": "com.mode 只能是 A 或 B"}, False
            if "baud" in value:
                try:
                    value["baud"] = int(value["baud"])
                except (TypeError, ValueError):
                    return {"ok": False, "error": "com.baud 必须是整数"}, False
            if "mode" in value:
                value["mode"] = str(value["mode"]).upper()
            settings["com"].update(value)
        elif section == "flash":
            if not isinstance(value, dict):
                return {"ok": False, "error": "flash 的 value 必须是对象"}, False
            unknown = [key for key in value if key not in _FLASH_KEYS]
            if unknown:
                return {"ok": False, "error": f"flash 不认识的字段: {unknown}"}, False
            for key in ("reboot_delay", "wait", "timeout_sec"):
                if key in value and value[key] is not None:
                    try:
                        num = float(value[key])
                    except (TypeError, ValueError):
                        return {"ok": False, "error": f"flash.{key} 必须是数字"}, False
                    # 整数保持整数：90 不要被改写成 90.0。
                    value[key] = int(num) if num.is_integer() else num
            settings["flash"].update(value)
        elif section in ("reboot_frame", "reboot_at"):
            if value is not None and not isinstance(value, str):
                return {"ok": False, "error": f"{section} 必须是字符串或 null"}, False
            settings[section] = value.strip() if isinstance(value, str) and value.strip() else None
        else:
            return {
                "ok": False,
                "error": "section 只能是 com / flash / reboot_frame / reboot_at",
            }, False
        changed = settings != old
        return {"ok": True, "settings": copy.deepcopy(settings),
                "unchanged": not changed}, changed

    try:
        return _mutate(mutate)
    except ConfigError as exc:
        return {"ok": False, "error": str(exc)}


def _mutate(mutator) -> dict:
    with _LOCK:
        data = _load_unlocked()
        result, changed = mutator(data)
        if changed and result.get("ok"):
            _save_unlocked(data)
        return result


def resolve_com(explicit: str | None = None) -> tuple[str, str, dict]:
    """返回 (端口, 模式, com 设置)。模式 A 用 phys，模式 B 用 ctrl。"""
    com = get_settings().get("com") or {}
    mode = str(com.get("mode") or "A").upper()
    if explicit and str(explicit).strip():
        return str(explicit).strip(), mode, com
    port = com.get("ctrl") if mode == "B" else com.get("phys")
    return str(port or "").strip(), mode, com


def com_missing(detail: str = "") -> dict:
    """串口无法确定时的统一返回。

    这类信息机器猜不出来（哪个物理口接的是设备，只有用户知道），
    所以返回值里显式带 needs_user_input，提示调用方去问用户，
    而不是自己反复探测或随便挑一个口试。
    """
    return {
        "ok": False,
        "error": (detail + " " if detail else "") + "串口没配置，无法自动确定是哪一个。",
        "needs_user_input": True,
        "ask_user": (
            "本机串口无法自动判定哪个接的是设备。请把候选列表给用户，"
            "让用户指定物理口（phys），再用 "
            "tooldirs_update_settings('com', {'phys': 'COMx'}) 写入。"
        ),
        "how_to": [
            "serial_list() 拿候选：candidates=真实 USB 口，virtual=虚拟口（com0com 等，已排除）",
            "把 candidates 列给用户，问用户设备接的是哪个口",
            "tooldirs_update_settings('com', {'phys': 'COMx'}) 落盘，或调用时直接传 com='COMx'",
        ],
    }


def com_hint() -> str:
    """串口没配时的提示。"""
    return (
        "还没配串口。先调 serial_list 查本机端口（它会把 candidates / virtual 分好），"
        "再用 tooldirs_update_settings('com', {'phys': 'COMx'}) 写入，"
        "或在调用时直接传 port='COMx'。"
    )


def capability_paths() -> dict:
    data = load()
    atk = atk_dir(data)
    flash = flash_dir(data)
    live = live_log_dir(data)
    return {
        "flash": flash,
        "console": atk,
        "toolkit": atk,
        "log": live,
        "race": live,
        "bridge": live,
    }


def _exists(path: str | None, name: str) -> dict:
    if not path:
        return {"path": None, "exists": False}
    full = str(Path(path) / name)
    return {"path": full, "exists": Path(full).is_file()}


def airoha_info() -> dict:
    """运行环境、注册表摘要、各能力指向的目录、外部工具是否存在。"""
    try:
        data = load()
    except ConfigError as exc:
        return {"ok": False, "error": str(exc)}
    paths = capability_paths()
    live = paths.get("log")
    atk = paths.get("toolkit")
    flash = paths.get("flash")
    tools = {
        "AIROHA_Flash_Tool.exe": _exists(flash, "AIROHA_Flash_Tool.exe"),
        "auto_flash.ps1": _exists(flash, "auto_flash.ps1"),
        "Config.ini": _exists(flash, "Config.ini"),
        "Airoha.Console.exe": _exists(atk, "Airoha.Console.exe"),
        "Airoha.Tool.Kit.exe": _exists(atk, "Airoha.Tool.Kit.exe"),
        "entrance_description.xml": _exists(atk, "entrance_description.xml"),
        "ListAtCommand.xml": _exists(atk, "ListAtCommand.xml"),
        "ListRawCommand.xml": _exists(atk, "ListRawCommand.xml"),
        "logging.ini": _exists(atk, "logging.ini"),
        "airoha_inject.exe": _exists(live, "airoha_inject.exe"),
        "race_check.exe": _exists(live, "race_check.exe"),
        "serial_bridge.exe": _exists(live, "serial_bridge.exe"),
        "send_reliable_com.ps1": _exists(live, "send_reliable_com.ps1"),
        "start_bridge_final.ps1": _exists(live, "start_bridge_final.ps1"),
        "stop_bridge.ps1": _exists(live, "stop_bridge.ps1"),
        "start_ai_live.bat": _exists(live, "start_ai_live.bat"),
    }
    return {
        "ok": True,
        "python": sys.version,
        "platform": sys.platform,
        "workspace": str(workspace_root()),
        "registry": str(registry_path()),
        "roots": list(data.get("roots") or []),
        "scan_roots": scan_roots(data),
        "dir_count": len(data.get("dirs") or []),
        "active": dict(data.get("active") or {}),
        "resolved": resolve_active(data),
        "capabilities": paths,
        "settings": data.get("settings"),
        "tools": tools,
    }
