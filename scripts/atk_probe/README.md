# ATK 原生接口探测工具

ATK 整条工具链（`btapi.dll` / `Airoha.Project.dll` / `*.exe`）都是 **x86**，
64 位 Python 的 ctypes 加载不了，所以这里都是 32 位小工具。

编译（系统自带 csc，无需额外依赖）：

```powershell
$csc = "$env:WINDIR\Microsoft.NET\Framework\v4.0.30319\csc.exe"
& $csc /nologo /platform:x86 /out:probe_btapi.exe probe_btapi.cs
```

## 保留的 5 个工具

| 文件 | 作用 |
|---|---|
| `atk_direct_host.cs` | **生产用**：常驻宿主，`open`/`send`/`at`/`close` 四个命令，stdin/stdout JSON 行协议。`airoha_mcp/atk_direct.py` 会自动编译并驱动它 |
| `probe_btapi.cs` | 反射 `Airoha.Project.dll`，导出所有指向 `btapi.dll` 的 P/Invoke 签名。换 ATK 版本重跑就知道接口有没有变 |
| `dump_types.cs` | 列出 `Airoha.Project.dll` 里所有类型与方法，用来找封装类 |
| `probe_sendraw.cs` | 最小可用的"开串口 + 发 RACE 帧"示例（`openComport(..., "RACE", null)` + `SendRawCommand`） |
| `probe_allpipes.cs` | 枚举命名管道，诊断"日志链路到底建了什么 pipe" |

## 已删除的工具（结论见 docs/ATK_SILENT_AND_DIRECT_API.md）

`probe_direct.cs` / `probe_handler.cs`（P/Invoke 直连路线，`getVersion()` 崩，已放弃）、
`probe_manager.cs` / `probe_opencom.cs`（被 `probe_sendraw.cs` 取代）、
`probe_callback.cs`（`regCallbackDevice` 回调签名未探明，一触发就 AccessViolation）、
`probe_fwlog.cs`（`openFwLog()` 返回 -1）、
`probe_pipe.cs`（被 `probe_allpipes.cs` 取代）。

## 关键结论速查

- `openComport(port, "3000000", true, "RACE", null)` —— **transport 必须是 `"RACE"`**，
  传 `"uart"` 报 `CreateTransport UNKNOWN`，传空串会退化成 ota
- `SendRawCommand(hex)` 可用，帧格式照 `setting/command_dut.xml` 拼
- 日志通道不可用：btapi 调试日志丢字节（59% 完整）、回调签名未探明、pipe 需要 GUI 上下文
