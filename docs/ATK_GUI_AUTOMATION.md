# ATK GUI 自动化（UIA）调研与实现记录

ATK 的 Logging Tool / ConfigTool 没有提供"连串口、开录制、发命令"的命令行开关，
这些能力只存在于 WPF 窗口里。本文记录用 Windows UI Automation 驱动它们的可行性、
实测到的控件 id、踩过的坑，以及 ConfigTool 的能力边界。

## 1. 结论速览

| 目标 | 状态 | 说明 |
|---|---|---|
| 自动打开 Logging Tool | ✅ 已完成 | `Airoha.Tool.Kit.exe logging_tool`，**必须带 ATK 工作目录** |
| 自动选串口 + 连接 | ✅ 已完成 | `cbPortName` 下拉 + `btnConnect` |
| 自动开 Wireshark 录制 | ✅ 已完成 | `btnWireshark`，pcapng 实测落到 `log\Logging*_COMx\` |
| 自动抓日志（旁路解析） | ✅ 已完成 | `legacy\airoha_live.ps1` 修正副本 → `live.log` |
| 关键词等待 / 定范围抓取 | ✅ 已完成 | `log_watch` / `log_mark` / `log_slice` |
| 一键关闭日志 | ✅ 已完成 | `log_session_stop`（停录制→断开→停解析→关窗口） |
| 后台静默（置底不抢焦点） | ✅ 已完成 | `HWND_BOTTOM` + `SW_SHOWNOACTIVATE`，UIA 仍可操作 |
| ATK 窗口发指令 | ✅ 已完成 | `tbxInputCmd` + `btnSendCmd`，实测收到设备应答 |
| ConfigTool 启动/连接/录制/发指令 | ✅ 可用 | 与 Logging Tool 同构，同一套 AutomationId |
| ConfigTool 的 NV 读写编辑 | ❌ 未实现 | 见第 5 节，建议走官方 Console 命令 |

## 2. 控件表（实测，ATK v5.2.0.2）

Logging Tool 和 ConfigTool 共用 `Airoha.Project.dll` 里的同一套控件，AutomationId 一致。

| AutomationId | 类型 | 作用 |
|---|---|---|
| `cbPortName` | ComboBox | 串口选择（展开后是 ListItem，含 `Offline_Log` 离线模式） |
| `btnConnect` | Button | 连接 / 断开（同一个按钮切换） |
| `btnUartSetting` | Button | UART 参数设置 |
| `btnWireshark` | Button | 开 / 停 Wireshark 录制 |
| `tbxInputCmd` | Edit | Raw/AT 命令输入框 |
| `btnSendCmd` | Button | 发送命令（Name = "Send Command"） |
| `textboxResponse` | Edit | 命令响应显示 |
| `DUT1` | Edit | 底部消息区（连接状态、错误提示） |
| `tvPageTree` | Tree | 左侧页面树：Logging Setting / Exception / Raw Command / AT Command |
| `tbPassword` + `btnSubmitPassword` | Edit + Button | 密码框（只在某些操作后出现，常规流程不拦） |

## 3. 踩过的坑（都会导致"看起来点了没反应"）

1. **必须设工作目录**。`Start-Process Airoha.Tool.Kit.exe logging_tool` 不带 `-WorkingDirectory`
   会弹 `There is no XML file`——它要读同目录的 `entrance_description.xml`。
   MCP 里统一用 `cwd=<ATK 根>`。
2. **窗口标题会变**。未连接是 `Logging Tool-5.2.0.2`，连上后变成
   `Logging Tool-5.2.0.2 - COM10 (3000000/XOnXOff)`。按标题精确匹配会在连接后失效，
   所以按 pid 找窗口、标题只做子串过滤。
3. **同一进程可能有多个顶层窗口**。msgid bin 不匹配时会弹 `#32770` 对话框，
   只取"第一个窗口"会拿到对话框。必须遍历，并排除 `#32770`。
4. **对话框不一定挂在 Root 的直接子级**。ATK 的确认框嵌在窗口树里，
   只在 Root 子级找 `#32770` 会漏掉，表现为"所有后续操作都被挡住"。
   现在按 pid 递归找。
5. **`Input` / `Submit` 是诱饵**。UIA 树里确实有这两个 id，但 rect 恒为 `0x0`
   （属于另一个未渲染面板），点了没有任何反应。真正可用的是
   `tbxInputCmd` + `btnSendCmd`。
6. **msgid bin 不匹配的确认框是正常的**。当 bin 与设备版本号相同但编译时间不同，
   ATK 会弹 `MSGID logbin[0] is not matched with device.`，点是即可继续录制。
   不点掉的话 pcapng 不落盘。
