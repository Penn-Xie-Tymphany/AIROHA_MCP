# 工具目录注册表

官方工具放在哪，由 `config/tooldirs.json` 决定。Python 代码不写死版本号路径。

换文件位置：环境变量 `AIROHA_TOOLDIRS` = 注册表 json 的绝对路径。

换扫描根：环境变量 `AIROHA_ROOT`。多个根用分号分隔。它只影响 `tooldirs_list` 的候选扫描，不改 json 里的 `roots`，除非你自己编辑文件。

## 结构

```json
{
  "version": 1,
  "roots": ["D:\\work\\airoha_all"],
  "dirs": [
    {
      "path": "D:\\work\\airoha_all\\AB157x_Airoha_Tool_Kit(ATK)_v5.2.0.2",
      "type": "atk",
      "alias": "atk-5.2.0.2",
      "enabled": true
    },
    {
      "path": "D:\\work\\airoha_all\\Airoha_Flash_Tool_v1.1.8.0",
      "type": "flash",
      "alias": "flash-1.1.8.0",
      "enabled": true
    }
  ],
  "active": {
    "atk": "D:\\work\\airoha_all\\AB157x_Airoha_Tool_Kit(ATK)_v5.2.0.2",
    "flash": "D:\\work\\airoha_all\\Airoha_Flash_Tool_v1.1.8.0"
  },
  "settings": {
    "com": {"mode": "A", "phys": null, "ctrl": null, "log_mirror": null, "baud": 3000000},
    "reboot_frame": null,
    "reboot_at": null,
    "flash": {"reboot_delay": 7.0, "wait": 1.0, "timeout_sec": 90}
  }
}
```

上面两条路径只是本仓库初始登记的例子。换版本时改 `dirs` / `active`，或用 MCP 工具改。

**串口默认是 `null`，不写死。** `install.py` 会调 `serial_list` 的 `candidates`（真实 USB 口）
自动填 `phys`；只有一个候选才自动选，多个会问，零个让你问用户。也可以随时手动改：

```python
serial_list()                                                  # 看 candidates / virtual
tooldirs_update_settings("com", {"phys": "COM10"})             # 落盘
device_send_at(at="AT", com="COM10")                           # 或调用时临时指定
```

## 类型怎么认

对目录做只读探测：

| 看到的文件 | type |
|------------|------|
| `AIROHA_Flash_Tool.exe` | `flash` |
| `Airoha.Tool.Kit.exe` 或 `Airoha.Console.exe` | `atk` |

另外如果存在 `ai_live_log\airoha_inject.exe`，这个目录带 **live_log** 能力（挂在它自己身上，不会把 `ai_live_log` 子目录单独注册成一项）。

`tooldirs_add` 可以不传 `type`（自动探测），也可以显式传 `atk` / `flash`。显式类型和探测结果矛盾时会拒绝。

## 能力与激活

同一 `type` 同时只有一个激活目录（`active.atk` / `active.flash`）。

| 能力 | 用哪个目录 |
|------|------------|
| `flash` | 激活且启用的 flash 目录 |
| `console` / `toolkit` | 激活且启用的 atk 目录 |
| `log` / `race` / `bridge` | 优先激活 atk 下的 `ai_live_log`；没有则在其他已启用目录里找第一个含 `airoha_inject.exe` 的 |

`enabled: false` 的目录不参与解析。`tooldirs_add` 对已存在路径再调一次可以改 `enabled` / `alias`。`tooldirs_use` 会启用并激活。`tooldirs_remove` 删掉登记；如果删的是激活项，会改指向同类型的下一个可用目录。

`tooldirs_list` 同时返回 `candidates`：扫描 `roots`（或 `AIROHA_ROOT`）的这一层子目录，找出还没登记、但能识别的工具包。

## 手动添加一个新版本

1. 把官方压缩包解压到任意路径，例如 `D:\tools\Airoha_Flash_Tool_v1.2.0.0`。不要往官方目录里拷本仓库的文件。
2. 调用：

