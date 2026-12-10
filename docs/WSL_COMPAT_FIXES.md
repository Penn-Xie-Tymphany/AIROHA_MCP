# 真实环境测试问题修复记录

用户在真实环境（WSL 里跑项目、Windows 上装工具）测试后反馈了 7 个问题，本文记录根因与修复。

## 1. HTTPS clone 要登录

**现象**：`could not read Username for 'https://github.com'`

**修复**：README 的安装提示词改为优先 SSH，并说明没 key 时用 HTTPS。

```
git clone git@github.com:Penn-Xie-Tymphany/AIROHA_MCP.git <路径>/airoha-mcp
```

## 2. WSL 下 `detect_project` 路径不可见

**现象**：`/home/...` 被转成 `//wsl.localhost/...`，Linux 的 pathlib 判定目录不存在，安装退出码 2。

**根因**：原来的 `normalize_path` 是"一律转成 Windows 形式"，但**读文件必须用当前 Python
能打开的形式**——WSL 里的 Python 打不开 UNC，Windows 里的 Python 打不开 `/home`。

**修复**：拆成两个函数，职责分开：

| 函数 | 用途 | WSL Python | Windows Python |
|---|---|---|---|
| `normalize_path()` | **读文件**（本机 Python 能打开） | `/home/x` 原样；`D:/x` → `/mnt/d/x`；UNC → `/home/x` | `/mnt/d/x` → `D:/x`；`/home/x` → `//wsl.localhost/<distro>/home/x` |
| `as_windows_path()` | **写 INI**（Windows 工具能读） | `/mnt/d/x` → `D:\x`；`/home/x` → `\\wsl.localhost\<distro>\home\x` | 同左 |

实测（WSL Python）：
```
normalize_path('/home/pennxie')      -> /home/pennxie            ✅ 可访问
normalize_path('D:/work/airoha-sdk-5xy') -> /mnt/d/work/airoha-sdk-5xy  ✅
as_windows_path('/mnt/d/work/x')     -> D:\work\x                ✅
```

## 3. 自动扫不到 ATK / Flash Tool

**现象**：WSL 下候选根用的是 `D:/airoha_all` 这类盘符，Linux 看不到。

**修复**：`candidate_roots()` 按平台分支：

| 平台 | 候选根 |
|---|---|
| Windows | `C:/airoha_all`、`D:/airoha_all`、… |
| WSL | `/mnt/c/airoha_all`、`/mnt/d/airoha_all`、`/mnt/<drive>/work/airoha_all`、… |

实测：WSL 下自动扫到 `/mnt/d/work/airoha_all/AB157x_...` 与 `Airoha_Flash_Tool_v1.1.8.0`。

## 4. 系统 Python 禁 pip（PEP 668）

**现象**：`pip install` 失败，冒烟缺 `mcp`。

**修复**：`ensure_deps()` 检测到 `externally-managed` / `PEP 668` 时**自动建 `.venv`** 并装进去，
同时提示"MCP 配置里的 command 要指向 venv 的 python"。

## 5. WSL 找不到 `powershell` / `tasklist`

**现象**：`serial_list` 报 `找不到程序: powershell`。

**根因**（实测）：WSL 的 `PATH` 里**没有** `/mnt/c/Windows/...`（`appendWindowsPath` 被关），
所以 `powershell.exe` 也找不到；但**绝对路径可用**。

**修复**：`util.win_bin()` 在 WSL 下返回**绝对路径**：

```python
_WSL_WIN_BINS = {
    "powershell": "/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe",
    "tasklist":   "/mnt/c/Windows/System32/tasklist.exe",
    "taskkill":   "/mnt/c/Windows/System32/taskkill.exe",
    "cmd":        "/mnt/c/Windows/System32/cmd.exe",
    ...
}
```

所有调用点（`flash.py` / `live_log.py` / `atk_ui.py` / `window_guard.py` / `util.py`）统一改用它。

实测（WSL Python）：`serial_list()` 返回 7 个串口（含 COM10）。

## 6. `sdk_sync` 写进 INI 的路径 Windows 读不懂

**现象**：若写 `/mnt/d/...`，ATK / Flash Tool 打不开。

