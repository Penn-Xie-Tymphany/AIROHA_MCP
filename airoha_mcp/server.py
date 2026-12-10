# -*- coding: utf-8 -*-
"""通用 AIROHA 官方工具 MCP 服务端（仅 Windows stdio）。

启动:
  python airoha_mcp/server.py
  python -m airoha_mcp.server

SDK 2.x 把 FastMCP 改名为 MCPServer；这里两种导入都接受。
工具 docstring 会变成客户端看到的说明书。烧录和发命令会操作硬件。
"""
from __future__ import annotations

import functools
import inspect
import sys
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

try:
    from mcp.server.fastmcp import FastMCP
except ImportError:  # mcp>=2：FastMCP 已改名为 MCPServer
    from mcp.server.mcpserver import MCPServer as FastMCP

from airoha_mcp import (atk_ui, bridge_mgr, config, console, docs, flash,
                        live_log, log_session, race, sdk, serialio, toolkit,
                        window_guard)

_INSTRUCTIONS = """AIROHA 官方调试工具的 MCP 封装（ATK Toolkit / Flash Tool / Logging Tool / Console）。

典型闭环：sdk_sync（把编译产物接到官方工具）-> flash_run（烧录）-> log_session_start（抓日志）
-> 发 AT/RACE 指令 -> log_slice（看设备怎么处理）-> log_session_stop。

先了解环境：airoha_info（注册表 + 能力目录）、tooldirs_list（已登记的工具）、serial_list（串口）。
细节文档：docs_list() 看有哪些，docs_read(name) 取全文。

约定：
- 失败返回 {"ok": false, "error": ...}；带 needs_user_input: true 表示机器猜不出来，去问用户，不要硬试。
- 会操作硬件的工具在 docstring 里标了，冒烟测试不碰它们。
- 窗口全程最小化且不抢焦点，可以边打字边跑。
"""

try:
    mcp = FastMCP("airoha", log_level="WARNING", instructions=_INSTRUCTIONS)
except TypeError:
    try:
        mcp = FastMCP("airoha", instructions=_INSTRUCTIONS)
    except TypeError:
        mcp = FastMCP("airoha")


def _tool():
    kwargs = {}
    if "structured_output" in inspect.signature(mcp.tool).parameters:
        kwargs["structured_output"] = False
    return mcp.tool(**kwargs)


def _expose(fn):
    """工具内部异常一律变成 {ok:false, error:...}，不把裸异常抛给客户端。"""

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            result = fn(*args, **kwargs)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        if not isinstance(result, dict):
            return {"ok": False, "error": f"内部返回 {type(result).__name__}，不是 dict"}
        if "ok" not in result:
            return {"ok": False, "error": "返回值缺少 ok", "result": result}
        return result

    return wrapper


@_tool()
@_expose
def tooldirs_list() -> dict[str, Any]:
    """列出已注册的官方工具目录、各自能力和是否激活，并给出扫描根下尚未注册的候选。

    扫描根来自注册表 roots；环境变量 AIROHA_ROOT 会临时覆盖（不写回文件）。
    不会修改 D:\\work 下的官方工具目录。
    """
    return config.tooldirs_list()


@_tool()
@_expose
def tooldirs_add(path: str, type: str | None = None, alias: str | None = None,
                 activate: bool = False, enabled: bool | None = None) -> dict[str, Any]:
    """把一个官方工具目录登记进注册表。type 可省略，按目录内容自动探测。

    type: atk（含 Airoha.Tool.Kit.exe 或 Airoha.Console.exe）或 flash（含 AIROHA_Flash_Tool.exe）。
    子目录 ai_live_log/airoha_inject.exe 会使该目录具备 log/race/bridge 能力。
    路径已存在时就地更新。enabled=false 用来禁用；activate=true 设为该 type 的激活目录。
    """
    return config.tooldirs_add(path, type=type, alias=alias, activate=activate, enabled=enabled)