```json
{"name": "tooldirs_add", "arguments": {
  "path": "D:\\tools\\Airoha_Flash_Tool_v1.2.0.0",
  "activate": true
}}
```

`type` 和 `alias` 可省略。alias 会从目录名里的版本号生成，例如 `flash-1.2.0.0`。

3. `tooldirs_list` 确认 `active.flash` 已指向新目录，`capabilities` 含 `flash`。
4. 若是新的 ATK，同样 `tooldirs_add` + `activate: true`。确认 `ai_live_log\airoha_inject.exe` 还在，否则 log/race/bridge 会落到别的已启用目录，或者报「没有可用目录」。

也可以直接编辑 json。改完不用重启以外的步骤；下次工具调用会重新读文件。MCP 进程已经在跑时，下一次调用就会看到新内容（每次读盘）。

## settings

用 `tooldirs_update_settings(section, value)` 改，也可以手改 json。

### com

| 字段 | 含义 |
|------|------|
| `mode` | `A` 或 `B` |
| `phys` | 物理串口。模式 A 时 `device_send_*` 默认开这个口 |
| `ctrl` | 控制虚拟口。模式 B 时命令走这里 |
| `log_mirror` | LOG 工具使用的只读镜像口（模式 B） |
| `baud` | 记录用，默认 3000000。inject / 桥脚本自己也是 3M，本字段不另传给 exe |

模式 A：本工具直接开 `phys`。LOG 工具不能同时打开同一物理口。

模式 B：先 `serialbridge_start`（内部是官方 `start_bridge_final.ps1`）。该 ps1 **自己写死了端口**，改 `settings.com` 不会改脚本内容。默认拓扑是 phys=COM10、桥的控制端 COM11 对到本工具的 COM21、镜像 COM12 对到 LOG 工具的 COM4。虚拟对要管理员跑一次 `ai_live_log\setup_com0com_full.bat`。

### reboot_frame / reboot_at

烧录窗口很短：必须先让 Flash Tool 点下 Start，再让设备重启，工具才抓得住。时序是：

1. 启动 `auto_flash.ps1`
2. 等 `flash.reboot_delay` 秒（默认 7）
3. 发重启指令
4. 再等 `flash.wait` 秒（默认 1）
5. 等脚本结束，看退出码

**默认 `reboot_frame` 和 `reboot_at` 都是 null，第 3 步不发。**

**先分清两件事**（实测确认，很容易搞混）：

- `055a0300111101` —— raceid `0x1111` = `RACE_SYSTEM_PMUOFF_MODE`，**是关机不是重启**。发完设备直接断电，不会自己起来。
- `055a02001606` —— raceid `0x1606`，ATK 官方 `ListRawCommand.xml` 里 description 就写着 `reboot`，这才是重启。多数板子可以先用这个。

即便如此，重启帧仍是板级语义，通用服务不写死默认值（默认 `null`）。确认目标板之后再写入，例如：

```json
{"name": "tooldirs_update_settings", "arguments": {
  "section": "reboot_frame",
  "value": "055a02001606"
}}
```

也可以改发一条 AT：`section` 为 `reboot_at`，`value` 为 AT 文本。两者都配了时优先 `reboot_frame`。

没配就调用 `flash_run(reboot=true)` 时，返回里 `reboot_sent` 为 false，并带 `warning`，烧录脚本仍会跑。

### flash 时序

| 字段 | 默认 | 含义 |
|------|------|------|
| `reboot_delay` | 7.0 | 启动烧录后、发重启前的等待（秒）。工具打开慢就加大 |
| `wait` | 1.0 | 发完重启后再等（秒） |
| `timeout_sec` | 90 | 传给 `auto_flash.ps1 -TimeoutSec`，等窗口和 Start 按钮 |

`flash_run` 的同名参数会盖过这里的默认值。
