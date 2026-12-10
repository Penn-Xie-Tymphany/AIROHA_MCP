# AIROHA Tool MCP

`github.com/Penn-Xie-Tymphany/airoha_tool_mcp`

把 AIROHA 官方调试工具（ATK Toolkit / Flash Tool / Logging Tool / Console）包成 MCP 工具，
让 AI 在 AIROHA SDK 项目里直接跑「编译 → 烧录 → 抓日志 → 看设备怎么处理指令」。
GUI 全程最小化、不抢焦点，可以边打字边让 AI 干活。

## 安装

把下面这段整段发给你的 AI Agent：

> 帮我装 AIROHA Tool MCP。
>
> 1. 必须在 **AIROHA SDK 项目目录**里装（有 `build.sh` + `out/`，`mcu/`、`common/`、`dsp/` 至少一个）。
>    不是的话先问我项目在哪，用 `--project` 指定，不要在项目外装。
> 2. `git clone git@github.com:Penn-Xie-Tymphany/airoha_tool_mcp.git <路径>/airoha_tool_mcp`
>    （没配 SSH 就用 HTTPS 那个地址）
> 3. 找到本机真正的 Windows Python（**排除 `WindowsApps` 下的商店 stub**）。
> 4. 在项目目录跑：
>    `python <clone路径>/scripts/install.py --windows-python "<python路径>"`
>    它会自动找 ATK 和 Flash Tool，找不到直接终止（可用 `--atk` / `--flash` 指定）。
> 5. 把它打印的 MCP 配置加进我的客户端，重启客户端，确认输出 `SMOKE PASS`。
> 6. 最后调一次 `sdk_sync`，把编译产物接到官方工具上。
>
> 后面遇到参数、WSL、闭环这些细节，别去翻 README，直接调 MCP 自己：
> `docs_read("install")`、`docs_read("sdk_loop")`、`docs_read("mcp_tools")`，
> 不确定有哪些就先 `docs_list()`。
>
> 拿不准的信息（设备接哪个口、重启帧是什么）**先问我**，不要自己猜着试。
> 报错就把完整错误贴给我。

## 更新

```bash
python scripts/update.py           # 拉代码 + 升级依赖 + 检查注册表 + 自检
python scripts/update.py --check   # 只查不更
```

不做自动更新，什么时候更新你说了算。

更新完**重启客户端**才会看到新工具：MCP 的工具清单是在 `initialize` 时一次性拉的，
不重启就还是旧列表。注册表和已装的官方工具不受影响。

> 前提：客户端配置里 `args` 指的就是这个 clone 的 `airoha_mcp/server.py`。
> 换过 clone 路径的话，`update.py` 更新的是它自己所在的仓库，配置也要跟着改。

## 客户端配置

`install.py` 会直接打印两套可粘贴的配置：Windows 宿主（Cursor / Claude Desktop）和 WSL 客户端。
写法说明见 [docs/REGISTER.md](docs/REGISTER.md)。

一句话区别：`command` 由谁启动 server 决定（Cursor 用 `C:\...`，WSL 客户端用 `/mnt/c/...`），
`args` 永远是 **Windows 路径**。

## 文档

README 只留最短路径，其余都在 MCP 里：`docs_list()` 列目录，`docs_read(name)` 取全文。

| name | 内容 |
|---|---|
| `mcp_tools` | 全部工具的参数 / 返回 / 示例 |
| `install` | 前置条件、平台支持、参数、退出码、WSL |
| `sdk_loop` | 编译 → 同步 → 烧录 → 抓日志闭环 |
| `tooldirs` | 工具目录注册表、串口模式、重启帧 |
| `register` | 各 MCP 客户端配置写法 |
| `atk_gui_automation` | UIA 自动化：控件表 + 踩过的坑 |
| `atk_silent_and_direct_api` | 静默方案 + btapi 直连调研 |

## 目录

```
airoha_mcp/          MCP 服务端与工具封装
  sdk.py             SDK 项目识别 + 产物发现 + 交付
  docs.py            文档读取（docs_list / docs_read）
  window_guard.py    窗口守卫（压 Wireshark / 点弹窗）
scripts/install.py   一键安装（项目门槛 + 路径探测 + 生成配置）
scripts/update.py    手动更新
scripts/mcp_smoke.py stdio 冒烟测试（不操作硬件）
docs/                详细文档
```