@_tool()
@_expose
def tooldirs_remove(path: str) -> dict[str, Any]:
    """从注册表移除目录。若它正被激活，会改指向同 type 的下一个已启用目录。"""
    return config.tooldirs_remove(path)


@_tool()
@_expose
def tooldirs_use(path: str) -> dict[str, Any]:
    """把已注册目录设为它所属 type 的激活目录，并启用它。同 type 同时只有一个激活项。"""
    return config.tooldirs_use(path)


@_tool()
@_expose
def tooldirs_update_settings(section: str,
                             value: dict[str, Any] | str | int | float | bool | None = None
                             ) -> dict[str, Any]:
    """修改注册表 settings 的一节，返回更新后的全部 settings。

    section=com：对象，键为 mode(A|B) / phys / ctrl / log_mirror / baud。按键合并。
    模式 A 发命令用 phys；模式 B 用 ctrl（桥独占 phys，LOG 工具看 log_mirror）。
    section=flash：对象，键为 reboot_delay / wait / timeout_sec（秒）。
    section=reboot_frame 或 reboot_at：字符串，或 null 表示不发。
    重启帧是板级语义，默认 null。ATK 官方 ListRawCommand.xml 里 reboot 是
    055a02001606（0x1606）；055a0300111101 是 0x1111 PMUOFF_MODE（关机），别当重启用。
    """
    return config.tooldirs_update_settings(section, value)


@_tool()
@_expose
def airoha_info() -> dict[str, Any]:
    """Python 版本、注册表摘要、各能力当前指向的目录、外部 exe/脚本是否存在。不操作硬件。"""
    return config.airoha_info()


@_tool()
@_expose
def serial_list() -> dict[str, Any]:
    """枚举本机 COM 口（含友好名），并标出哪些是真实设备、哪些是 com0com 虚拟口。

    不打开端口。candidates 是真实 USB 串口（设备多半在这几个里），virtual 是虚拟口。
    """
    result = serialio.serial_list()
    if result.get("ok"):
        result.update(serialio.classify_ports(result))
        result["hint"] = (
            "candidates 是真实 USB 串口，virtual 是 com0com 等虚拟口。"
            "只有一个候选就直接用；多个或为空时把列表给用户确认，不要自己猜。"
        )
    return result


@_tool()
@_expose
def docs_list() -> dict[str, Any]:
    """列出仓库里的文档（标题 + 一句话说明）。不操作硬件。"""
    return docs.list_docs()


@_tool()
@_expose
def docs_read(name: str, max_chars: int = 60000) -> dict[str, Any]:
    """读一篇文档的 markdown 全文。name 用 docs_list 里的名字，如 mcp_tools / install / sdk_loop。"""
    return docs.read_doc(name, max_chars=max_chars)


@_tool()
@_expose
def at_catalog() -> dict[str, Any]:
    """读取当前 ATK 的 ListAtCommand.xml，过滤空命令。不发送。"""
    return toolkit.at_catalog()


@_tool()
@_expose
def raw_catalog() -> dict[str, Any]:
    """读取当前 ATK 的 ListRawCommand.xml，过滤空命令。不发送。"""
    return toolkit.raw_catalog()


@_tool()
@_expose
def toolkit_list() -> dict[str, Any]:
    """读取 entrance_description.xml，返回 title、console_flag、is_console_only。不启动 GUI。"""
    return toolkit.toolkit_list()


@_tool()
@_expose
def sdk_detect(project: str | None = None) -> dict[str, Any]:
    """判断某个目录是不是 AIROHA SDK 项目（有 build.sh / out/ / mcu 等特征）。

    project 省略时看当前工作目录。返回 is_project、证据列表、根路径。只读。
    """
    return sdk.detect_project(project)


@_tool()
@_expose
def sdk_artifacts(project: str | None = None) -> dict[str, Any]:
    """列出 SDK 项目的编译产物：msgid bin（给 ATK 解码日志）与烧录配置（给 Flash Tool）。

    自动在 out/ 下找 mcu_log_str.bin，取最近修改的那一组 profile。只读。
    """
    det = sdk.detect_project(project)
    if not det.get("is_project"):
        return {"ok": False, "error": det.get("error"), "detect": det}
    return sdk.find_artifacts(det["root"])


