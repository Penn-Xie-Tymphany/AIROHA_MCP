# AIROHA MCP

把 AIROHA 官方调试工具（ATK Toolkit / Flash Tool / Logging Tool / Console）包成 MCP 工具，
让 Claude Code、Cursor 或其它 MCP 客户端在 **AIROHA SDK 项目里**直接完成
「编译 → 烧录 → 抓日志 → 看设备怎么处理指令」的闭环。

**不开窗口、不抢焦点**：GUI 全程最小化且永不激活，你可以边打字边让 AI 干活。

---

## 一句话安装

把下面这段**整段复制给你的 AI Agent**：

> 帮我把 AIROHA MCP 装到本机。**这个工具是给 AIROHA SDK 项目用的，必须在 SDK 项目目录里安装。**
>
> 1. 先确认当前目录是 AIROHA SDK 项目：有 `build.sh` 和 `out/` 目录，
>    且 `mcu/`、`common/`、`dsp/` 至少有一个。**不是的话先问我项目在哪**，
>    用 `--project "项目路径"` 指定，不要在项目外装。
> 2. 克隆仓库（**优先 SSH**，HTTPS 在没配凭据时会要求登录）：
>    `git clone git@github.com:Penn-Xie-Tymphany/AIROHA_MCP.git <你选的路径>/airoha-mcp`
>    没有 SSH key 就用 HTTPS：`git clone https://github.com/Penn-Xie-Tymphany/AIROHA_MCP.git <路径>/airoha-mcp`
> 3. 先帮我找到本机跑 MCP server 的 **Windows Python**（在 Windows 上 `where python`，
>    或找 `AppData/Local/Programs/Python/`、Anaconda、公司自带发行版等）。
>    **排除 `WindowsApps` 下的 python.exe —— 那是商店 stub，不是真解释器。**
> 4. 在**项目目录**里运行：
>    `python <clone下来的路径>/scripts/install.py --windows-python "<上一步的路径>"`
>    - 它会自动找 ATK（含 `Airoha.Tool.Kit.exe`）和 Flash Tool（含 `AIROHA_Flash_Tool.exe`）
>    - **两个都找不到、或只找到一个，它会直接终止**（退出码 2/3），不会装半残
>    - 找不到时用 `--atk "路径"` / `--flash "路径"`，或设环境变量 `AIROHA_TOOL_ROOT`
> 5. 脚本会打印**两套配置**：Cursor/Claude Desktop 用第一套（Windows 路径），
>    WSL 客户端用第二套。按我用的客户端选一套加进去，重启客户端
> 6. 确认自检输出 `SMOKE PASS`（脚本会用同一个 Windows Python 跑）
> 7. 最后跑一次 `sdk_sync` 工具，把 SDK 编译产物接到 ATK 和 Flash Tool 上
>
> 中途报错就把完整错误贴给我。

## 一句话更新

> 帮我把 AIROHA MCP 更新到最新：`cd <clone下来的路径> && python scripts/update.py`
>
> 它会拉代码、升级依赖、检查注册表、跑自检。提示有本地改动时先告诉我改了什么。

只查不更：`python scripts/update.py --check`

> 不做自动更新。什么时候更新由你决定，避免用到一半被换掉。

---

## 平台支持

| 场景 | 支持 | 说明 |
|---|---|---|
| Windows（项目 + 工具都在 Windows） | ✅ 完整 | 推荐用法 |
| WSL 里的项目 + Windows 工具 | ✅ 完整 | 产物复制到 `_mcp_sync`，路径自动转换 |
| WSL 里跑 MCP server | ❌ | 日志会话 / GUI 发令依赖 Windows COM（UIA），WSL Python 跑不了 |

**Python 版本**：3.10 ~ 3.14 实测可用（3.14.3 是当前主力环境）。

**关键**：`install.py` 可以在 WSL 里跑（做项目检测和产物同步），但 **MCP server 必须用
Windows Python 启动**。安装脚本会自动探测 Windows Python；找不到时会打印占位符并提示
用 `--windows-python` 指定。

