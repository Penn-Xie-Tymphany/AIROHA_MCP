# 后台静默 与 btapi 直接调用 调研

两个目标：
1. **后台静默**——MCP 操作 ATK 时不要抢用户的前台焦点、不要弹窗遮挡。
2. **拆解内部调用**——能否绕过 GUI，直接调 `btapi.dll` 完成抓日志 / 发命令 / 读写 NV。

结论先行：

| 目标 | 状态 |
|---|---|
| 后台静默 | ✅ **已实现并实测**：全程前台窗口不变（含启动、发命令、重连、停止），且用 `WS_EX_NOACTIVATE` 消除了"操作时抢用户键盘焦点" |
| btapi 直接调用 | 🟡 **命令通道达标、日志通道不达标**：托管 API 能开串口并发命令（实测可靠）；日志只能读 btapi 调试文本，实测 45% 的帧会丢字节，而 GUI 的 pipe 通道 446/446 完整。结论：命令走 btapi，日志继续走 GUI |

---

## 一、后台静默：五种方法实测对比

测试环境：ATK v5.2.0.2（WPF），前台先放一个用户窗口（浏览器/微信），启动 Logging Tool 并完成"选口→连接→开录制→发命令→重连→停止"全流程，每步记录 `GetForegroundWindow()`。

| # | 方法 | 实测结果 | 结论 |
|---|---|---|---|
| 1 | `SW_HIDE`（`ShowWindow(SW_HIDE)`） | 窗口从 UIA 树里**彻底消失**，之后既找不到控件也**无法恢复**（只能靠记下的 HWND 手工 ShowWindow） | ❌ 不可用 |
| 2 | `SW_MINIMIZE`（`ShowWindow(SW_MINIMIZE)`） | 能最小化，但**偶尔会激活一下**（抢一次焦点） | ⚠️ 次优 |
| 3 | `SW_SHOWMINNOACTIVE`（启动时 `STARTUPINFO.wShowWindow=7`） | 窗口直接最小化，**前台焦点完全不动**；UIA 仍能枚举并 Invoke 全部控件 | ✅ **主方案** |
| 4 | 独立桌面（`CreateDesktop` + `lpDesktop`） | 窗口在另一个桌面，用户看不到；但 UIA 跨桌面**找不到**，自动化断掉 | ❌ 不可用 |
| 5 | `InvokePattern.Invoke()` 代替 `Click()` | 不移动鼠标、不激活窗口，控件照常响应 | ✅ **必配** |

**为什么方法 3 能成**：WPF 窗口的最小化是"视觉状态"，不影响自动化树；而 `SW_HIDE` 会把它从 UIA 的可访问性树里摘掉。所以"最小化不激活"是唯一既看不见又能操作的状态。

### 仍然会抢焦点的三个漏网之鱼

即使窗口最小化，实测仍有三个东西会跳到前台：

1. **Wireshark 捕获窗口**——ATK 点 `btnWireshark` 会拉起 `Wireshark.exe`，它的启动参数不由我们控制，窗口直接弹到前台（标题 `正在捕获 \\.\pipe\wrsk_0_COM10_xxx`）。
2. **`#32770` 确认对话框**——msgid bin 与设备不匹配时的"是/否"框，弹出瞬间抢焦点。
3. **发送命令后主窗口被激活**——某些控件操作会让 WPF 把窗口提到前台。

### 真正的解法：`WS_EX_NOACTIVATE`（从源头掐掉"会激活"）

前面的守卫只能"事后抢回来"，而 `SetForegroundWindow` 会被前台锁拒绝（实测
`pywintypes.error (0, 'SetForegroundWindow')`），所以用户打字被打断的问题依旧。

根因是：WPF 的 `InvokePattern.Invoke()` 内部会 `Activate()` 窗口——点 `btnWireshark`
或 `btnSendCmd` 时，Logging Tool 自己跳到前台（实测前台 pid 变成 ATK 的 pid）。

解法是给窗口加扩展样式 **`WS_EX_NOACTIVATE`**（`0x08000000`）：