**修复**：`sync_msgid_bins()` / `sync_flash_cfg()` 写 INI 前统一走 `as_windows_path()`，
并跟随原文件的分隔符风格（ATK 用 `\`，Flash Tool 用 `/`）。

实测写入结果：
```ini
# ATK logging.ini
msgid_logbin0_history0=D:\work\airoha_all\...\_mcp_sync\mcu_log_str.bin
# Flash Tool Config.ini
cfg_path=D:/work/airoha_all/.../_mcp_sync/download/flash_download.cfg
```

## 7. 日志会话 / GUI 发令依赖 Windows COM

**现象**：WSL Python 跑 `log_session_start` / `atk_send_via_gui` 报
`COM technology not available`（`uiautomation` 需要 Windows COM）。

**结论：这是架构限制，不是 bug。** ATK 的 GUI 自动化只能跑在 Windows Python 上。

**处理**：
1. `install.py` 在 WSL 下会**自动探测 Windows Python**（扫 `AppData/Local/Programs/Python/`、
   `anaconda3`、`miniconda3`，并**排除 WindowsApps 下的 Store stub**——那个是假的，运行会弹商店）。
2. 找不到时**打印占位符**并提示用 `--windows-python` 指定，不会生成一个跑不了的配置。
3. 生成的配置里 `command` 用 WSL 路径（`/mnt/c/.../python.exe`，WSL 用它启动），
   `args` 用 **Windows 路径**（`D:\...\server.py`，参数传给 Windows 进程）。
4. README 增加"平台支持"表，明确写清 `WSL 里跑 MCP server ❌`。

**WSL 里能用的替代通道**（不需要 Windows COM）：

| 能力 | WSL 可用 | 通道 |
|---|---|---|
| 项目检测 / 产物发现 / `sdk_sync` | ✅ | 纯文件操作 |
| 串口枚举 | ✅ | `powershell.exe` 绝对路径 |
| 发 AT / RACE 指令 | ✅ | `airoha_inject.exe`（`device_send_at`） |
| 烧录 | ✅ | `auto_flash.ps1`（`powershell.exe`） |
| **日志会话（UIA 开 GUI）** | ❌ | 需 Windows Python |
| **GUI 发令（UIA）** | ❌ | 需 Windows Python |

---

## 修复后的验证矩阵

| 场景 | 验证结果 |
|---|---|
| Windows 下 `install.py` | 自动扫到 ATK/Flash，配置指向当前 Python ✅ |
| WSL 下 `install.py`（无 `--windows-python`） | 扫到 ATK/Flash，配置打印占位符 + 提示 ✅ |
| WSL 下 `install.py --windows-python` | 配置正确指向 Windows Python ✅ |
| WSL 下 `serial_list` | 7 个串口 ✅ |
| WSL 下 `sdk_sync` | 产物复制 + INI 写 Windows 路径 ✅ |
| 三种路径形式（`D:/`、`/mnt/d/`、`/home/`） | `normalize_path` / `as_windows_path` 均正确 ✅ |

---

# 第二轮：MCP 开发者视角的 5 个兼容性问题

## 8. Windows Python 探测覆盖不够

**反馈**：`install.py` 只扫 `AppData\Local\Programs\Python`、Anaconda/Miniconda、`C:\Python*`，
而实际可用的是 `...\.workbuddy\binaries\python\versions\3.14.3\python.exe`，探测失败。

**用户明确要求：不要自己扫描** —— 让 AI Agent 或用户提供。

**修复**：
- 删掉所有自动扫描逻辑
- 规则变成三条：① 显式传 `--windows-python` 就用它；② Windows 上跑就是当前 Python；
  ③ WSL 上跑返回 None，由调用方提示用户/Agent 提供
- 保留 `is_stub_python()`：如果给的路径含 `WindowsApps`，明确拒绝并说明是商店 stub

## 9. WSL 下生成的 command 不适合 Cursor

**反馈**：WSL 里生成 `/mnt/c/.../python.exe`，但 Cursor 桌面端跑 MCP 需要 `C:\...\python.exe`。

**修复**：`mcp_configs()` 同时生成两套并打印：

| 配置 | command | args |
|---|---|---|
| `cursor_windows`（Cursor/Claude Desktop） | `C:\...\python.exe` | `D:\...\server.py` |
| `wsl_client`（WSL 里的客户端） | `/mnt/c/.../python.exe` | `D:\...\server.py` |

README 的客户端章节也改成两套并列，Cursor 那套放前面并标注"公司常用，优先这套"。

## 10. 注册表在 WSL 安装时写入 /mnt/d/...

**反馈**：server 用 Windows Python 跑时，`Path(...).is_dir()` 判成不存在，冒烟出现
`dirs=2 但 flash=no / live=no`。

**修复**：`write_registry()` 里 `path` / `roots` / `active` **一律存 Windows 路径**
（`as_windows_path()` 转换）。理由：注册表的消费者是 Windows 上的 server。

实测：WSL 里安装后注册表是 `D:\work\airoha_all\...`，Windows Python 跑冒烟
`flash=yes live=yes`。

## 11. WSL 上自检仍用 Linux Python

**反馈**：依赖装到 Windows Python 后，smoke 仍用 `sys.executable`（WSL），
报 `No module named 'mcp'`。

**修复**：
- `run_smoke(python_exe)` 参数化，`main` 里传 `win_py`
- **脚本路径也转**：给 Windows Python 传 `/mnt/d/.../mcp_smoke.py` 它打不开，
  要传 `D:\...\mcp_smoke.py`
- 结尾的"自检/更新"提示同样用 Windows 路径

实测：WSL 里 `install.py --windows-python ...` 输出 `SMOKE PASS`。

## 12. 依赖失败仍报"安装完成"

**反馈**：pip 失败也继续写配置，容易半残。

**修复**：`ensure_deps()` 失败时 `main` 直接 `return 5`：

```
[X] 依赖没装好，已终止（避免装出一个跑不起来的配置）。
    修好 pip/网络后重跑，或用 --skip-deps 跳过（之后自己装）。
```

## 13. Python 3.14 支持矩阵

README 平台支持表补充：**3.10 ~ 3.14 实测可用（3.14.3 是当前主力环境）**。

---

## 第二轮验证矩阵

| 场景 | 结果 |
|---|---|
| Windows 下 `install.py` | 双配置输出，注册表 Windows 路径，`flash=yes live=yes` ✅ |
| WSL 下无 `--windows-python` | 提示用户提供 + 占位符，不生成跑不了的配置 ✅ |
| WSL 下带 `--windows-python` | 双配置正确，自检用 Windows Python，`SMOKE PASS` ✅ |
| WSL 安装后注册表 | `D:\...` 形式，Windows Python 能正确读 ✅ |
| `--windows-python` 传 WindowsApps stub | 明确拒绝并说明原因 ✅ |
| 依赖失败 | 退出码 5，不再"假装成功" ✅ |