```bash
# WSL 里安装时显式指定 Windows Python
python3 scripts/install.py --windows-python /mnt/c/Users/<你>/.../python.exe
```

WSL 下 `powershell` / `tasklist` 会自动用绝对路径调用（`/mnt/c/Windows/System32/...`），
不依赖 PATH 里有没有 Windows 目录。

## 前置条件

| 项 | 要求 |
|---|---|
| 系统 | Windows 10/11（ATK 只有 Windows 版） |
| Python | 3.10+ |
| **项目** | **必须在 AIROHA SDK 项目内安装**（有 `build.sh` + `out/`） |
| 官方工具 | ATK（含 `Airoha.Tool.Kit.exe`）**和** Flash Tool（含 `AIROHA_Flash_Tool.exe`） |

工具装在哪个盘、哪个目录都行，`install.py` 会按
「环境变量 → 项目同级/父级 → 用户目录 → 各盘符常见位置」的顺序找，
找不到会直接终止并告诉你怎么指定。

---

## 编译 → 烧录 → 抓日志（闭环）

**产物会先复制到工具目录下的 `_mcp_sync/`，官方工具指向的是这份副本。**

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

用法（在项目里，路径随便哪种写法）：

```python
sdk_detect()                                    # 确认是 AIROHA SDK 项目
sdk_artifacts()                                 # 看产物在哪（自动取最近编译的 profile）
sdk_sync("D:/work/airoha-sdk-5xy")              # Windows 路径
sdk_sync("/mnt/d/work/airoha-sdk-5xy")          # WSL 挂载路径（自动转盘符）
sdk_sync("/home/you/airoha-sdk-5xy")            # WSL 内部路径（自动转 UNC）
sdk_sync()                                      # 省略则用当前工作目录
```

`sdk_sync` 支持三种路径形式，会自动规范化：

| 输入 | 实际访问 |
|---|---|
| `D:/work/airoha-sdk-5xy` | 直接用 |
| `/mnt/d/work/airoha-sdk-5xy` | → `D:/work/airoha-sdk-5xy` |
| `/home/you/airoha-sdk-5xy` | → `//wsl.localhost/<distro>/home/you/airoha-sdk-5xy` |

接好之后：

```python
flash_run()                                   # 烧录（用 _mcp_sync 里的固件）
log_session_start(port="COM10")               # 抓日志，直接是明文（msgid bin 已接）
m = log_mark("before")
atk_send_via_gui("AT+EBTAT=dut", page="at")   # 发指令，返回 "OK

"
log_slice(m["offset"], keywords=["atci", "dut", "race_tx"])   # 看设备怎么处理的
log_session_stop()
```

> **每次重新编译后重跑一次 `sdk_sync`** 即可，项目路径变了也不用改配置。
> ATK 需要重开 Logging Tool 才生效；Flash Tool 每次启动会重读 `Config.ini`。
> `sdk_sync` 只改配置文件里的三行路径，不动其它内容；内容没变就不落盘。

## 能做什么

| 类别 | 能力 |
|---|---|
| **SDK 闭环** | 项目识别、产物发现（msgid bin / 烧录配置）、一键接到官方工具 |
| **日志** | 一键起日志会话（自动开 LOG 工具、连串口、开录制、起旁路解析）；关键词等待；按偏移定范围截取；全文件搜索（95MB 约 0.7 秒） |
| **指令** | 通过 LOG 窗口发 AT / Raw RACE 帧；btapi 直连通道（5ms 发一帧）；独立 inject 通道 |
| **烧录** | 起官方 Flash Tool 流程、读烧录结果、读失败摘要、写 `Config.ini` |
| **设备** | 串口枚举、AT/Raw 命令目录、RACE 帧本地解析与构造、设备探活 |
| **NV / Console** | `Airoha.Console.exe` 的 FOTA 打包、`mp_flow`、专家级直通调用 |
| **注册表** | 手动登记/切换官方工具目录，支持多版本共存 |