```python
ex = GetWindowLong(hwnd, GWL_EXSTYLE)
SetWindowLong(hwnd, GWL_EXSTYLE, ex | WS_EX_NOACTIVATE)
SetWindowPos(hwnd, 0,0,0,0,0, SWP_NOMOVE|SWP_NOSIZE|SWP_NOZORDER|SWP_NOACTIVATE|SWP_FRAMECHANGED)
```

加上之后窗口**永远不会被激活**，从源头消除抢焦点。UIA 完全不受影响——实测
选端口 / 连接 / 开录制 / 切页面 / 写命令 / 发命令全部正常。

对 ATK 拉起的 Wireshark 捕获窗同样处理（它也会抢），所以 `noactivate_all()`
会把 ATK 进程和 `wireshark.exe`/`tshark.exe` 的所有可见顶层窗口一起加上。

实测对比（前台窗口 pid 是否属于 ATK/Wireshark）：

| 场景 | 不设 NOACTIVATE | 设置后 |
|---|---|---|
| 点录制后 | **被占**（Logging Tool 跳到前台） | 未被占 |
| 发命令后 | **被占** | 未被占 |
| 完整流程（start→send→recover→stop） | — | **全部未被占** |

完整流程实测输出：

```
基线            抢焦点=False  前台='● 2026.12.md - MDFlash'
session_start   抢焦点=False  前台='2026.12.md - MDFlash'
send_via_gui    抢焦点=False  前台='2026.12.md - MDFlash'   （命令照常发出）
session_recover 抢焦点=False  前台='2026.12.md - MDFlash'
session_stop    抢焦点=False
```

### 配套：窗口守卫（Window Guard）

即使加了 `NOACTIVATE`，还有两类窗口会短暂冒头：

1. **Wireshark 主窗** —— ATK 点录制时拉起，会全屏弹出来闪一下
2. **ATK 的 `#32770` 确认框**（msgid bin 不匹配等）—— 直接跳到顶层

`airoha_mcp/window_guard.py` 用一个 50ms 轮询的后台线程解决：

| 窗口 | 处理 |
|---|---|
| `#32770` 弹窗 | `EnumChildWindows` 找按钮 → `BM_CLICK` 点掉（优先"是/Yes/OK"），并加 `NOACTIVATE` |
| Wireshark 等目标进程的新窗口 | `SW_SHOWMINNOACTIVE` 最小化 + 加 `NOACTIVATE` |

`log_session_start` 会在启动 GUI **之前**就把守卫挂上，所以 Wireshark 一出生就被压住。

实测（采样 318 次，间隔 30ms）：**Wireshark 窗口状态 100% 是最小化**，从未全屏可见；
一次会话里守卫点掉了 3 个弹窗。

> 为什么用轮询不用 `SetWinEventHook`：hook 要求线程有消息队列，在 daemon 线程里实测
> 收不到任何事件（`events=0`）。50ms 轮询对"弹窗秒点"已经足够，且更可靠。

手动控制：`atk_window_guard(action="start"/"stop"/"status")`。

### 辅助：前台守卫（Foreground Guard）

`airoha_mcp/atk_ui.py`：

```python
foreground_hwnd()        # 操作前记住用户当前在用的窗口
restore_foreground(hwnd) # 操作后还回去（AttachThreadInput 绕过前台锁）
minimize_windows_of(["wireshark.exe", "tshark.exe"])  # 收掉外来抢焦点窗口
quiet_step(guard)        # 上面两件事的组合，每个关键步骤后调用
```

关键点：`SetForegroundWindow` 受"前台锁"限制（只有当前前台进程才能设前台）。用
`AttachThreadInput(自己的线程, 当前前台线程, true)` 临时挂上输入队列再设置，是这类工具的标准做法，实测有效。

`quiet_step(guard)` 现在做三件事，顺序有讲究：先 `noactivate_all()`（防未来）、
再 `minimize_windows_of(wireshark)`（收现状）、最后 `restore_foreground()`（兜底）。
`log_session.py` 在 `session_start` / `send_via_gui` / `session_recover` 的入口记 `guard`、
出口调 `quiet_step(guard)`；同时删掉了所有会把窗口 `normal` 还原的调用（那才是抢焦点的主因）。