7. **副本脚本必须带 BOM**。`legacy\airoha_live.ps1` 含中文注释，
   PowerShell 5.1 读无 BOM 的 UTF-8 会按 GBK 解析，报 `TerminatorExpectedAtEndOfString`。
8. **invoke 优于 click**。`InvokePattern.Invoke()` 不动鼠标、不抢焦点，
   用户正在干别的也不会被打断；`Click()` 会移动光标。

## 4. 后台静默

`atk_window_state` / `log_session_start(window=...)` 支持四种形态：

| state | 实现 | 实测 |
|---|---|---|
| `minimized` | `SW_SHOWMINNOACTIVE` | ✅ **默认值**。最小化且完全不抢焦点，UIA 操作正常（实测） |
| `bottom` | `SW_SHOWNOACTIVATE` + `HWND_BOTTOM` | ✅ 可见但不抢焦点、永在最底层 |
| `hidden` | `SW_HIDE` | ❌ 窗口会从 UIA 树消失，之后既不能操作也不能恢复，别用 |
| `normal` | `SW_RESTORE` | ✅ 还原（会抢焦点，只在用户要求时用） |

推荐 `minimized`。**关键**：还要给窗口加 `WS_EX_NOACTIVATE`（`atk_ui.noactivate_all`），
否则 WPF 的 `Invoke()` 会让窗口 `Activate()` 抢走用户的键盘焦点——这是"用户在打字、
AI 一操作输入就丢"的真正原因。加上之后 UIA 完全不受影响。
详见 [ATK_SILENT_AND_DIRECT_API.md](ATK_SILENT_AND_DIRECT_API.md)。

## 5. ConfigTool（进阶目标）的能力边界

**已确认可用**（与 Logging Tool 同构）：

- 启动：`toolkit_launch("config_tool_7x")`（工作目录已正确设置）
- 选串口 / 连接 / 开录制 / 发 Raw-AT 命令：`atk_gui_connect(port, capture=True)` + `atk_send_via_gui(...)`
- 工具栏按钮可按 HelpText 定位：`Open File`、`Change MsgId LogBin File`、`Trigger Assert`

**未实现：NV 参数读写编辑**，原因：

1. 读写按钮（Read NV / Write NV / Restore NV）会弹 Windows 文件对话框，
   要走 `IFileDialog` 自动化，链路长且容易受系统语言影响。
2. NV 参数主体是动态生成的属性树，节点没有稳定的 AutomationId，
   只能靠显示名匹配；而不同芯片/工程档的键名不同，写死不可维护。
3. **官方已经给了命令行走廊**：`Airoha.Console.exe mp_flow -flow_setting_path ...`
   与 `cpp_task`，本仓库的 `console_mp_flow` / `console_exec` 已封装。
   用 Console 做 NV 读写比点 GUI 更稳定、可脚本化、可进 CI。

**建议**：ConfigTool 只用 GUI 做"人在旁边看"的场景；需要自动化 NV 时用 Console。
如果确实需要 GUI 的 NV 能力，下一步应做的是把 `config_tool_description_*.xml`
里的控件定义解析成可寻址的路径（该文件已列出每个 IconButton 的 `name` 和 `method_name`），
再按路径点击，而不是靠 UIA 猜。

## 6. 设备重启会让录制掉线（重要）

实测：发复位命令后，设备侧复位会让 `btapi.dll` 的 logging callback 失效。
表现是 GUI 仍显示 `COM10 is connected`，但 **pcapng 不再增长、live.log 也停了**。

解决：`log_session_recover()` —— 停录制 → 断开 → 重连 → 重开录制。
重连时 GUI 会打印 `Unregister logging callback` → `COM10 is disconnected`
→ `COM10 is connected` → `Register logging callback`，之后日志恢复。

所以"抓重启后的开机日志"的正确顺序是：

```
log_session_start          # 先把日志跑起来
mark("before")             # 记起点
atk_send_via_gui("055a02001606")   # 真 reboot 帧
log_session_recover()      # 立刻重连，重新注册回调
log_watch(["power_on_reason", "Boot Reason"], since_offset=mark.offset)
```

## 7. 关于"重启帧"的一个大坑

| 帧 | raceid | 实际语义 |
|---|---|---|
| `055a0300111101` | `0x1111` | `RACE_SYSTEM_PMUOFF_MODE` —— **关机**，发完设备直接断电，不会自己起来 |
| `055a02001606` | `0x1606` | ATK 官方 `ListRawCommand.xml` 里 description 写的就是 `reboot` —— **这才是重启** |

`0x1112` / `0x1113` 分别是 RTC 定时模式与 SLEEP 模式。
这些都能从 `raw_catalog` 工具直接查到（它读的就是官方 XML）。