@_tool()
@_expose
def sdk_sync(project: str | None = None) -> dict[str, Any]:
    """一键闭环：把 SDK 编译产物接到官方工具上。

    做两件事：
    1. out/<profile>/debug/mcu_log_str.bin + dsp0_log_str.bin
       -> 写进 ATK 的 logging.ini（msgid_logbin0/1_history0），让日志能解码成明文
    2. out/<profile>/download/flash_download.cfg
       -> 写进 Flash Tool 的 Config.ini（cfg_path），烧录直接可用

    **会修改官方工具的配置文件**（logging.ini / Config.ini），但只改这两行路径，
    不动其它内容。ATK 需要重开 Logging Tool 才生效。
    """
    return sdk.sync_project(project)


@_tool()
@_expose
def log_decode_info() -> dict[str, Any]:
    """读取 logging.ini 里的 msgid bin 路径，并说明日志解码依赖这些 bin。不解码日志内容。"""
    return live_log.log_decode_info()


@_tool()
@_expose
def flash_status() -> dict[str, Any]:
    """烧录目录是否齐全、AIROHA_Flash_Tool.exe 是否在跑、Config.ini、最新 slot 日志摘要。不烧录。"""
    return flash.flash_status()


@_tool()
@_expose
def flash_dry_run(timeout_sec: int = 90) -> dict[str, Any]:
    """会启动烧录 GUI。只确认 Start 按钮可用（auto_flash.ps1 -DryRun），不点击、不烧录、不重启设备。"""
    return flash.flash_dry_run(timeout_sec=timeout_sec)


@_tool()
@_expose
def flash_run(reboot: bool = False, dry_run: bool = False, keep_open: bool = False,
              no_launch: bool = False, timeout_sec: int = 90,
              reboot_delay: float | None = None, wait: float | None = None) -> dict[str, Any]:
    """会操作硬件。启动 auto_flash.ps1，默认会真的点击 Start 烧录。

    dry_run=true 时不点击。reboot=true 时，在 reboot_delay 秒（默认取 settings.flash）之后，
    若配置了 reboot_frame 或 reboot_at，经串口发送重启指令，再等 wait 秒。
    未配置重启指令则 reboot_sent=false 并带 warning，烧录仍继续。
    结果 PASS/FAIL/TIMEOUT 对应退出码 0/2/3。可能运行几分钟到几十分钟。
    """
    return flash.flash_run(
        reboot=reboot, dry_run=dry_run, keep_open=keep_open, no_launch=no_launch,
        timeout_sec=timeout_sec, reboot_delay=reboot_delay, wait=wait,
    )


@_tool()
@_expose
def flash_config(cfg_path: str | None = None, port: str | None = None) -> dict[str, Any]:
    """读或写当前 flash 目录的 Config.ini，只改 [user] 的 cfg_path 和 port。

    两个参数都省略时只读。传入参数会改写官方工具的配置文件。
    """
    return flash.flash_config(cfg_path=cfg_path, port=port)


@_tool()
@_expose
def flash_latest_log(lines: int = 80) -> dict[str, Any]:
    """读最新 log/slot0_*.txt 的尾部，附带 pass_fail 和可疑错误行。不烧录。"""
    return flash.flash_latest_log(lines=lines)


@_tool()
@_expose
def log_status() -> dict[str, Any]:
    """读 ai_live_log/status.json，以及 live.log、bridge.log 等关键文件的大小和时间。"""
    return live_log.log_status()


@_tool()
@_expose
def log_tail(lines: int = 200) -> dict[str, Any]:
    """读 live_tail.log 末尾（没有则读 live.log 末尾）。不启动日志工具。"""
    return live_log.log_tail(lines=lines)