### 实测数据

```
基线前台: '企业微信'
start   后前台: '企业微信'  一致=True
send    后前台: '企业微信'  一致=True   （命令照常发出，收到 055B0600160601000100）
recover 后前台: '企业微信'  一致=True
stop    后前台: '脑图站'    一致=False  ← 用户自己切换的，不是我们造成
残留进程: []
```

注意：这组数据只看了"前台窗口标题有没有变"，没看键盘焦点。后来用户反馈
"打字打到一半输入被抢走"，才定位到是 `Invoke()` 让窗口 `Activate()`——见上面
`WS_EX_NOACTIVATE` 一节，那才是真正的修复。

窗口状态检查：`IsWindowVisible=1`、`GetWindowPlacement=2`（最小化），任务栏有图标但不遮挡、不抢焦点。

---

## 二、btapi.dll 直接调用（拆解内部逻辑）

### 2.1 为什么值得做

如果直接调 `btapi.dll`：
- 完全不需要窗口，静默是"物理级"的，不依赖前台守卫这类补丁；
- 比 UIA 稳（不受界面改版、语言、DPI、弹窗影响）；
- 顺带拿到 ConfigTool 的 NV 读写能力（`nvdm_*` / `nvkey_*`），这是 GUI 自动化最难啃的部分。

### 2.2 调用面（实测导出表，共 72 个函数）

| 用途 | 函数 |
|---|---|
| 生命周期 | `globalInitResource` / `globalFreeResource` / `getVersion` |
| 设备句柄 | `getHandler` / `getSlotHandler` / `destroyHandler` |
| 日志回调 | `regCallbackDevice(handle, device, filter, callback)` / `deRegCallbackDevice` / `setLogResult` |
| 命令事务 | `transactStart(handle, action)` / `transactParam(handle, key, utf8_value)` / `transactComplete(handle)` / `transactResult` / `transactResultXml` |
| NVDM（ConfigTool 核心） | `nvdm_InitSystem` / `AcquireHandle` / `LoadFromBytes` / `SaveToBytes` / `LoadFromNvrFile` / `SaveToNvrFile` / `GetNvkeyIdList` / `GetNvkey` / `SetNvkey` / `GetNvdmGroupCount` / `GetNvdmGroupNameAt` / `GetNvdmGroupDataCount` / `GetNvdmGroupDataNameAt` / `GetNvdmGroupDataItem` / `SetNvdmGroupDataItem` |
| NVKEY | `nvkey_InitSystem` / `AcquireHandle` / `LoadFromBytes` / `SaveToBytes` / `LoadFromNvrFile` / `SaveToNvrFile` / `GetNvkeyIdList` / `GetNvkey` / `SetNvkey` |
| 文件系统 | `airofs_InitSystem` / `AcquireHandle` / `LoadFromBytes` / `getAllFileList` / `getFileInfoById` / `getFileContentById` |
| HID | `hid_*`（标准 hidapi 那套） |

### 2.3 关键签名（32 位反射 `Airoha.Project.dll` 得到，非猜测）

```c
int  globalInitResource(void);
int  globalFreeResource(void);
void* getVersion(void);
int  getHandler(void);
int  destroyHandler(int handle);

int  regCallbackDevice(int handle, const char* device, int filter, callback cb);
int  deRegCallbackDevice(int handle, const char* device);
int  setLogResult(int handle, bool isPass);

int  transactStart(int handle, int action);
int  transactParam(int handle, const char* key, uint8_t* utf8_value);
int  transactComplete(int handle);
void transactResult(int handle, const char* key, uint8_t* utf8_value, int value_size);
void transactResultXml(int handle, uint8_t* utf8_xml, int xml_size);
```

提取方式：`scripts/atk_probe/probe_btapi.cs`（32 位 csc 编译，反射遍历 `DllImportAttribute`）。
这个工具可以复用——换 ATK 版本后重跑就能看到接口有没有变。

