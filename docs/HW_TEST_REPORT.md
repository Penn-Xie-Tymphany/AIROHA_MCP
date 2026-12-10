# 硬件联调实测记录：重启指令 → 关机/开机原因日志

一次端到端实测，验证 MCP 工具链能否覆盖"下发重启 + 抓取原因日志"这条真实场景。
结论 **PASS**。本文记录可复现的事实，避免以后再踩同样的坑。

## 1. 目标

1. 通过本仓库的封装向设备（COM10，USB-Enhanced-SERIAL CH9111，3000000 baud）发送重启帧
2. 抓取设备上报的**关机原因**与**开机原因**

## 2. 结果

### 2.1 发送与应答

| 项 | 值 |
|---|---|
| TX | `05 5A 03 00 11 11 01` |
| 解析 | type=`0x5A`（Command Needs Response），raceid=`0x1111`（PMU 电源模式），payload=`01` |
| RX | `05 5B 03 00 11 11 00` |
| 解析 | type=`0x5B`（Response），同 raceid，payload=`00` = 成功 |

### 2.2 抓到的原因日志

来源：`Airoha LOG 工具 → Wireshark(定制 dissector) → pcapng → legacy\airoha_live.ps1 → live.log`

**关机原因**

```
11:08:43.992597 | MCU | #2912 | [M:hal C:info F: L: ]: [PMU_BASIC] get_power_off_reason: OFF_MODE
11:08:44.075223 | MCU | #3011 | [M:hal C:info F: L:]: [PMU Power Off Reason]:0,NO PWR OFF
```

**开机原因**

```
11:08:44.033776 | MCU | #2953 | [M:hal C:info F: L: ]: [PMU_BASIC] get_power_on_reason: REGEN_PON
11:08:44.075234 | MCU | #3012 | [M:hal C:info F: L:]: [PMU Power On Reason]:1,UNKNOWN
```

**Boot Reason**

```
11:08:44.075257 | MCU | #3017 | [M:hal C:info F: L:]: [Boot Reason]:NORMAL
11:08:44.075266 | MCU | #3018 | [M:hal C:info F: L: ]: [Boot Reason Flag]:0x0,0x0
```

对比历史"插充电器开机"的记录（`CHG_PON` / `CHARGER INSERTION IN EOC`），
本轮是软件 PMU 重启，所以是 `REGEN_PON` / `UNKNOWN` —— 语义正确，属预期差异。

## 3. 三条必须知道的拓扑约束

实测中撞到的，记下来省时间：

1. **物理串口独占**。COM10 同一时刻只能被一个进程打开。要抓日志就得让 LOG 工具独占它。
2. **镜像口是只读的**。`serial_bridge` 的 `--log`（COM12↔COM4）只把设备响应写出去，
   **丢弃** LOG 工具写来的字节。所以 LOG 工具连 COM4 时握手包发不出去、pcapng 是空的。
   模式 B 适合"我们的工具发命令、LOG 工具只听"，不适合"LOG 工具自己要握手"。
3. **LOG 工具独占 COM10 时，命令从 GUI 的 Raw Command 输入框发**（控件 `tbxInputCmd` + `btnSendCmd`）。
   这是本次成功的路径：LOG 工具连 COM10 → 开 Wireshark 录制 → GUI 输入 `05 5A 03 00 11 11 01` → 发送。

## 4. 从这次实测修掉的 MCP 缺陷

| 缺陷 | 修法 |
|---|---|
| `log_start` 只找 `ai_live_log\start_ai_live.bat`（实际只在 `legacy\`），直接不可用 | 改为优先包装 `legacy\airoha_live.ps1`，回退旧的 bat |
| `legacy\airoha_live.ps1` 用 `Split-Path -Parent $MyInvocation.MyCommand.Path` 推 `ToolRoot`，在 `legacy\` 下会算成 `ai_live_log`，`tshark.exe` / `log\` 路径全错，一行都解析不出 | 不修改官方文件：在工作区 `.runtime\` 生成副本，把 `$Root` 钉到 `ai_live_log`、`$ToolRoot` 钉到 ATK |
| 副本写成无 BOM 的 UTF-8 → PowerShell 5.1 按 GBK 解析中文注释，报 `TerminatorExpectedAtEndOfString` | 副本必须 `utf-8-sig` 写入 |
| `log_stop` 只 terminate powershell，留下 tshark 孤儿 | 改按进程树 `kill_tree` |

## 5. 复现步骤

```powershell
$ATK = 'D:\work\airoha_all\AB157x_Airoha_Tool_Kit(ATK)_v5.2.0.2'

# 1) 打开 LOG 工具，选 COM10 → Connect → 点 Wireshark 录制
python -c "from airoha_mcp import toolkit; print(toolkit.toolkit_launch('logging_tool'))"

# 2) 起旁路解析（MCP 会自己生成修正版脚本，输出到 ai_live_log\live.log）
python -c "from airoha_mcp import live_log; print(live_log.log_start())"

# 3) 在 LOG 工具的 Raw Command 输入框发送重启帧
#    05 5A 03 00 11 11 01

# 4) 读原因日志
python -c "from airoha_mcp import live_log; import json; print(json.dumps(live_log.log_search('power_off_reason|power_on_reason|Boot Reason', 200), ensure_ascii=False, indent=1))"

# 5) 收尾
python -c "from airoha_mcp import live_log; print(live_log.log_stop())"
```

纯命令侧探活/发送（模式 A，不抓日志时）：

```python
from airoha_mcp import race
race.device_send_at(at="AT+EBTAT=dut", com="COM10", read_back_ms=3000)
race.device_send_raw(hex="055a02001606", com="COM10", read_back_ms=8000)  # 真 reboot
# 注意：055a0300111101 是 0x1111 PMUOFF_MODE（关机），发完设备不会自己起来
```

## 6. 已知限制

- `race.device_send_raw` 的长窗口读回能抓到 `0x0F41` 之类的原始日志帧，但**解不出明文**——
  需要官方 dissector（msgid bin）。要看明文必须走 LOG 工具 + tshark 旁路。
- LOG 工具偶发提示 msgid bin 时间与设备不一致（版本号相同），此时部分日志仍可解，但可能有缺失。
- `log_start` 只负责解析，**不负责开串口**；LOG 工具没在录时启动了也没有新内容。