@_tool()
@_expose
def log_search(pattern: str, lines: int = 2000, regex: bool = False,
               since_offset: int | None = None, whole_file: bool = False) -> dict[str, Any]:
    """在 live.log 里搜索关键词。regex=true 时 pattern 是正则，否则为不区分大小写的子串。

    since_offset：只搜这个字节偏移之后的内容（配合 log_mark 做增量搜索）。
    whole_file：忽略 lines，扫整个文件（文件很大时慢）。
    """
    return live_log.log_search(pattern, lines=lines, regex=regex,
                               since_offset=since_offset, whole_file=whole_file)


@_tool()
@_expose
def log_follow(seconds: float = 10, pattern: str | None = None) -> dict[str, Any]:
    """从 live.log 当前末尾起跟踪若干秒，只返回新出现的匹配行。会阻塞到时间结束，上限 300 秒。"""
    return live_log.log_follow(seconds=seconds, pattern=pattern)


@_tool()
@_expose
def log_start(filter: str | None = None) -> dict[str, Any]:
    """只启动日志旁路解析器（把 pcapng 转成 live.log），不打开 LOG 工具、不连接串口。

    要"一键把日志跑起来"请用 log_session_start。本工具适用于 LOG 工具已经在录、
    只需要启动解析器的场景。
    """
    return live_log.log_start(filter=filter)


@_tool()
@_expose
def log_stop() -> dict[str, Any]:
    """结束本次 MCP 进程用 log_start 拉起的日志脚本。不会误杀手动打开的 LOG 工具。"""
    return live_log.log_stop()


@_tool()
@_expose
def log_session_start(port: str | None = None, start_capture: bool = True,
                      window: str = "minimized") -> dict[str, Any]:
    """会操作硬件。一键开启日志会话：启动 ATK Logging Tool -> 选串口 -> Connect
    -> 点 Wireshark 开始录制 -> 启动旁路解析器输出 live.log。

    port：串口名，默认取 settings.com.log_mirror（模式 B 的镜像口）或 phys。
    start_capture：是否顺手开 Wireshark 录制（要抓 pcapng 就必须开）。
    window：窗口形态 minimized/bottom/normal/hidden，默认 minimized。最小化且不抢
    焦点，实测 UIA 仍可操作全部控件；hidden 会让窗口从 UIA 树消失，别用。
    串口被别的进程占用时会失败并回滚（关掉窗口），不会留下半开状态。
    """
    return log_session.session_start(port=port, start_capture=start_capture, window=window)


@_tool()
@_expose
def log_session_status() -> dict[str, Any]:
    """查询日志会话状态：工具进程、串口、session 目录、pcapng 大小、解析器是否在跑、
    live.log 大小与更新时间、已运行时长。只读，不操作硬件。"""
    return log_session.session_status()


@_tool()
@_expose
def log_session_stop(close_tool: bool = True, stop_capture: bool = True) -> dict[str, Any]:
    """会操作硬件。关闭日志会话：停 Wireshark 录制 -> 断开串口 -> 停旁路解析 -> 关窗口。

    只动本会话拉起的进程；手动打开的 LOG 工具不会被关。
    """
    return log_session.session_stop(close_tool=close_tool, stop_capture=stop_capture)


@_tool()
@_expose
def log_session_recover(port: str | None = None, restart_capture: bool = True) -> dict[str, Any]:
    """会操作硬件。设备重启/掉线后恢复日志：停录制 -> 断开 -> 重连 -> 重开录制。

    实测：设备复位会让 LOG 工具的 logging callback 失效（GUI 还显示已连接，但 pcapng
    不再增长）。抓"重启后的开机日志"时，发完重启命令要立刻调一次本函数。
    """
    return log_session.session_recover(port=port, restart_capture=restart_capture)


@_tool()
@_expose
def log_mark(label: str = "") -> dict[str, Any]:
    """记录 live.log 当前字节偏移，作为定范围抓取的起点。返回 offset，后续传给
    log_watch(since_offset=) 或 log_slice(start_offset=)。只读。"""
    return log_session.mark(label=label)