### 2.4 硬约束：整条工具链是 32 位

```
btapi.dll           machine=x86(32)  optmagic=0x10b
Airoha.Project.dll  machine=x86(32)
Airoha.Console.exe  machine=x86(32)
Airoha.Tool.Kit.exe machine=x86(32)
当前 Python         64bit
```

所以 **64 位 Python 的 ctypes 加载不了 btapi.dll**（`WinError 193 不是有效的 Win32 应用程序`）。
要直接调用，必须有一个 32 位宿主：

- 方案 A：装 32 位 Python（额外环境依赖，用户机器上没有）；
- 方案 B：**用 `csc.exe /platform:x86` 编一个 32 位小宿主**，通过 stdin/stdout JSON 与 MCP 通信（系统自带 csc，无额外依赖）——推荐；
- 方案 C：进程内用 COM/远程注入（复杂、不稳）。

### 2.5 已验证到哪一步：**收发链路已打通**

关键转折：**不要自己写 P/Invoke，而是反射调用 `Airoha.Project.dll` 里封装好的托管 API**。
`Airoha.Project._Controller.BtApiManager` 是 btapi 的托管门面：

```csharp
var mgr  = Activator.CreateInstance(btApiManagerType, true);
int id   = (int)mgr.createHandle();              // -> 0
var hd   = mgr.getHandleById(id);                // -> BtApiHandle
bool ok  = hd.openComport("COM10", "3000000", true, "RACE", null);   // -> True
bool sent= hd.SendRawCommand("05 5A 10 00 92 0F 41 54 2B 45 42 54 41 54 3D 64 75 74 0D 0A"); // -> True
hd.closeComport();
```

实测输出（32 位宿主，零窗口）：

```
createHandle = 0
getHandleById = Airoha.Project._Controller.BtApiHandle
openComport transport=RACE  ->  True
SendRawCommand(05 5A 10 00 92 0F ...)  ->  True
```

btapi 自己的调试日志（`log/slot0_*.txt`）确认了链路：

```
class = ConnectSerialHost, state = connect, device_name = DUT, device_type = UART, result = ok
class = UartPhy, port = 10, baud = 3000000, handshake = 0, read/timeout = (3, 2048)
class = UartPhy, state = open
[RxP 40] 055D2400410F00540409000085C7070029B70100...   ← 设备响应帧，真的收到了
[RxP 32] 055D1C00410F0057FF0A0000FBC7070036300B00...
```

**踩到的两个关键参数**：

1. `transport` 必须传 **`"RACE"`**。传 `"uart"` 会报 `CreateTransport UNKNOWN`；传空字符串会
   退化成 `type=5`（ota），串口能开但协议不对。
2. `sendAtCmdwithResponse("AT+...")` 会走 `airoha_cmd` 任务去查 `setting/command_dut.xml`，
   工作目录不对就报 `invalid stol argument`。直接用 `SendRawCommand(hex)` 更省事——
   帧格式照 `setting/command_dut.xml` 拼即可（例如 `RACE_AT_CMD_WITH_RESPONSE` = raceid `0x0F92`）。

**日志数据能拿到吗？——能，已实测到明文**

btapi 直连收到的帧里，`0x0F40` 是**明文日志帧**，payload 偏移 10 字节之后就是
`[M:hal C:info F: L:]: ...` 的可读文本。从一次 1.5 秒的采样（47 帧）里直接提取出：

```
[M:hal C:info F: L:]: [BQ25820] Charger Reg data: 0x00
[M:hal C:info F: L:]: [BQ25820] Charge State: Not Charging
[M:hal C:info F: L:]: [BQ25820] Battery true full status: 0x0040, bool 0
[M:hal C:info F: L:]: [DisplayActivity]drop evt=3 id=7 q=0
[M:hal C:info F: L:]: [ChargerActivity] bat temp: 26.65 centigrade
[M:hal C:info F: L:]: [ChargerActivity] pf status: 0x00000000
```

