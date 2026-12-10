// ATK 直连常驻宿主（32 位）：保持串口打开，响应 stdin 命令，不创建任何窗口。
//
// 用法:  atk_direct_host.exe <ATK_DIR> <PORT>
// stdin: 每行一个命令
//          send <hex>      发送 RACE 帧
//          at <text>       发送 AT 命令（自动包 RACE 0x0F92 帧）
//          close           关闭串口并退出
//          ping            心跳
// stdout: 每行一个 JSON
//          {"event":"ready","port":"COM10","log_path":"..."}
//          {"event":"result","cmd":"send","ok":true}
//          {"event":"error","message":"..."}
using System;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Text;

class Host
{
    static string atk;
    static object mgr, hd;
    static Type mgrType, hdType;
    static int handleId;

    static Assembly Resolve(object s, ResolveEventArgs a)
    {
        try
        {
            var n = new AssemblyName(a.Name).Name + ".dll";
            var p = Path.Combine(atk, n);
            if (File.Exists(p)) return Assembly.LoadFrom(p);
        }
        catch { }
        return null;
    }

    static void Out(string json)
    {
        Console.Out.WriteLine(json);
        Console.Out.Flush();
    }

    static string JsonEscape(string s)
    {
        if (s == null) return "";
        return s.Replace("\\", "\\\\").Replace("\"", "\\\"").Replace("\r", "\\r").Replace("\n", "\\n");
    }

    static object Call(object obj, string name, params object[] args)
    {
        var t = obj.GetType();
        var m = t.GetMethods(BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance)
                 .FirstOrDefault(x => x.Name == name && x.GetParameters().Length == args.Length);
        if (m == null) throw new MissingMethodException(name);
        return m.Invoke(obj, args);
    }

    static void Main(string[] argv)
    {
        if (argv.Length < 2)
        {
            Out("{\"event\":\"error\",\"message\":\"usage: atk_direct_host.exe <ATK_DIR> <PORT>\"}");
            return;
        }
        atk = argv[0];
        var port = argv[1];
        AppDomain.CurrentDomain.AssemblyResolve += Resolve;

        try
        {
            var asm = Assembly.LoadFrom(Path.Combine(atk, "Airoha.Project.dll"));
            mgrType = asm.GetType("Airoha.Project._Controller.BtApiManager");
            hdType = asm.GetType("Airoha.Project._Controller.BtApiHandle");
            mgr = Activator.CreateInstance(mgrType, true);
            var h = Call(mgr, "createHandle");
            handleId = h == null ? 0 : Convert.ToInt32(h);
            hd = Call(mgr, "getHandleById", handleId);
            if (hd == null) throw new Exception("getHandleById 返回 null");

            var hsType = hdType.GetNestedType("Handshake", BindingFlags.Public | BindingFlags.NonPublic);
            object hs = hsType != null ? Enum.ToObject(hsType, 0) : null;

            var opened = Call(hd, "openComport", port, "3000000", true, "RACE", hs);
            if (!(opened is bool) || !(bool)opened) throw new Exception("openComport 失败（串口被占用？）");

            var logPath = Call(hd, "getCurrentLogPath") as string ?? "";
            Out("{\"event\":\"ready\",\"port\":\"" + JsonEscape(port) + "\",\"log_path\":\"" + JsonEscape(logPath) + "\"}");
        }
        catch (Exception e)
        {
            var ie = e.InnerException != null ? e.InnerException : e;
            Out("{\"event\":\"error\",\"message\":\"" + JsonEscape(ie.GetType().Name + ": " + ie.Message) + "\"}");
            return;
        }

        string line;
        while ((line = Console.In.ReadLine()) != null)
        {
            line = line.Trim();
            if (line.Length == 0) continue;
            var parts = line.Split(new[] { ' ' }, 2);
            var cmd = parts[0].ToLowerInvariant();
            var arg = parts.Length > 1 ? parts[1] : "";

            try
            {
                if (cmd == "ping")
                {
                    Out("{\"event\":\"result\",\"cmd\":\"ping\",\"ok\":true}");
                }
                else if (cmd == "send")
                {
                    var r = Call(hd, "SendRawCommand", arg);
                    Out("{\"event\":\"result\",\"cmd\":\"send\",\"ok\":" + (((r is bool) && (bool)r) ? "true" : "false") + "}");
                }
                else if (cmd == "at")
                {
                    // 自己拼 RACE_AT_CMD_WITH_RESPONSE 帧（raceid 0x0F92），不依赖 command_dut.xml
                    var body = Encoding.ASCII.GetBytes(arg + "\r\n");
                    int len = 2 + body.Length;
                    var sb = new StringBuilder();
                    sb.Append("05 5A ");
                    sb.Append((len & 0xFF).ToString("X2")).Append(' ');
                    sb.Append((len >> 8).ToString("X2")).Append(' ');
                    sb.Append("92 0F");
                    foreach (var b in body) sb.Append(' ').Append(b.ToString("X2"));
                    var r = Call(hd, "SendRawCommand", sb.ToString());
                    Out("{\"event\":\"result\",\"cmd\":\"at\",\"ok\":" + (((r is bool) && (bool)r) ? "true" : "false")
                        + ",\"frame\":\"" + sb.ToString() + "\"}");
                }
                else if (cmd == "logpath")
                {
                    var p = Call(hd, "getCurrentLogPath") as string ?? "";
                    Out("{\"event\":\"result\",\"cmd\":\"logpath\",\"path\":\"" + JsonEscape(p) + "\"}");
                }
                else if (cmd == "close" || cmd == "quit")
                {
                    try { Call(hd, "closeComport"); } catch { }
                    try { Call(mgr, "destroyHandle", handleId); } catch { }
                    Out("{\"event\":\"result\",\"cmd\":\"close\",\"ok\":true}");
                    return;
                }
                else
                {
                    Out("{\"event\":\"error\",\"message\":\"unknown cmd: " + JsonEscape(cmd) + "\"}");
                }
            }
            catch (Exception e)
            {
                var ie = e.InnerException != null ? e.InnerException : e;
                Out("{\"event\":\"error\",\"cmd\":\"" + JsonEscape(cmd) + "\",\"message\":\""
                    + JsonEscape(ie.GetType().Name + ": " + ie.Message) + "\"}");
            }
        }

        try { Call(hd, "closeComport"); } catch { }
        try { Call(mgr, "destroyHandle", handleId); } catch { }
    }
}