@_tool()
@_expose
def log_watch(keywords: list[str] | str, timeout_sec: float = 60.0,
              since_offset: int | None = None, context: int = 3,
              all_keywords: bool = False) -> dict[str, Any]:
    """从指定偏移开始轮询 live.log，等关键词出现（带超时）。会阻塞到命中或超时。

    keywords：关键词列表，命中任一即可；all_keywords=true 时要求全部出现。
    since_offset：从哪个字节偏移开始看，一般用 log_mark 的返回值；省略则只看之后的新内容。
    context：命中行前后各带几行上下文。
    """
    return log_session.watch(keywords, timeout_sec=timeout_sec, since_offset=since_offset,
                             context=context, all_keywords=all_keywords)


@_tool()
@_expose
def log_slice(start_offset: int, end_offset: int | None = None,
              keywords: list[str] | str | None = None, max_lines: int = 2000,
              context: int = 0) -> dict[str, Any]:
    """定范围抓取：取 [start_offset, end_offset) 之间的日志。省略 end_offset 表示到文件末尾。

    典型用法：开始动作前 log_mark() 拿 start_offset，动作结束后再 log_mark() 拿 end_offset
    传给这里，就把"这段操作"的日志完整截出来了。keywords 可只留命中行。
    """
    return log_session.slice_log(start_offset, end_offset, keywords=keywords,
                                 max_lines=max_lines, context=context)


@_tool()
@_expose
def atk_send_via_gui(payload: str, page: str = "auto", wait_after: float = 1.5) -> dict[str, Any]:
    """会操作硬件。通过 Logging Tool 窗口的输入框给设备发指令。

    LOG 工具独占串口时这是唯一还能下发命令的通道（别的进程打不开同一个口）。
    page：raw 走十六进制字节串，at 走 AT 文本，auto 按内容自动判断（纯十六进制/带空格 -> raw）。
    """
    return log_session.send_via_gui(payload, page=page, wait_after=wait_after)


@_tool()
@_expose
def atk_gui_connect(port: str, pid: int | None = None, connect: bool = True,
                    capture: bool | None = None, window: str = "") -> dict[str, Any]:
    """会操作硬件。在任意 ATK 窗口（Logging Tool / ConfigTool）里连或断串口，
    可选开关 Wireshark 日志录制。

    ConfigTool 用法：先 toolkit_launch("config_tool_7x")，再 atk_gui_connect("COM10", capture=True)。
    connect=false 表示断开；capture 为 null 表示不动录制状态。
    """
    return log_session.gui_connect(port, pid=pid, connect=connect,
                                   capture=capture, window=window)


@_tool()
@_expose
def atk_gui_log(tail_chars: int = 4000) -> dict[str, Any]:
    """读 Logging Tool 窗口消息区（DUT1）的当前文本。只读，用于看 GUI 里显示的内容。"""
    return log_session.read_gui_log(tail_chars=tail_chars)


@_tool()
@_expose
def atk_window_guard(action: str = "status") -> dict[str, Any]:
    """窗口守卫：自动压掉 ATK/Wireshark 的抢焦点行为。

    action:
      start  - 启动后台守卫（log_session_start 会自动启动，一般不用手动调）
      stop   - 停止守卫并返回统计
      status - 查看是否在跑 + 已处理数量

    守卫做两件事：
    1. Wireshark 主窗一出现就最小化 + 加 WS_EX_NOACTIVATE（用户最多看到任务栏闪一下）
    2. ATK 的 #32770 确认框（msgid bin 不匹配等）一出现就 BM_CLICK 点掉，基本看不到

    返回的 stats: dismissed=点掉的弹窗数, minimized=最小化的窗口数, errors=异常数。
    """
    act = (action or "status").strip().lower()
    if act == "start":
        return window_guard.start()
    if act == "stop":
        return window_guard.stop()
    return window_guard.status()


@_tool()
@_expose
def atk_gui_windows() -> dict[str, Any]:
    """列出当前所有 ATK 窗口的 pid / 标题 / 位置。只读。"""
    return log_session.gui_state()