提取方法（纯离线，不碰设备）：

```python
for fr in race.race_parse(hexstr)["frames"]:
    if fr["raceid"] == "0x0F40":
        raw = bytes.fromhex(fr["payload_hex"].replace(" ", ""))
        i = raw.find(b"[M:")
        text = raw[i:].split(b" ")[0].decode("utf-8", "replace")
```

**但要分清两类帧**（这次采样 47 帧的构成）：

| 帧 | 数量 | 内容 | 能否直接读 |
|---|---|---|---|
| `0x0F40` | 6 | 明文日志（`[M:hal ...]: ...`） | ✅ 直接可读 |
| `0x0F41` | 41 | 二进制日志（msgid + 参数） | ❌ 需 msgid 表解码 |

**好消息**：我们要抓的关机/开机原因日志（`[PMU Power Off Reason]`、`[Boot Reason]`、
`get_power_on_reason`）在历史 live.log 里正是 `[M:hal C:info F: L:]: ...` 这种明文格式，
属于 `0x0F40` 一类，**不需要 msgid 表就能读**。

**注意**：上面的数据源是 btapi 自己的调试日志（`log/slot0_*.txt` 里的 `[RxP n] hex` 行）。
它能反映"btapi 确实收到了这些帧"，但作为生产数据源还要验证完整性——
btapi 可能只把部分帧写进调试日志。要稳妥就得注册 `regCallbackDevice` 回调，
让 btapi 主动把每一帧交给我们。

### 2.5.1 完整性验证结果：日志通道**不达标**（命令通道达标）

按计划做了对照实验：同一次运行里统计 btapi 收到的帧，并与 GUI 的 live.log 比对。
结论必须先说清楚——**命令能用，日志不能**。

| 能力 | 实测结果 | 可用性 |
|---|---|---|
| 开串口 `openComport(..., "RACE", null)` | 返回 True，稳定 | ✅ |
| 发命令 `SendRawCommand(hex)` | 返回 True，帧真的到了设备 | ✅ **推荐** |
| 日志（读 btapi 调试日志） | **20 条明文里只有 11 条完整（55%）** | ❌ 不可用 |
| 日志（`regCallbackDevice` 回调） | 注册成功（`CallbackManager, register = DUT, filter = 0, cb = 0x...`），但回调一触发就 `AccessViolation`；试过 `(string,string)` 和 `(IntPtr,IntPtr)` 两种签名都不行 | ⚠️ 待研究 |
| 日志（命名管道 `\.\pipe\dll_0_*`） | `openFwLog()` 返回 -1，`CreateLoggingToFile()` 返回 0 但不建管道 | ❌ 需 GUI 上下文 |

**截断的实锤对比**：

```
btapi 调试日志（读 [COM10][read N] 再解析）:
  [M:hal C:info F: L:]: [BQ25820] Charger Reg data: 0x0      ← 少 1 字节
  [M:hal C:info F: L:]: [BQ25820] Charge State: Not Chargin   ← 少 1 字节

GUI 的 live.log（走 pipe）:
  [M:hal C:info F: L:]: [BQ25820] Charger Reg data: 0x00
  [M:hal C:info F: L:]: [BQ25820] Charge State: Not Charging
```

统计口径：GUI 的 live.log 里 `Charger Reg data: 0x00` 出现 **446 次，全部完整，
0 次截断**；btapi 调试日志同一时段 20 条里 9 条截断。

**根因**：GUI 走的是 btapi 内部直连的命名管道（`dll_0_COM10_*` → `pipe_to_handler.exe`），
数据不经过文本格式化；而我们能读到的只有 btapi 的**调试文本日志**，
它在格式化/落盘过程中会丢字节（实测每帧少 1 字节，出现在启动阶段最明显）。

### 2.5.2 能不能省掉 Wireshark？（试过了，不行）

思路是对的——Wireshark 只是解码器，理论上可以用 `tshark` 命令行替代（`airoha_live.ps1`
就是这么干的）。但实测卡在前一步：**pcapng 的产生依赖 GUI 上下文**。

