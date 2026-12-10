# 把本服务注册到 MCP 客户端

服务是 **stdio**：客户端启动一个进程，用 stdin/stdout 交换 JSON-RPC。不要另开端口。

工作目录无所谓，`server.py` 会按自己的位置找到仓库根和 `config/tooldirs.json`。

本仓库自带的示例是根目录 `.mcp.json`：

```json
{
  "mcpServers": {
    "airoha": {
      "command": "python",
      "args": ["D:\\work\\PPAC_BLE_CMD_TEST\\airoha_mcp\\server.py"]
    }
  }
}
```

`command` 请换成当前环境里能 `import mcp` 的那个解释器（完整路径更稳）。先 `python -m pip install -r requirements.txt`。

自测：

```bat
python scripts\mcp_smoke.py
```

或前台看进程是否起来（它会占着 stdio，没有别的输出就是正常）：

```bat
run_mcp.bat
```

## Claude Code

项目级：把上面的 `mcpServers` 放在仓库根的 `.mcp.json`（本仓库已经放了一份）。在该目录启动 Claude Code 后，`/mcp` 里应能看到 `airoha`。

也可以命令行加入用户配置：

```bat
claude mcp add airoha -- python D:\work\PPAC_BLE_CMD_TEST\airoha_mcp\server.py
```

具体子命令以你安装的 Claude Code 版本的 `claude mcp --help` 为准。要点只有三个：传输 stdio、command 是 python、args 是 `server.py` 的绝对路径。

## Cursor

项目级：`.cursor/mcp.json`，内容与上面的 `.mcp.json` 相同（`mcpServers` 对象）。

也可以在 Cursor Settings → MCP 里新增一个 stdio server：

- Name: `airoha`
- Command: `python`
- Args: `D:\work\PPAC_BLE_CMD_TEST\airoha_mcp\server.py`

保存后在 MCP 面板里看工具列表，数量应不少于 25。烧录和 `device_send_*` 会操作硬件，接到对话里之前先看 [MCP_TOOLS.md](MCP_TOOLS.md) 里标了「会操作硬件」的条目。

## DSH 以及其他 stdio 客户端

DSH、以及任何读取 `mcpServers` JSON 的客户端，用同一段配置即可。字段名若是 `command` / `args` / `type: stdio`，按该客户端的模板填：

- type: `stdio`（有的客户端默认就是 stdio，可省略）
- command: `python`
- args: `["D:\\work\\PPAC_BLE_CMD_TEST\\airoha_mcp\\server.py"]`

没有独立的 URL、没有 SSE。环境变量可选：

| 变量 | 作用 |
|------|------|
| `AIROHA_TOOLDIRS` | 注册表 json 路径，默认 `<仓库>\config\tooldirs.json` |
| `AIROHA_ROOT` | 扫描未注册工具目录时用的根，覆盖 json 里的 `roots` |

配好后让客户端刷新工具列表。先调 `airoha_info` 和 `tooldirs_list`，确认 flash / atk 路径存在，再考虑烧录或发命令。