@_tool()
@_expose
def atk_window_state(state: str, pid: int | None = None) -> dict[str, Any]:
    """调整 ATK 窗口形态，避免打扰用户：hidden 隐藏 / minimized 最小化 /
    bottom 置底不抢焦点 / normal 还原。不给 pid 时作用在最近一个 ATK 窗口上。"""
    if pid is None:
        pids = atk_ui.running_atk_pids()
        if not pids:
            return {"ok": False, "error": "没有正在运行的 ATK 窗口"}
        pid = pids[-1]
    return atk_ui.set_window_state(int(pid), state)


@_tool()
@_expose
def device_check(hex: str | None = None, at: str | None = None) -> dict[str, Any]:
    """用 race_check.exe 本地校验 RACE 帧或 AT 文本。不打开串口、不发送。退出码 0 表示合法。"""
    return race.device_check(hex=hex, at=at)


@_tool()
@_expose
def device_send_at(at: str, com: str | None = None, read_back_ms: int = 2500,
                   handshake: bool = True, dchs: str = "both") -> dict[str, Any]:
    """会操作硬件。airoha_inject --com --at，把 AT 命令写到串口。

    com 省略时：模式 A 用 settings.com.phys，模式 B 用 ctrl。
    handshake=true 保留默认的 0x0F15 握手；false 传 --no-handshake（裸发可能被设备丢掉）。
    dchs: both（明文+relay，默认）/ local / other。电源类命令也会照发，调用前确认目标板。
    模式 A 会独占物理口。
    """
    return race.device_send_at(at, com=com, read_back_ms=read_back_ms,
                               handshake=handshake, dchs=dchs)


@_tool()
@_expose
def device_send_raw(hex: str, com: str | None = None, read_back_ms: int = 2500,
                    handshake: bool = False, dchs: str = "both") -> dict[str, Any]:
    """会操作硬件。airoha_inject --com --raw，把十六进制字节原样写到串口。

    默认不额外加握手。0x1111/0x1112/0x1113 是电源模式命令，发错可能导致关机或重启。
    """
    return race.device_send_raw(hex, com=com, read_back_ms=read_back_ms,
                                handshake=handshake, dchs=dchs)


@_tool()
@_expose
def device_reliable_send(at: str | None = None, hex: str | None = None,
                         com: str | None = None, retry: int = 3,
                         timeout_ms: int = 2000, dchs: str = "both",
                         pattern: str | None = None) -> dict[str, Any]:
    """会操作硬件。调用 send_reliable_com.ps1，带重试，并用命名管道 airoha_resp 确认应答。

    退出码: 0 已确认 / 2 重试耗尽 / 3 resp 管道失败 / 4 inject 失败 / 5 参数错。
    ok 只有退出码 0 才为 true。管道由 serial_bridge 提供，模式 B 才是这条路径的设计用法。
    模式 A 请改用 device_send_at 的 read_back。at 与 hex 只能给一个。
    """
    return race.device_reliable_send(
        at=at, hex=hex, com=com, retry=retry, timeout_ms=timeout_ms,
        dchs=dchs, pattern=pattern,
    )


@_tool()
@_expose
def device_read_resp(lines: int = 100) -> dict[str, Any]:
    """读 resp_reliable_last.log 的尾部；没有则读 resp_capture.log。不发送命令。"""
    return race.device_read_resp(lines=lines)


@_tool()
@_expose
def race_parse(hex: str) -> dict[str, Any]:
    """本地解析一段或多段 RACE 十六进制。不调用外部程序、不发送。

    帧: 05 type len_le16 raceid_le16 payload。type 5A 需响应 / 5B 响应 / 5C 无需响应 / 5D 通知。
    已知 raceid 含 0x0F15 握手、0x0F92 ATCI、0x0D01 relay、0x1111/0x1112/0x1113 电源模式。
    """
    return race.race_parse(hex)


@_tool()
@_expose
def race_build_at(at: str, handshake: bool = True) -> dict[str, Any]:
    """本地构造 ATCI 帧十六进制（可选两条握手帧），供检查后再决定是否发送。不发送。

    结果不含 dchs=both 时 inject 额外附带的 relay 副本。
    """
    return race.race_build_at(at, handshake=handshake)