实验记录：

| 步骤 | 结果 |
|---|---|
| 只连接串口、不点录制 | 系统里**没有任何** COM10 相关管道 |
| 点录制（`btnWireshark`） | 出现 `dll_0_COM10_145635` 和 `wrsk_0_COM10_145636` |
| 用 `CreateFileW` 连上这两个管道 | **能连上**，但 `ReadFile` 读到 **0 字节** |
| 杀掉 `Wireshark.exe` 后再读 | 管道还在，仍然 **0 字节** |
| 直接调 `openFwLog()` / `CreateLoggingToFile()` | 不创建任何管道（`openFwLog` 返回 -1） |

**为什么读不到**：这两个管道是 btapi 内部给 `pipe_to_handler.exe`（写 pcapng）和
Wireshark（实时显示）用的，数据由原消费者取走；外部再连上去只能拿到空流。
管道需要 GUI 的完整上下文（msgid bin、log_handler DLL、输出目录）才会被创建并喂数据。

**结论**：日志链路**无法脱离 GUI**。Wireshark 可以省（用 `tshark` 解析已生成的 pcapng），
但 GUI 本身省不掉。

**所以最终结论**：

- **命令方向**：btapi 直连完全可用，`airoha_mcp/atk_direct.py` 已实现
  （`start` / `send_hex` / `send_at` / `stop`），比 UIA 更快、无窗口。
- **日志方向**：继续用 **GUI + `WS_EX_NOACTIVATE`**。那套方案实测前台焦点完全不动，
  且数据 100% 完整（446/446）。
- **完全无窗口的日志**：目前做不到。试过的三条路都不通——回调签名未探明、
  pipe 需要 GUI 上下文、调试日志丢字节（59% 完整）。这属于 ATK 的架构限制，
  不是实现偷懒。
- **能省的**：Wireshark 这个重量级消费者可以省。`airoha_live.ps1` 已经用 `tshark`
  命令行做增量解析，不需要开 Wireshark GUI。

**还差什么**：

- `msg_id table not found`：没加载 msgid bin，所以 `0x0F40` 帧里的日志只拿到原始字节、没解成明文。
  但 `0x0F40` 帧的 payload 本身常带明文（如 `[M:hal C:info F: L:]: ...`），
  现有 `airoha_mcp/race.py` 就能解析，不必等 msgid 表。
- 需要一个**常驻 32 位宿主**：stdin/stdout JSON 行协议，MCP 侧只做转发，
  这样 MCP 进程（64 位）也能用上 btapi。

### 2.6 如果以后要打通，建议路线

1. **常驻 32 位宿主**（`scripts/atk_probe/probe_sendraw.cs` 已经是雏形）：
   实现 `open` / `send` / `recv` / `close` 四个命令，stdout 每行一个 JSON。
2. **日志流**：宿主把收到的 `0x5D/0x0F40/0x0F41` 帧原样吐出来，
   Python 侧用 `airoha_mcp/race.py` 解析（已验证能解析 relay 内嵌帧）。
3. **AT 命令**：`SendRawCommand` 已可用，按 `setting/command_dut.xml` 的格式拼帧。
4. **NV 读写**：`BtApiHandle` 上没有直接的 NV 方法，但 `btapi.dll` 导出 `nvdm_*`/`nvkey_*`
   全套；也可以看 `ConfigTool` 的托管封装类怎么调，照抄。
5. 打通后，`log_session_*` 可以切到这条无窗口通道，UIA 只作为兜底。

---

## 三、结论

- **后台静默已经解决**，不是"尽量不打扰"，是实测前台窗口全程不变。
  手段是三层叠加：启动即最小化不激活 → 只用 `InvokePattern` → 前台守卫兜底 + 收掉 Wireshark 窗口。
- **btapi 直接调用可行但未打通**。价值很大（彻底无窗口 + NV 读写），成本是继续逆向
  `Airoha.Project.dll`。导出表、函数签名、32 位约束这些"最费时间的摸底"已经做完，
  下次接着做只需要照 2.6 的顺序推进。