工具清单见 [docs/MCP_TOOLS.md](docs/MCP_TOOLS.md)（52 个）。

---

## 客户端配置（两套）

`install.py` 会同时打印两套，**按你用的客户端选一套**：

### Cursor / Claude Desktop（Windows 宿主）—— 公司常用，优先这套

```json
{
  "mcpServers": {
    "airoha": {
      "command": "C:\Users\<你>\...\python.exe",
      "args": ["D:\tools\airoha-mcp\airoha_mcp\server.py"]
    }
  }
}
```

### WSL 里的客户端

```json
{
  "mcpServers": {
    "airoha": {
      "command": "/mnt/c/Users/<你>/.../python.exe",
      "args": ["D:\tools\airoha-mcp\airoha_mcp\server.py"]
    }
  }
}
```

> **关键区别**：`command` 由"谁启动 server"决定——Cursor 是 Windows 进程，必须用
> `C:\...`；WSL 客户端用 `/mnt/c/...`。而 `args` 永远是 **Windows 路径**
> （参数传给 Windows Python，`/mnt/d/...` 它认不出）。

已实测：两套配置都能正常 `initialize` / `tools/list` / `tools/call`。

---

## 设计约束（踩过的坑）

- **官方工具只登记、只调用**，不修改、不移动。`sdk_sync` 只改配置文件里的三行路径
- **窗口永不激活**：`WS_EX_NOACTIVATE` + `SW_SHOWMINNOACTIVE`，`InvokePattern` 代替 `Click`
- **Wireshark 省不掉**：它是 pcapng 的必需消费者（杀掉后日志立即停止），只能最小化
- **btapi 直连只能发命令，不能抓日志**：调试日志会丢字节（59% 完整），回调签名未探明
- **重启帧是板级语义**：默认 `null`，`0x1111` 是关机不是重启（见 [docs/TOOLDIRS.md](docs/TOOLDIRS.md)）

完整记录见 [docs/ATK_SILENT_AND_DIRECT_API.md](docs/ATK_SILENT_AND_DIRECT_API.md)。

---

## 文档

| 文档 | 内容 |
|---|---|
| [docs/MCP_TOOLS.md](docs/MCP_TOOLS.md) | 52 个工具的完整参数/返回说明 |
| [docs/TOOLDIRS.md](docs/TOOLDIRS.md) | 工具目录注册表、串口模式、重启帧配置 |
| [docs/REGISTER.md](docs/REGISTER.md) | 各 MCP 客户端的配置写法 |
| [docs/ATK_GUI_AUTOMATION.md](docs/ATK_GUI_AUTOMATION.md) | UIA 自动化：控件表 + 8 个坑 |
| [docs/ATK_SILENT_AND_DIRECT_API.md](docs/ATK_SILENT_AND_DIRECT_API.md) | 静默方案 + btapi 直连调研 |
| [docs/HW_TEST_REPORT.md](docs/HW_TEST_REPORT.md) | 硬件实测记录（重启原因日志） |
| [docs/WSL_COMPAT_FIXES.md](docs/WSL_COMPAT_FIXES.md) | WSL 真实环境 7 个问题的根因与修复 |

---

## 目录

```
airoha_mcp/          MCP 服务端与工具封装
  sdk.py             SDK 项目识别 + 产物发现 + 交付
  window_guard.py    窗口守卫（压 Wireshark / 点弹窗）
config/tooldirs.json 官方工具目录注册表（install.py 生成）
scripts/install.py   一键安装（项目门槛 + 路径探测 + 生成配置）
scripts/update.py    手动更新（拉代码 + 依赖 + 自检）
scripts/mcp_smoke.py stdio 冒烟测试（不操作硬件）
scripts/atk_probe/   ATK 原生接口探测工具（32 位）
docs/                文档
```
