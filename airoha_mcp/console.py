# -*- coding: utf-8 -*-
"""Airoha.Console.exe：FOTA 打包、MP flow、专家直通。可能写文件或操作设备。"""
from __future__ import annotations

from airoha_mcp import config, util

# 与官方 GenFotaPackage 示例一致的占位密钥，不是产线密钥。调用方应换成自己的。
_DEFAULT_AES_KEY = "000102030405060708090a0b0c0d0e0f"
_DEFAULT_AES_IV = "62633636633839306334636432383763"


def _console() -> tuple[str | None, dict | None]:
    folder, err = config.require_dir("atk")
    if err:
        return None, err
    exe = folder / "Airoha.Console.exe"
    if not exe.is_file():
        return None, {"ok": False, "error": f"找不到 {exe}"}
    return str(exe), None


def console_fota(cfg_path: str, output_filename: str,
                 partition_list: str = "MCU_FW,DSP_FW",
                 compression_type: str = "2",
                 integrity_check_type: str = "1",
                 aes_key: str = _DEFAULT_AES_KEY,
                 aes_iv: str = _DEFAULT_AES_IV,
                 version: str = "version_string",
                 generate_cfu: str = "false",
                 cfu_filename_prefix: str = "",
                 force_ignore_version: str = "false",
                 force_immediate_reset: str = "true",
                 firmware_version: str = "0x11223344",
                 vendor_specific: str = "0x12345678",
                 token: str = "18",
                 segment_number: str = "6",
                 timeout_sec: float = 600) -> dict:
    """Airoha.Console.exe cpp_task generateFotaPackage。会读 cfg 并写出打包文件，可能耗时数分钟。

    aes_key / aes_iv 默认是官方示例 bat 里的占位值，不是保密物料。正式打包请显式传入。
    """
    if not cfg_path or not output_filename:
        return {"ok": False, "error": "cfg_path 与 output_filename 必填"}
    exe, err = _console()
    if err:
        return err
    argv = [
        exe, "cpp_task",
        "-airoha_task", "generateFotaPackage",
        "-source_filename", str(cfg_path),
        "-partition_list", str(partition_list),
        "-output_filename", str(output_filename),
        "-compression_type", str(compression_type),
        "-integrity_check_type", str(integrity_check_type),
        "-aes_key", str(aes_key),
        "-aes_iv", str(aes_iv),
        "-version", str(version),
        "-generate_cfu", str(generate_cfu),
        "-cfu_filename_prefix", str(cfu_filename_prefix),
        "-force_ignore_version", str(force_ignore_version),
        "-force_immediate_reset", str(force_immediate_reset),
        "-firmware_version", str(firmware_version),
        "-vendor_specific", str(vendor_specific),
        "-token", str(token),
        "-segment_number", str(segment_number),
    ]
    folder, _ = config.require_dir("atk")
    try:
        timeout = max(30.0, float(timeout_sec))
    except (TypeError, ValueError):
        return {"ok": False, "error": "timeout_sec 必须是数字"}
    result = util.run_cmd(argv, timeout=timeout, cwd=str(folder) if folder else None)
    result["stdout"] = util.truncate(result.get("stdout") or "", 4000)
    result["stderr"] = util.truncate(result.get("stderr") or "", 2000)
    return result


def console_mp_flow(flow_setting_path: str, prioritized_setting_path: str | None = None,
                    timeout_sec: float = 600) -> dict:
    """Airoha.Console.exe mp_flow。会按 XML 跑产测/写 flash 流程，可能操作设备。"""
    if not flow_setting_path:
        return {"ok": False, "error": "flow_setting_path 必填"}
    exe, err = _console()
    if err:
        return err
    argv = [exe, "mp_flow", "-flow_setting_path", str(flow_setting_path)]
    if prioritized_setting_path:
        argv += ["-prioritized_setting_path", str(prioritized_setting_path)]
    folder, _ = config.require_dir("atk")
    try:
        timeout = max(30.0, float(timeout_sec))
    except (TypeError, ValueError):
        return {"ok": False, "error": "timeout_sec 必须是数字"}
    result = util.run_cmd(argv, timeout=timeout, cwd=str(folder) if folder else None)
    result["stdout"] = util.truncate(result.get("stdout") or "", 4000)
    result["stderr"] = util.truncate(result.get("stderr") or "", 2000)
    return result


def console_exec(args: list[str], timeout_sec: float = 120) -> dict:
    """把参数原样交给 Airoha.Console.exe，不经过 shell。专家用途，可能操作设备或写文件。

    args 不要带可执行文件名，例如 ["cpp_task", "-airoha_task", "generateFotaPackage", ...]。
    """
    if not args:
        return {"ok": False, "error": "args 不能为空"}
    if isinstance(args, str):
        return {"ok": False, "error": "args 必须是字符串数组，不能是一整行命令"}
    exe, err = _console()
    if err:
        return err
    argv = [exe, *[str(item) for item in args]]
    folder, _ = config.require_dir("atk")
    try:
        timeout = max(5.0, float(timeout_sec))
    except (TypeError, ValueError):
        return {"ok": False, "error": "timeout_sec 必须是数字"}
    result = util.run_cmd(argv, timeout=timeout, cwd=str(folder) if folder else None)
    result["stdout"] = util.truncate(result.get("stdout") or "", 4000)
    result["stderr"] = util.truncate(result.get("stderr") or "", 2000)
    return result
