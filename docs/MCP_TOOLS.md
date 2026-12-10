# MCP 工具参考

全部工具返回可 JSON 序列化的对象，并且带 `"ok": true|false`。失败形如 `{"ok": false, "error": "..."}`。工具函数自己捕获异常，不会把 Python traceback 抛成协议错误。

外部进程都有超时。PowerShell 脚本固定用：

```text
powershell -NoProfile -ExecutionPolicy Bypass -File <script> ...
```

控制台输出先按 utf-8 严格解码，失败再按 gbk（`airoha_inject.exe` 是 GBK），再不行就替换非法字节。

串口选择：参数里的 `com` 省略时读 `settings.com`。模式 A 用 `phys`，模式 B 用 `ctrl`。见 [TOOLDIRS.md](TOOLDIRS.md)。

### 机器猜不出来的时候：问用户

有些信息只有人知道（设备插在哪个口、目标板的重启帧是什么）。这类工具**不会**自己挑个值硬试，而是返回：

```json
{
  "ok": false,
  "error": "串口没配置，无法自动确定是哪一个。",
  "needs_user_input": true,
  "ask_user": "请把候选列表给用户，让用户指定物理口（phys）……",
  "how_to": ["serial_list() 拿候选……", "把 candidates 列给用户……", "tooldirs_update_settings('com', {'phys': 'COMx'})"]
}
```

看到 `needs_user_input: true` 就**停下来问用户**：不要重复调用、不要猜、不要换着参数试。一直自己弄最费时间。

| 场景 | 工具 | 正确做法 |
|---|---|---|
| 串口没配 / 有多个候选 | `device_send_at`、`device_reliable_send`、`log_session_start` | `serial_list()` 列 `candidates` → 问用户 → `tooldirs_update_settings('com', {'phys': 'COMx'})` |
| 重启帧未知 | `flash_run(reboot=true)` | `reboot_frame` 默认 `null`，问用户板子的重启帧再写注册表 |
| 不确定是哪个 SDK 项目 | `sdk_detect` / `sdk_artifacts` | 把扫到的路径列给用户确认，别默认取第一个 |

`scripts/install.py` 的 `[4/6]` 步同一条规则：**恰好一个**真实 USB 串口才自动选中；多个就交互问；零个就提示「去问用户」。

下面标了 **会操作硬件** 的工具会打开串口、点烧录、启 GUI 或跑官方 Console。冒烟测试不会调用它们。

---

## 注册表

### tooldirs_list

无参数。

返回：`registry`、`roots`、`scan_roots`、`dirs`（每项含 `path` / `type` / `alias` / `enabled` / `exists` / `active` / `capabilities`）、`active`、`resolved`、`candidates`（扫描到但未登记的目录）、`warnings`。

```json
{"name": "tooldirs_list", "arguments": {}}
```

### tooldirs_add

| 参数 | 默认 | 含义 |
|------|------|------|
| path | 必填 | 官方工具目录 |
| type | 自动 | `atk` 或 `flash` |
| alias | 从目录名生成 | 别名 |
| activate | false | 设为该 type 的激活目录 |
| enabled | 新目录为 true | 传 false 可禁用已有项 |

已登记的路径会更新，不会重复插入。

```json
{"name": "tooldirs_add", "arguments": {"path": "D:\\tools\\Some_ATK", "activate": true}}
```

### tooldirs_remove

| 参数 | 含义 |
|------|------|
| path | 已登记路径 |

返回 `removed` 和更新后的 `active`。

### tooldirs_use

| 参数 | 含义 |
|------|------|
| path | 已登记路径，设为它的 type 的激活项并启用 |

### tooldirs_update_settings

| 参数 | 含义 |
|------|------|
| section | `com` / `flash` / `reboot_frame` / `reboot_at` |
| value | 对象（com、flash，按键合并）或字符串 / null（两个 reboot 字段） |

返回更新后的整个 `settings`，以及 `unchanged`：内容与原值相同（含整数/浮点等值）时为 `true`，此时不会改写注册表文件。

```json
{"name": "tooldirs_update_settings", "arguments": {"section": "com", "value": {"mode": "B"}}}
```

---

## SDK 闭环

### sdk_detect

| 参数 | 含义 |
|------|------|
| project | 项目目录，省略则看当前工作目录 |

判断目录是不是 AIROHA SDK 项目。判据（满足 2 条以上）：有 `build.sh`、有 `out/`、
有 `mcu/`/`common/`/`dsp/` 之一、有 `157x_usage_function` 之类说明文件。
返回 `is_project`、`evidence`（命中的证据列表）、`root`。只读。