@_tool()
@_expose
def serialbridge_status() -> dict[str, Any]:
    """serial_bridge.exe 是否在跑、bridge.log 尾部、当前模式 A/B 的串口拓扑说明。不启停桥。"""
    return bridge_mgr.serialbridge_status()


@_tool()
@_expose
def serialbridge_start() -> dict[str, Any]:
    """会占用物理串口。运行 start_bridge_final.ps1 启动 serial_bridge。

    模式 B 需要事先以管理员执行过 ai_live_log/setup_com0com_full.bat。
    脚本内的 COM 号是脚本自己的，改 settings.com 不会改脚本。
    """
    return bridge_mgr.serialbridge_start()


@_tool()
@_expose
def serialbridge_stop() -> dict[str, Any]:
    """运行 stop_bridge.ps1，结束 serial_bridge.exe 并释放物理串口。"""
    return bridge_mgr.serialbridge_stop()


@_tool()
@_expose
def console_fota(cfg_path: str, output_filename: str,
                 partition_list: str = "MCU_FW,DSP_FW",
                 compression_type: str = "2",
                 integrity_check_type: str = "1",
                 aes_key: str = "000102030405060708090a0b0c0d0e0f",
                 aes_iv: str = "62633636633839306334636432383763",
                 version: str = "version_string",
                 generate_cfu: str = "false",
                 cfu_filename_prefix: str = "",
                 force_ignore_version: str = "false",
                 force_immediate_reset: str = "true",
                 firmware_version: str = "0x11223344",
                 vendor_specific: str = "0x12345678",
                 token: str = "18",
                 segment_number: str = "6",
                 timeout_sec: float = 600) -> dict[str, Any]:
    """会读 flash_download.cfg 并写出 FOTA 包。Airoha.Console.exe cpp_task generateFotaPackage。

    aes_key / aes_iv 的默认值是官方示例里的占位，不是产线密钥。打包可能要几分钟。
    """
    return console.console_fota(
        cfg_path=cfg_path, output_filename=output_filename, partition_list=partition_list,
        compression_type=compression_type, integrity_check_type=integrity_check_type,
        aes_key=aes_key, aes_iv=aes_iv, version=version, generate_cfu=generate_cfu,
        cfu_filename_prefix=cfu_filename_prefix, force_ignore_version=force_ignore_version,
        force_immediate_reset=force_immediate_reset, firmware_version=firmware_version,
        vendor_specific=vendor_specific, token=token, segment_number=segment_number,
        timeout_sec=timeout_sec,
    )


@_tool()
@_expose
def console_mp_flow(flow_setting_path: str, prioritized_setting_path: str | None = None,
                    timeout_sec: float = 600) -> dict[str, Any]:
    """会按 XML 执行 Airoha.Console.exe mp_flow，可能写 flash 或操作设备。相对路径相对于 ATK 目录。"""
    return console.console_mp_flow(
        flow_setting_path, prioritized_setting_path=prioritized_setting_path,
        timeout_sec=timeout_sec,
    )


@_tool()
@_expose
def console_exec(args: list[str], timeout_sec: float = 120) -> dict[str, Any]:
    """专家直通：参数数组原样传给 Airoha.Console.exe，不经过 shell。可能操作设备或写文件。

    不要把整行命令塞进一个字符串。示例: ["mp_flow", "-flow_setting_path", "MPTool\\\\x.xml"]。
    """
    return console.console_exec(args, timeout_sec=timeout_sec)


@_tool()
@_expose
def toolkit_launch(console_flag: str, extra_args: list[str] | None = None) -> dict[str, Any]:
    """会打开 GUI。后台启动 Airoha.Tool.Kit.exe <console_flag>，立即返回 pid，不等待退出。

    console_flag 用 toolkit_list 查，例如 logging_tool。
    """
    return toolkit.toolkit_launch(console_flag, extra_args=extra_args)


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
