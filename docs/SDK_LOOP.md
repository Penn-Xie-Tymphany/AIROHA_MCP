# SDK 闭环：编译 → 烧录 → 抓日志

## 产物怎么接过去

**产物先复制到工具目录下的 `_mcp_sync/`，官方工具指向这份副本。**

为什么复制而不是直接指过去：项目可能在 WSL 内部（`/home/...`），Windows 工具访问不了；
而且项目路径会随分支/版本变，工具配置不该跟着变。

```
<ATK 目录>/_mcp_sync/
├── mcu_log_str.bin          ← 从 out/<profile>/debug/ 复制
├── dsp0_log_str.bin         ← 同上
├── download/                ← 整个目录复制（flash_download.cfg 引用同目录的 bin）
│   ├── flash_download.cfg
│   ├── bootloader.bin
│   └── ...
└── manifest.json            ← 记录来源项目 / 时间 / commit
```

对应关系：

| `_mcp_sync/` 里的文件 | 接到哪 |
|---|---|
| `mcu_log_str.bin` | ATK `logging.ini` 的 `msgid_logbin0_history0` |
| `dsp0_log_str.bin` | ATK `logging.ini` 的 `msgid_logbin1_history0` |
| `download/flash_download.cfg` | Flash Tool `Config.ini` 的 `cfg_path` |

`sdk_sync` 只改这三行路径，不动其它内容；内容没变就不落盘。

## 用法

```python
sdk_detect()                                    # 确认是 AIROHA SDK 项目
sdk_artifacts()                                 # 看产物在哪（自动取最近编译的 profile）
sdk_sync("D:/work/airoha-sdk-5xy")              # Windows 路径
sdk_sync("/mnt/d/work/airoha-sdk-5xy")          # WSL 挂载路径（自动转盘符）
sdk_sync("/home/you/airoha-sdk-5xy")            # WSL 内部路径（自动转 UNC）
sdk_sync()                                      # 省略则用当前工作目录
```

> 扫描这一步交给 Agent 或用户：`sdk_artifacts` 只报它找到的，不确定就把列表给用户确认。

接好之后：

```python
flash_run()                                   # 烧录（用 _mcp_sync 里的固件）
log_session_start()                           # 抓日志，直接是明文（msgid bin 已接）
m = log_mark("before")
atk_send_via_gui("AT+EBTAT=dut", page="at")   # 发指令，返回 "OK
"
log_slice(m["offset"], keywords=["atci", "dut", "race_tx"])   # 看设备怎么处理的
log_session_stop()
```

> **每次重新编译后重跑一次 `sdk_sync`** 即可，项目路径变了也不用改配置。
> ATK 需要重开 Logging Tool 才生效；Flash Tool 每次启动会重读 `Config.ini`。

## 能力总览

| 类别 | 能力 |
|---|---|
| **SDK 闭环** | 项目识别、产物发现（msgid bin / 烧录配置）、一键接到官方工具 |
| **日志** | 一键起日志会话（自动开 LOG 工具、连串口、开录制、起旁路解析）；关键词等待；按偏移定范围截取；全文件搜索（95MB 约 0.7 秒） |
| **指令** | 通过 LOG 窗口发 AT / Raw RACE 帧；btapi 直连通道（5ms 发一帧）；独立 inject 通道 |
| **烧录** | 起官方 Flash Tool 流程、读烧录结果、读失败摘要、写 `Config.ini` |
| **设备** | 串口枚举与分类、AT/Raw 命令目录、RACE 帧本地解析与构造、设备探活 |
| **NV / Console** | `Airoha.Console.exe` 的 FOTA 打包、`mp_flow`、专家级直通调用 |
| **注册表** | 手动登记/切换官方工具目录，支持多版本共存 |

逐个工具的参数和返回见 `docs_read("mcp_tools")`。

## 设计约束（踩过的坑）

- **官方工具只登记、只调用**，不修改、不移动。`sdk_sync` 只改配置文件里的三行路径
- **窗口永不激活**：`WS_EX_NOACTIVATE` + `SW_SHOWMINNOACTIVE`，`InvokePattern` 代替 `Click`
- **Wireshark 省不掉**：它是 pcapng 的必需消费者（杀掉后日志立即停止），只能最小化
- **btapi 直连只能发命令，不能抓日志**：调试日志会丢字节（59% 完整），回调签名未探明
- **重启帧是板级语义**：默认 `null`，`0x1111` 是关机不是重启
- **猜不出来的就问用户**：串口、重启帧这类只有人知道的信息，工具返回 `needs_user_input: true` 并停下，不硬试

完整调研记录见 `docs_read("atk_silent_and_direct_api")`。