### sdk_artifacts

| 参数 | 含义 |
|------|------|
| project | 项目目录，省略则看当前工作目录 |

列出编译产物。在 `out/` 下递归找 `mcu_log_str.bin`，取**最近修改**的那一组 profile。
返回 `debug_dir`、`mcu_log_bin`、`dsp_log_bin`、`download_dir`、`flash_cfg`，
以及 `all_profiles`（所有候选）。只读。

### sdk_sync

| 参数 | 含义 |
|------|------|
| project | 项目目录（Windows / `/mnt/x/...` / WSL 内部 `/home/...` 都行），省略则看当前工作目录 |
| sync_dir | 同步目录，默认 `<ATK 目录>/_mcp_sync` |
| clean | 是否先清空 `sync_dir/download`，默认 true |

**会复制产物 + 修改官方工具配置**（只改三行路径，不动其它内容）。

产物会先复制到 `sync_dir`（默认 `<ATK>/_mcp_sync/`），官方工具指向的是**副本**——
因为项目可能在 WSL 内部（Windows 工具访问不了），而且项目路径会随分支变，
工具配置不该跟着变。每次重新编译后重跑一次 `sdk_sync` 即可。

```
<ATK>/_mcp_sync/
├── mcu_log_str.bin
├── dsp0_log_str.bin
├── download/            (整目录，flash_download.cfg 引用同目录的 bin)
└── manifest.json        (来源项目 / 时间 / commit)
```

路径会自动规范化：

| 输入 | 实际访问 |
|---|---|
| `D:/work/airoha-sdk-5xy` | 直接用 |
| `/mnt/d/work/airoha-sdk-5xy` | → `D:/work/airoha-sdk-5xy` |
| `/home/you/airoha-sdk-5xy` | → `//wsl.localhost/<distro>/home/you/airoha-sdk-5xy` |

对应关系：

| SDK 产物 | 写到哪 |
|---|---|
| `out/<profile>/debug/mcu_log_str.bin` | ATK `logging.ini` 的 `msgid_logbin0_history0` |
| `out/<profile>/debug/dsp0_log_str.bin` | ATK `logging.ini` 的 `msgid_logbin1_history0` |
| `out/<profile>/download/flash_download.cfg` | Flash Tool `Config.ini` 的 `cfg_path` |

同时确保 `enable_load_msgid_log_bin=true`。写入时跟随原文件的分隔符风格，
内容没变就不落盘（幂等，重复调用返回 `changed=[]`）。

返回每步的 `ok` / `changed`。ATK 需要重开 Logging Tool 才生效；
Flash Tool 每次启动会重读 `Config.ini`。

## 信息

### airoha_info

无参数。返回 Python 版本、注册表路径、激活目录、各能力指向的目录、以及 exe/脚本是否存在。不操作硬件。

### serial_list

无参数。PowerShell 双源枚举并合并：`Get-CimInstance Win32_PnPEntity -Filter "PNPClass='Ports'"` 取友好名（注意字段是 `PNPClass`，`Class='Ports'` 是无效查询），`[System.IO.Ports.SerialPort]::GetPortNames()` 补全清单。端口名只认括号里的 `(COMn)` 或独立词 `COMn`，`com0com`/`COM0COM\...` 不会被误判成 `COM0`。不打开端口。

返回 `ports[]`：`port`（非 COM 命名如 CNCA2 为空串）、`name`、`device_id`、`manufacturer`、`status`，按 COM 号排序。

另外按 USB 特征分成两组，省掉调用方自己判断：

| 字段 | 内容 |
|---|---|
| `candidates` | 真实 USB 串口（manufacturer 有值，或名字含 USB / CH9111 / CP210x / FT232 …），设备多半在这里 |
| `virtual` | 被排除的虚拟口：`com0com`、`Vyacheslav Frolov`、以及无 manufacturer 的纯 `COMn` |

只有一个候选直接用；多个或为空时把列表给用户确认，**不要自己猜**。

### docs_list / docs_read

`docs_list()` 无参数，返回仓库里的文档列表（`name` / `path` / `title` / `summary` / `bytes`）。
`docs_read(name, max_chars=60000)` 取全文，`name` 用 `docs_list` 里的名字（如 `mcp_tools`、`install`、`sdk_loop`），也可直接给 `path`。

```json
{"name": "docs_read", "arguments": {"name": "install"}}
```

