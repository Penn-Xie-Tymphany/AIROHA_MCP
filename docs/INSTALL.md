# 安装细节

`install.py` 一条命令做完：项目门槛检查 → 依赖 → 找官方工具 → 探测串口 → 写注册表 → 打印客户端配置。

```bash
python scripts/install.py [--project <SDK项目>] [--windows-python <python.exe>]
                          [--atk <ATK目录>] [--flash <Flash目录>] [--port COMx] [--print-only]
```

## 前置条件

| 项 | 要求 |
|---|---|
| 系统 | Windows 10/11（ATK 只有 Windows 版） |
| Python | 3.10 ~ 3.14（3.14.3 是当前主力） |
| **项目** | **必须在 AIROHA SDK 项目内**：有 `build.sh` + `out/`，且 `mcu/`、`common/`、`dsp/` 至少一个 |
| 官方工具 | ATK（含 `Airoha.Tool.Kit.exe`）**和** Flash Tool（含 `AIROHA_Flash_Tool.exe`） |

不在 SDK 项目里跑 → 第 1 步直接拒绝（退出码 2），不会装半残。
工具装在哪个盘都行，按「环境变量 → 项目同级/父级 → 用户目录 → 各盘符常见位置」找。

## 参数

| 参数 | 作用 |
|---|---|
| `--project` | 指定 SDK 项目（默认当前目录） |
| `--windows-python` | 指定跑 MCP server 的 Windows Python |
| `--atk` / `--flash` | 手动指定官方工具目录（也可用 `AIROHA_TOOL_ROOT`） |
| `--port` | 手动指定设备串口，跳过探测 |
| `--print-only` | 只打印，不写注册表 |

## 退出码

| 码 | 含义 |
|---|---|
| 0 | 成功 |
| 2 | 不在 AIROHA SDK 项目内 |
| 3 | 找不到 ATK 或 Flash Tool |
| 5 | 依赖安装失败 |

## 串口探测

`install.py` 的 `[4/6]` 步会调 `guess_device_ports`：

- 真实 USB 串口（manufacturer 有值、名字含 USB / CH9111 / CP210x …）→ 候选
- com0com / Frolov / 无 manufacturer 的纯 `COMn` → 判为虚拟口排除

**恰好一个**候选才自动选中；多个会交互问；零个提示「去问用户」。
不写死任何端口号，`settings.com.phys` 默认 `null`。

## 平台支持

| 场景 | 支持 | 说明 |
|---|---|---|
| Windows（项目 + 工具都在 Windows） | ✅ 完整 | 推荐用法 |
| WSL 里的项目 + Windows 工具 | ✅ 完整 | 产物复制到 `_mcp_sync`，路径自动转换 |
| WSL 里跑 MCP server | ❌ | 日志会话 / GUI 发令依赖 Windows COM（UIA），WSL Python 跑不了 |

## WSL

`install.py` 可以在 WSL 里跑（做项目检测和产物同步），但 **MCP server 必须用 Windows Python 启动**。

```bash
python3 scripts/install.py --windows-python /mnt/c/Users/<你>/.../python.exe
```

- 注册表里的路径永远写 Windows 形式（`D:/...`），不会写 `/mnt/d/...`
- `powershell` / `tasklist` 用绝对路径调（`/mnt/c/Windows/System32/...`），不依赖 PATH
- 路径三种写法自动规范化：

| 输入 | 实际访问 |
|---|---|
| `D:/work/airoha-sdk-5xy` | 直接用 |
| `/mnt/d/work/airoha-sdk-5xy` | → `D:/work/airoha-sdk-5xy` |
| `/home/you/airoha-sdk-5xy` | → `//wsl.localhost/<distro>/home/you/airoha-sdk-5xy` |

## 更新

```bash
python scripts/update.py            # 拉代码 + 升级依赖 + 检查注册表 + 自检
python scripts/update.py --check    # 只看有没有新版
```

不做自动更新，什么时候更新由你决定，避免用到一半被换掉。

## 自检

```bash
python scripts/mcp_smoke.py
```

走 stdio 真实调用 15 个只读工具，最后打印 `SMOKE PASS`。不操作硬件。
