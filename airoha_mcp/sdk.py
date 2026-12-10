# -*- coding: utf-8 -*-
"""AIROHA SDK 项目：识别、产物发现、向 ATK / Flash Tool 交付。

闭环链路（实测确认）：

    SDK 编译产物                          官方工具期望位置
    out/<profile>/debug/mcu_log_str.bin   -> ATK logging.ini  msgid_logbin0_history0
    out/<profile>/debug/dsp0_log_str.bin  -> ATK logging.ini  msgid_logbin1_history0
    out/<profile>/download/flash_download.cfg -> Flash Tool Config.ini  cfg_path

所以"编译完 -> 烧录 + 抓日志"只需要把这三条路径指过去，本模块就干这件事。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import time
from pathlib import Path

from airoha_mcp import config, util

# 项目特征：有 build.sh + out/，且至少有一个源码目录
PROJECT_DIRS = ("mcu", "common", "dsp")
PROJECT_FILES = ("build.sh",)


def detect_wsl_distro() -> str:
    """探测当前 WSL 发行版名（给 UNC 路径用）。"""
    name = os.environ.get("WSL_DISTRO_NAME")
    if name:
        return name
    try:
        raw = Path("/proc/version").read_text(encoding="utf-8", errors="ignore").lower()
        if "microsoft" in raw:
            base = Path("//wsl.localhost")
            if base.is_dir():
                for child in base.iterdir():
                    if child.is_dir():
                        return child.name
    except OSError:
        pass
    return "Ubuntu-24.04"


def _is_linux() -> bool:
    return os.name != "nt"


_DRIVE_RE = re.compile(r"^([A-Za-z]):[/\\](.*)$")
_UNC_WSL_RE = re.compile(r"^//wsl[.$]/[^/]+(/.*)$")


def normalize_path(path: str | Path | None) -> Path | None:
    r"""把路径规范成**当前 Python 能实际打开**的形式。

    读文件必须用这个：WSL 里的 Python 打不开 //wsl.localhost/...，
    Windows 里的 Python 打不开 /home/...。按运行平台分别处理：

    Windows Python:
      /mnt/d/work/x   -> D:/work/x
      /home/u/proj    -> //wsl.localhost/<distro>/home/u/proj
    Linux/WSL Python:
      D:/work/x       -> /mnt/d/work/x
      //wsl.localhost/<d>/home/u/proj -> /home/u/proj
      /home/u/proj    -> 原样
    """
    if path is None:
        return None
    s = str(path).strip().strip('"')
    if not s:
        return None

    if _is_linux():
        m = _DRIVE_RE.match(s)
        if m:
            return Path("/mnt/" + m.group(1).lower() + "/" + m.group(2).replace("\\", "/"))
        m = _UNC_WSL_RE.match(s)
        if m:
            return Path(m.group(1))
        return Path(s)

    # Windows Python
    if s.startswith("/mnt/") and len(s) > 6 and s[5].isalpha() and s[6] in "/\\":
        return Path(s[5].upper() + ":" + s[6:].replace("\\", "/"))
    if s.startswith("/") and not s.startswith("//"):
        return Path("//wsl.localhost/" + detect_wsl_distro() + s)
    return Path(s)


def as_windows_path(path: str | Path | None) -> str | None:
    r"""把路径转成**Windows 工具能读**的形式（写进 ATK/Flash 的 INI 时用）。

    不管当前 Python 跑在哪，都返回 Windows 可识别的路径：
      /mnt/d/work/x   -> D:\work\x
      /home/u/proj    -> \\wsl.localhost\<distro>\home\u\proj
      D:/work/x       -> D:\work\x
    """
    if path is None:
        return None
    s = str(path).strip().strip('"')
    if not s:
        return None

    m = _DRIVE_RE.match(s)
    if m:
        return m.group(1).upper() + ":\\" + m.group(2).replace("/", "\\")
    m = re.match(r"^/mnt/([A-Za-z])/(.*)$", s)
    if m:
        return m.group(1).upper() + ":\\" + m.group(2).replace("/", "\\")
    if s.startswith("//wsl.localhost/") or s.startswith("//wsl$/"):
        return s.replace("/", "\\")
    if s.startswith("/"):
        return "\\\\wsl.localhost\\" + detect_wsl_distro() + s.replace("/", "\\")
    return s.replace("/", "\\")


def detect_project(path: str | Path | None = None) -> dict:
    """判断某个目录是不是 AIROHA SDK 项目。

    判据（满足 2 条以上）：
      - 有 build.sh
      - 有 out/ 目录
      - 有 mcu/ 或 common/ 或 dsp/ 目录
      - 有 157x_usage_function 之类的说明文件
    """
    root = normalize_path(path) or Path.cwd()
    if not root.is_dir():
        return {"ok": False, "error": f"目录不存在: {root}", "is_project": False}

    hits: list[str] = []
    if (root / "out").is_dir():
        hits.append("out/")
    for name in PROJECT_FILES:
        if (root / name).is_file():
            hits.append(name)
    for name in PROJECT_DIRS:
        if (root / name).is_dir():
            hits.append(f"{name}/")
    try:
        for child in root.iterdir():
            if child.is_file() and re.match(r"^\d{3,4}x?_usage", child.name, re.IGNORECASE):
                hits.append(child.name)
                break
    except OSError:
        pass

    is_project = len(hits) >= 2
    return {
        "ok": True,
        "is_project": is_project,
        "root": str(root),
        "evidence": hits,
        "error": None if is_project else "不像 AIROHA SDK 项目（缺 build.sh / out/ / mcu 等特征）",
    }


def find_artifacts(project: str | Path) -> dict:
    """在项目里找编译产物：msgid bin 与烧录配置。

    out/ 下可能有多个 profile（如 ppac/irx_compact），取最近修改的那一组。
    """
    root = normalize_path(project) or Path(project)
    out = root / "out"
    if not out.is_dir():
        return {"ok": False, "error": f"没有 out/ 目录: {out}"}

    # 收集所有 debug/mcu_log_str.bin
    candidates: list[dict] = []
    for mcu_bin in out.rglob("mcu_log_str.bin"):
        debug_dir = mcu_bin.parent
        dsp_bin = debug_dir / "dsp0_log_str.bin"
        download_dir = debug_dir.parent / "download"
        cfg = download_dir / "flash_download.cfg"
        try:
            mtime = mcu_bin.stat().st_mtime
        except OSError:
            continue
        candidates.append({
            "debug_dir": str(debug_dir),
            "mcu_log_bin": str(mcu_bin),
            "dsp_log_bin": str(dsp_bin) if dsp_bin.is_file() else None,
            "download_dir": str(download_dir) if download_dir.is_dir() else None,
            "flash_cfg": str(cfg) if cfg.is_file() else None,
            "mtime": mtime,
        })

    if not candidates:
        return {
            "ok": False,
            "error": f"{out} 下没找到 mcu_log_str.bin，请先编译",
            "hint": "产物通常在 out/<profile>/debug/ 下",
        }

    candidates.sort(key=lambda x: x["mtime"], reverse=True)
    best = candidates[0]
    return {
        "ok": True,
        "project": str(root),
        "artifacts": best,
        "all_profiles": [c["debug_dir"] for c in candidates],
        "count": len(candidates),
    }


# ---------------------------------------------------------------- 写入工具配置


def _replace_ini_value(path: Path, keys: dict[str, str], encoding: str = "utf-8") -> dict:
    """按行替换 ini 里的 key=value，保留注释、顺序和其它内容。

    configparser 会丢注释、改大小写，所以这里手写行替换。
    """
    if not path.is_file():
        return {"ok": False, "error": f"文件不存在: {path}"}
    try:
        text = path.read_text(encoding=encoding)
    except UnicodeDecodeError:
        try:
            text = path.read_text(encoding=encoding + "-sig")
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"读取失败: {exc}"}

    lines = text.splitlines(keepends=True)
    pending = dict(keys)
    changed: list[str] = []
    for i, line in enumerate(lines):
        stripped = line.strip()
        for key in list(pending):
            if stripped.startswith(f"{key}="):
                old_value = stripped[len(key) + 1:]
                value = pending.pop(key)
                # 跟随原文件的分隔符风格，避免"内容等价但字符串不同"导致每次都被判为改动
                if "/" in old_value and "\\" not in old_value:
                    value = str(value).replace("\\", "/")
                elif "\\" in old_value and "/" not in old_value:
                    value = str(value).replace("/", "\\")
                new_line = f"{key}={value}"
                # 保留原换行符
                if line.endswith("\r\n"):
                    new_line += "\r\n"
                elif line.endswith("\n"):
                    new_line += "\n"
                if lines[i] != new_line:
                    lines[i] = new_line
                    changed.append(key)
                break

    if pending:
        return {"ok": False, "error": f"文件里没有这些键: {list(pending)}", "changed": changed}

    if changed:
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text("".join(lines), encoding=encoding)
        tmp.replace(path)
    return {"ok": True, "path": str(path), "changed": changed}


def sync_msgid_bins(mcu_bin: str | None = None, dsp_bin: str | None = None) -> dict:
    """把 msgid bin 写进 ATK 的 logging.ini，让日志能被解码成明文。"""
    atk, err = config.require_dir("atk")
    if err:
        return err
    ini = atk / "logging.ini"
    if not ini.is_file():
        return {"ok": False, "error": f"找不到 {ini}"}

    updates: dict[str, str] = {}
    if mcu_bin:
        src = normalize_path(mcu_bin)
        if src is None or not src.is_file():
            return {"ok": False, "error": f"mcu bin 不存在: {mcu_bin}"}
        # 写进 INI 的必须是 Windows 工具能读的形式（不是 /mnt/... 或 /home/...）
        updates["msgid_logbin0_history0"] = as_windows_path(src)
    if dsp_bin:
        src = normalize_path(dsp_bin)
        if src is None or not src.is_file():
            return {"ok": False, "error": f"dsp bin 不存在: {dsp_bin}"}
        updates["msgid_logbin1_history0"] = as_windows_path(src)
    if not updates:
        return {"ok": False, "error": "至少给一个 bin 路径"}

    # 确保加载开关是开的
    updates["enable_load_msgid_log_bin"] = "true"
    result = _replace_ini_value(ini, updates)
    if not result.get("ok"):
        return result
    return {
        "ok": True,
        "logging_ini": str(ini),
        "applied": updates,
        "changed": result.get("changed"),
        "note": "下次打开 Logging Tool 生效；已在运行的需要重开。",
    }


def sync_flash_cfg(cfg_path: str | None = None) -> dict:
    """把烧录配置写进 Flash Tool 的 Config.ini。"""
    flash, err = config.require_dir("flash")
    if err:
        return err
    ini = flash / "Config.ini"
    if not ini.is_file():
        return {"ok": False, "error": f"找不到 {ini}"}
    if not cfg_path:
        return {"ok": False, "error": "cfg_path 不能为空"}
    src = normalize_path(cfg_path)
    if src is None or not src.is_file():
        return {"ok": False, "error": f"烧录配置不存在: {cfg_path}"}
    win_path = as_windows_path(src)
    result = _replace_ini_value(ini, {"cfg_path": win_path})
    if not result.get("ok"):
        return result
    return {"ok": True, "config_ini": str(ini), "cfg_path": win_path,
            "changed": result.get("changed")}


def _sync_root(sync_dir: str | Path | None) -> tuple[Path | None, dict | None]:
    """确定同步目录：默认 <ATK>/_mcp_sync。"""
    if sync_dir:
        target = normalize_path(sync_dir)
        if target is None:
            return None, {"ok": False, "error": f"同步目录无效: {sync_dir}"}
        return target, None
    atk, err = config.require_dir("atk")
    if err:
        return None, err
    return atk / "_mcp_sync", None


def _copy_tree(src: Path, dst: Path) -> tuple[int, int]:
    """复制目录，返回 (文件数, 字节数)。"""
    count = size = 0
    for f in src.rglob("*"):
        if f.is_file():
            count += 1
            size += f.stat().st_size
    shutil.copytree(src, dst, dirs_exist_ok=True)
    return count, size


def sync_project(project: str | Path | None = None,
                 sync_dir: str | Path | None = None,
                 clean: bool = True) -> dict:
    """一键闭环：把 SDK 编译产物**复制**到工具目录下的 _mcp_sync，再让官方工具指向它。

    为什么要复制而不是直接指向项目：
      - 项目可能在 WSL 内部（/home/...），Windows 工具访问不了
      - 项目路径会随分支/版本变，工具配置不该跟着变
      - 产物集中在一个地方，排查问题方便

    默认同步到 <ATK 目录>/_mcp_sync/：
        mcu_log_str.bin
        dsp0_log_str.bin
        download/            (整目录，因为 flash_download.cfg 引用同目录的 bin)
        manifest.json        (记录来源项目、时间、commit)
    """
    det = detect_project(project)
    if not det.get("is_project"):
        return {"ok": False, "error": det.get("error"), "detect": det}
    arts = find_artifacts(det["root"])
    if not arts.get("ok"):
        return {"ok": False, "error": arts.get("error"), "hint": arts.get("hint"), "detect": det}

    a = arts["artifacts"]
    target, err = _sync_root(sync_dir)
    if err:
        return err
    try:
        target.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return {"ok": False, "error": f"建同步目录失败: {exc}"}

    steps: list[dict] = []
    copied = {"files": 0, "bytes": 0}
    t0 = time.time()

    # 1) msgid bins
    mcu_dst = target / "mcu_log_str.bin"
    dsp_dst = target / "dsp0_log_str.bin"
    try:
        shutil.copy2(a["mcu_log_bin"], mcu_dst)
        copied["files"] += 1
        copied["bytes"] += mcu_dst.stat().st_size
        if a.get("dsp_log_bin"):
            shutil.copy2(a["dsp_log_bin"], dsp_dst)
            copied["files"] += 1
            copied["bytes"] += dsp_dst.stat().st_size
        steps.append({"step": "copy_msgid", "ok": True,
                      "mcu": str(mcu_dst),
                      "dsp": str(dsp_dst) if dsp_dst.is_file() else None})
    except OSError as exc:
        steps.append({"step": "copy_msgid", "ok": False, "error": str(exc)})

    # 2) download 整目录（flash_download.cfg 引用同目录的 bin）
    dl_src = Path(a["download_dir"]) if a.get("download_dir") else None
    dl_dst = target / "download"
    if dl_src and dl_src.is_dir():
        try:
            if clean and dl_dst.exists():
                shutil.rmtree(dl_dst, ignore_errors=True)
            n, size = _copy_tree(dl_src, dl_dst)
            copied["files"] += n
            copied["bytes"] += size
            steps.append({"step": "copy_download", "ok": True, "files": n,
                          "bytes": size, "path": str(dl_dst)})
        except OSError as exc:
            steps.append({"step": "copy_download", "ok": False, "error": str(exc)})
    else:
        steps.append({"step": "copy_download", "ok": False,
                      "error": f"没有 download 目录: {a.get('download_dir')}"})

    # 3) manifest
    commit = ""
    try:
        cid = Path(a["download_dir"]) / "commit_id.txt"
        if cid.is_file():
            commit = cid.read_text(encoding="utf-8", errors="replace").strip()[:120]
    except OSError:
        pass
    manifest = {
        "source_project": det["root"],
        "source_debug_dir": a["debug_dir"],
        "synced_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "commit": commit,
        "files": copied["files"],
        "bytes": copied["bytes"],
    }
    try:
        (target / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + chr(10),
            encoding="utf-8")
    except OSError:
        pass

    # 4) 让官方工具指向同步目录里的副本
    steps.append({"step": "atk_msgid_bins",
                  **sync_msgid_bins(str(mcu_dst), str(dsp_dst) if dsp_dst.is_file() else None)})
    cfg_in_sync = dl_dst / "flash_download.cfg"
    if cfg_in_sync.is_file():
        steps.append({"step": "flash_cfg", **sync_flash_cfg(str(cfg_in_sync))})
    else:
        steps.append({"step": "flash_cfg", "ok": False,
                      "error": f"同步目录里没有 flash_download.cfg: {cfg_in_sync}"})

    ok = all(s.get("ok") for s in steps)
    return {
        "ok": ok,
        "project": det["root"],
        "sync_dir": str(target),
        "copied": copied,
        "elapsed_sec": round(time.time() - t0, 2),
        "manifest": manifest,
        "steps": steps,
        "note": "已把产物复制到工具目录，ATK/Flash Tool 指向的是副本；"
                "项目再变也不影响，重跑 sdk_sync 即可。ATK 需重开 Logging Tool 生效。",
    }