只读仓库内的 `.md`，路径越界会被拒绝。README 只留最短安装说明，其余细节都在这里现拉。

### at_catalog / raw_catalog

无参数。解析当前 ATK 的 `ListAtCommand.xml` / `ListRawCommand.xml`（文件是 utf-16）。`command` 为空的条目丢掉。

返回 `count` 和 `items[]`：`id`、`command`、`description`。

### toolkit_list

无参数。解析 `entrance_description.xml`。

返回 `items[]`：`title`、`console_flag`、`is_console_only`。`toolkit_launch` 要用这里的 `console_flag`。

### log_decode_info

无参数。解析 ATK 的 `logging.ini`，列出名字里带 `msgid` 的项；看起来像路径的会多一个 `exists`。并给出 `exception_parser`（`app/exception_parser.py`）是否存在。

提示：没有对应的 `log_str.bin` 时，LOG 工具只能显示未解码的 raw。

---

## 烧录

退出码（`auto_flash.ps1`）：

| 码 | result | 含义 |
|----|--------|------|
| 0 | PASS | `pass_fail = 0` |
| 2 | FAIL | 日志判定失败 |
| 3 | TIMEOUT | 脚本自己等烧录超时 |
| 1 | ERROR | 没找到窗口或 Start 按钮 |

`ok` 只有 PASS 为 true。返回里还有 `output_tail`、`suspects`（含 fail/error/unable/timeout/exception 的行）和最新 `log/slot0_*.txt` 摘要。

### flash_status

无参数。目录是否齐全、`AIROHA_Flash_Tool.exe` 是否在跑、`Config.ini`、最新 slot 日志的 `pass_fail` 和几行尾部。不烧录。

### flash_dry_run

| 参数 | 默认 |
|------|------|
| timeout_sec | 90 |

**会启动 GUI。** 只确认 Start 按钮，不点击、不烧录、不发重启。

### flash_run

**会操作硬件。** 默认会真的点 Start。

| 参数 | 默认 | 含义 |
|------|------|------|
| reboot | false | true 时按下面的时序尝试发重启 |
| dry_run | false | true 时不点击 |
| keep_open | false | 传给脚本 `-KeepOpen` |
| no_launch | false | 不新开进程，只操作已经打开的窗口 |
| timeout_sec | 90 | 等窗口 / Start 按钮；省略时用 settings |
| reboot_delay | settings，默认 7 | 启动后、发重启前等待的秒数 |
| wait | settings，默认 1 | 发完重启再等的秒数 |

`reboot=true` 且配置了 `reboot_frame` 或 `reboot_at`：等 `reboot_delay` → 经串口发送 → 等 `wait`。都没配置则 `reboot_sent=false` 加 `warning`，烧录继续。正式烧录的子进程等待上限约为 `timeout_sec + 32 分钟`。

```json
{"name": "flash_run", "arguments": {"dry_run": true, "timeout_sec": 90}}
```

### flash_config

| 参数 | 默认 | 含义 |
|------|------|------|
| cfg_path | 省略=不改 | 写入 `[user] cfg_path` |
| port | 省略=不改 | 写入 `[user] port`（官方工具常用 `USB`） |

都省略则只读，返回 `text` 和解析出的 `user`。传入任一参数 **会改写** 注册 flash 目录里的 `Config.ini`，其它行保留。

### flash_latest_log

| 参数 | 默认 |
|------|------|
| lines | 80（上限 400） |

最新 `log\slot0_*.txt` 的尾部、`pass_fail`、可疑行。

---

## 日志

日志文件在当前 live_log 目录（一般是 ATK 下的 `ai_live_log`）。本服务不搬这些文件。

### log_status

无参数。`status.json` 内容，以及 `live.log`、`live_tail.log`、`bridge.log`、`tx_log.txt`、`resp_reliable_last.log` 等的大小和修改时间。

### log_tail

| 参数 | 默认 |
|------|------|
| lines | 200（上限 2000） |

优先 `live_tail.log`，没有则读 `live.log` 的尾部。

### log_search

| 参数 | 默认 | 含义 |
|------|------|------|
| pattern | 必填 | 子串；`regex=true` 时为正则 |
| lines | 2000 | 只搜文件尾部这么多行 |
| regex | false | |

返回最多 200 条 `matches`。更多时 `truncated=true`，`count` 仍是命中总数。

### log_follow

| 参数 | 默认 |
|------|------|
| seconds | 10（上限 300） |
| pattern | 无，表示全部新行 |

从调用时刻的文件末尾开始轮询，不回放旧日志。调用会阻塞到时间结束。

### log_start

| 参数 | 含义 |
|------|------|
| filter | 传给旁路脚本的 `-Filter`（tshark 显示过滤器） |

启动 pcapng 旁路解析器，把设备日志实时转成 `ai_live_log\live.log`。

优先用 `ai_live_log\legacy\airoha_live.ps1`：原脚本用 `Split-Path -Parent $MyInvocation.MyCommand.Path` 推 `ToolRoot`，放在 `legacy\` 下运行会把 `ToolRoot` 算成 `ai_live_log`，导致 `tshark.exe` 和 `log\` 路径全错、一行也解析不出来。本工具不修改官方文件，而是在工作区 `.runtime\` 下生成一份副本，把 `$Root` 钉到 `ai_live_log`、`$ToolRoot` 钉到 ATK 再运行（副本必须带 BOM，否则 PowerShell 5.1 按 GBK 解析中文注释会 ParserError）。没有该脚本时回退到 `ai_live_log\start_ai_live.bat`。

**本工具只解析、不开串口**：需要 Airoha LOG 工具已经在往 `log\Logging_*\*.pcapng` 写数据，否则能启动但没有新内容。返回 `pid`、`argv`、`source`、`note`。

### log_session_start

| 参数 | 含义 |
|------|------|
| port | 串口名，默认取 `settings.com.log_mirror`，再退到 `phys` |
| start_capture | 是否顺手开 Wireshark 录制，默认 true |
| window | `hidden` / `minimized` / `bottom` / `normal`，默认 `bottom`（置底不抢焦点） |

**会操作硬件。** 一键把日志跑起来：启动 ATK Logging Tool → 选串口 → Connect → 点 Wireshark 开录制 → 启动旁路解析器写入 `live.log`。串口被占用等失败情况会回滚（关掉窗口），不留下半开状态。返回 `pid`、`session_dir`、`pcapng`、`parser_pid`、以及每步 `steps`。

### log_session_status

无参数。返回工具进程是否在跑、串口、session 目录、pcapng 大小、解析器状态、`live.log` 大小与更新时间、运行时长。只读。

### log_session_recover

| 参数 | 含义 |
|------|------|
| port | 重连用的串口，默认沿用会话里的 |
| restart_capture | 重连后是否重新开录制，默认 true |

**会操作硬件。** 设备复位会让 LOG 工具的 logging callback 失效（GUI 仍显示已连接，但 pcapng 不再增长）。本工具做 停录制 → 断开 → 重连 → 重开录制，把回调重新注册上。抓重启后的开机日志时，发完复位命令要立刻调一次。

### log_session_stop

| 参数 | 含义 |
|------|------|
| close_tool | 是否关掉窗口，默认 true |
| stop_capture | 是否先停录制，默认 true |

**会操作硬件。** 停录制 → 断开串口 → 停旁路解析 → 关窗口。只动本会话拉起的进程，手动开的 LOG 工具不会被关。

### log_mark

| 参数 | 含义 |
|------|------|
| label | 备注，原样返回 |

记录 `live.log` 当前字节偏移，作为定范围抓取的起点。返回 `offset`。只读。

### log_watch

| 参数 | 含义 |
|------|------|
| keywords | 关键词列表，命中任一即可 |
| all_keywords | true 时要求全部出现 |
| timeout_sec | 最长等待秒数 |
| since_offset | 从这个偏移开始看，一般用 `log_mark` 的返回值 |
| context | 命中行前后各带几行 |

从指定偏移开始轮询 `live.log` 等关键词。命中返回匹配行、上下文、以及命中时的偏移；超时返回 `ok=false` 和文件增长量。会阻塞到命中或超时。

### log_slice

| 参数 | 含义 |
|------|------|
| start_offset | 起点偏移（`log_mark` 的返回值） |
| end_offset | 终点偏移，省略表示到文件末尾 |
| keywords | 只保留命中行（可带 `context`） |
| max_lines / context | 行数上限 / 上下文行数 |

**定范围抓取**：取 `[start_offset, end_offset)` 之间的日志。典型用法是动作前后各 `log_mark()` 一次，把这段操作的日志完整截出来。

### atk_send_via_gui

| 参数 | 含义 |
|------|------|
| payload | 命令内容；raw 页是十六进制串，at 页是 AT 文本 |
| page | `raw` / `at` / `auto`（默认按内容判断） |
| wait_after | 点发送后等几秒再读响应 |

**会操作硬件。** 通过 ATK 窗口的 `tbxInputCmd` + `btnSendCmd` 发指令。LOG 工具独占串口时，这是唯一还能下发命令的通道。返回设备响应原文（`response`）。ConfigTool 窗口同样适用。

### atk_gui_connect

| 参数 | 含义 |
|------|------|
| port | 串口名 |
| pid | 目标窗口 pid，默认取最近一个 ATK 窗口 |
| connect | true 连接 / false 断开 |
| capture | true 开录制 / false 停录制 / null 不动 |
| window | 事后窗口形态 |

**会操作硬件。** 在任意 ATK 窗口（Logging Tool / ConfigTool）里连/断串口并可选开关录制。ConfigTool 用法：`toolkit_launch("config_tool_7x")` → `atk_gui_connect("COM10", capture=True)`。

### atk_gui_log

| 参数 | 含义 |
|------|------|
| tail_chars | 只返回末尾这么多字符 |

读 ATK 窗口底部消息区（`DUT1`）的当前文本。只读，用于看连接状态和错误提示。

### atk_gui_windows

无参数。列出所有 ATK 窗口的 pid / 标题 / 位置。只读。

### atk_window_state

| 参数 | 含义 |
|------|------|
| state | `hidden` / `minimized` / `bottom` / `normal` |
| pid | 目标窗口，默认最近一个 |

调整窗口形态避免打扰用户。`bottom` 是推荐的默认：可见但不抢焦点、永远在最底层，UIA 仍可正常操作。

### log_stop

无参数。只结束本 MCP 进程用 `log_start` 拉起的那个进程。手动开的日志不会被杀。没拉起过则 `ok=false`。

---

## 设备命令（RACE / AT）

RACE 帧：`05 <type> <len 小端 2 字节> <raceid 小端 2 字节> <payload>`，`len = 2 + payload 长度`。

| type | 含义 |
|------|------|
| 0x5A | 命令，需要响应 |
| 0x5B | 响应 |
| 0x5C | 命令，不需要响应 |
| 0x5D | 通知 |

| raceid | 含义 |
|--------|------|
| 0x0F15 | 版本握手。GUI / inject 默认先发 payload `00` 和 `01` 两帧 |
| 0x0F92 | ATCI。payload 是 ASCII AT 文本（通常以 CRLF 结尾）。应答常是 `05 5D .. 92 0F` 加 ASCII |
| 0x0D01 | relay。内层常见 `00 02` + 完整帧 |
| 0x1111 / 0x1112 / 0x1113 | PMU / RTC / SLEEP 电源模式。可能关机或重启 |

握手默认开着。`airoha_inject` 用 `--no-handshake` 关掉。裸发 AT 可能被设备丢掉。

`dchs`：`both`（默认，明文 + relay）、`local`（只明文）、`other`（只 relay）。本机实测真正起作用的是握手 + 明文；`both` 是为了对齐 GUI。

### device_check

| 参数 | 含义 |
|------|------|
| hex | 完整帧，可带空格 |
| at | AT 文本 |

二选一。调用 `race_check.exe`，**不发送**。退出码 0 为合法，stdout 里有「合法帧 hex」。

```json
{"name": "device_check", "arguments": {"at": "AT+EBTAT=dut"}}
```

### device_send_at

**会操作硬件。**

| 参数 | 默认 | 含义 |
|------|------|------|
| at | 必填 | AT 文本 |
| com | 按模式选择 | 覆盖端口 |
| read_back_ms | 2500 | 发完后监听并打印 RACE 解析 |
| handshake | true | false 则 `--no-handshake` |
| dchs | both | `local` / `other` / `both` |

```json
{"name": "device_send_at", "arguments": {"at": "AT+EBTAT=dut", "read_back_ms": 2500}}
```

模式 A 会独占 `phys`。返回含 `stdout`（已从 GBK 解码）、`returncode`、`com`、`mode`。

### device_send_raw

**会操作硬件。** 参数同 `device_send_at`，但内容是 `hex`，且 `handshake` 默认 **false**（帧里通常已经带了握手）。

### device_reliable_send

**会操作硬件。** 调用 `send_reliable_com.ps1`。

| 参数 | 默认 |
|------|------|
| at / hex | 必须且只能给一个 |
| com | 按模式 |
| retry | 3 |
| timeout_ms | 2000 |
| dchs | both |
| pattern | 无。给了则响应里命中该文本也算成功 |

| 退出码 | reason | ok |
|--------|--------|----|
| 0 | 设备已确认 | true |
| 2 | 重试耗尽 | false |
| 3 | resp 管道失败 | false |
| 4 | inject 失败 | false |
| 5 | 参数错误 | false |

脚本在发送前要连上命名管道 `airoha_resp`（`serial_bridge` 把设备响应抄过去）。管道不在就是退出码 3。这是模式 B 的路径。模式 A 的闭环用 `device_send_at` 的 `read_back`。返回里附 `resp_tail`（`resp_reliable_last.log` 的尾部）。

### device_read_resp

| 参数 | 默认 |
|------|------|
| lines | 100 |

读 `resp_reliable_last.log`，没有则 `resp_capture.log`。不发送。

### race_parse

| 参数 | 含义 |
|------|------|
| hex | 一段或多帧，可带空格 |

本地解析。返回每帧的 `type` / `type_name` / `raceid` / `raceid_name` / `len` / `len_ok` / `payload_hex` / `ascii`。relay 帧会尝试展开 `inner`。不调用外部程序。

```json
{"name": "race_parse", "arguments": {"hex": "05 5A 03 00 15 0F 00"}}
```

### race_build_at

| 参数 | 默认 |
|------|------|
| at | 必填 |
| handshake | true |

本地造帧：可选 `05 5A 03 00 15 0F 00` 与 `... 01`，再加 ATCI 帧。AT 文本没有 CRLF 时会补上。**不含** `dchs=both` 时 inject 另发的 relay 副本。不发送。

```json
{"name": "race_build_at", "arguments": {"at": "AT+EBTAT=dut"}}
```

---

## 串口桥

`start_bridge_final.ps1` 里的 COM 号是脚本自己的（常见为 phys COM10 / ctrl COM11 / log COM12）。改 `settings.com` 不会改这个脚本。虚拟口要管理员先跑 `setup_com0com_full.bat`。

### serialbridge_status

无参数。进程是否在、`bridge.log` 尾部、当前模式的拓扑说明。不启停。

### serialbridge_start

**会占用物理串口。** 无参数。跑 `start_bridge_final.ps1`。返回脚本输出，以及随后 `serial_bridge.exe` 是否还在。

### serialbridge_stop

无参数。跑 `stop_bridge.ps1`（结束 `serial_bridge.exe`），释放物理口。

---

## 官方 Console / Toolkit

工作目录是当前激活的 ATK 目录，相对路径按那里解析。

### console_fota

**会读 cfg 并写出 bin。** `Airoha.Console.exe cpp_task -airoha_task generateFotaPackage ...`

| 参数 | 默认 |
|------|------|
| cfg_path | 必填，`flash_download.cfg` |
| output_filename | 必填 |
| partition_list | `MCU_FW,DSP_FW` |
| compression_type | `2` |
| integrity_check_type | `1` |
| aes_key | `000102030405060708090a0b0c0d0e0f`（官方示例占位，不是产线密钥） |
| aes_iv | `62633636633839306334636432383763`（同样是示例占位） |
| version | `version_string` |
| generate_cfu | `false` |
| cfu_filename_prefix | 空 |
| force_ignore_version | `false` |
| force_immediate_reset | `true` |
| firmware_version | `0x11223344` |
| vendor_specific | `0x12345678` |
| token | `18` |
| segment_number | `6` |
| timeout_sec | 600 |

返回 `returncode`、`stdout`、`stderr`。

### console_mp_flow

**可能操作设备或写 flash。**

| 参数 | 默认 |
|------|------|
| flow_setting_path | 必填 |
| prioritized_setting_path | 无 |
| timeout_sec | 600 |

对应 `Airoha.Console.exe mp_flow -flow_setting_path ... -prioritized_setting_path ...`。

### console_exec

**专家直通，可能操作设备。** `args` 是字符串数组，原样接在 `Airoha.Console.exe` 后面，**不经过 shell**。不要传一整行命令字符串。

| 参数 | 默认 |
|------|------|
| args | 必填 |
| timeout_sec | 120 |

### toolkit_launch

**会打开 GUI。** 后台启动后立刻返回，不等待。

| 参数 | 含义 |
|------|------|
| console_flag | 必填，来自 `toolkit_list`，如 `logging_tool`、`extend_mp_tool` |
| extra_args | 额外参数数组，例如 fast connect 需要的描述文件 |

返回 `pid`。标准流与 MCP 进程隔开，避免 GUI 把 stdio 协议写坏。
