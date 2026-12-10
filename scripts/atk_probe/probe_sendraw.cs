// 最后一步：openComport 后设置 RACE transport，用 SendRawCommand 直接发帧。
using System;
using System.IO;
using System.Linq;
using System.Reflection;

class Send
{
    static string atk;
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

    static object Call(object obj, string name, params object[] args)
    {
        try
        {
            var t = obj.GetType();
            var m = t.GetMethods(BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance)
                     .FirstOrDefault(x => x.Name == name && x.GetParameters().Length == args.Length);
            if (m == null) { Console.WriteLine("  " + name + ": 无此方法"); return null; }
            var r = m.Invoke(obj, args);
            Console.WriteLine("  " + name + " = " + (r == null ? "null" : r.ToString()));
            return r;
        }
        catch (Exception e)
        {
            var ie = e.InnerException != null ? e.InnerException : e;
            Console.WriteLine("  " + name + " 异常: " + ie.GetType().Name + " " + ie.Message);
            return null;
        }
    }

    static void Main(string[] argv)
    {
        atk = argv.Length > 0 ? argv[0] : Directory.GetCurrentDirectory();
        var port = argv.Length > 1 ? argv[1] : "COM10";
        var transport = argv.Length > 2 ? argv[2] : "RACE";
        AppDomain.CurrentDomain.AssemblyResolve += Resolve;
        var asm = Assembly.LoadFrom(Path.Combine(atk, "Airoha.Project.dll"));

        var mgrType = asm.GetType("Airoha.Project._Controller.BtApiManager");
        var hdType = asm.GetType("Airoha.Project._Controller.BtApiHandle");
        object mgr = Activator.CreateInstance(mgrType, true);
        var h = Call(mgr, "createHandle");
        int id = h == null ? 0 : Convert.ToInt32(h);
        var hd = Call(mgr, "getHandleById", id);
        if (hd == null) { Console.WriteLine("无 handle"); return; }

        var hsType = hdType.GetNestedType("Handshake", BindingFlags.Public | BindingFlags.NonPublic);
        object hs = hsType != null ? Enum.ToObject(hsType, 0) : null;

        Console.WriteLine("== openComport transport=" + transport + " ==");
        var opened = Call(hd, "openComport", port, "3000000", true, transport, hs);
        if (!(opened is bool) || !(bool)opened)
        {
            Console.WriteLine("  打开失败，试空 transport");
            opened = Call(hd, "openComport", port, "3000000", true, "", hs);
        }
        if (!(opened is bool) || !(bool)opened) { Console.WriteLine("串口打不开"); return; }

        // 用 RACE_AT_CMD_WITH_RESPONSE 的帧格式直接发 AT
        string at = "AT+EBTAT=dut";
        var body = System.Text.Encoding.ASCII.GetBytes(at + "\r\n");
        int len = 2 + body.Length;  // raceid(2) + payload
        var frame = new System.Collections.Generic.List<byte> { 0x05, 0x5A, (byte)(len & 0xFF), (byte)(len >> 8), 0x92, 0x0F };
        frame.AddRange(body);
        string hex = string.Join(" ", frame.Select(b => b.ToString("X2")));
        Console.WriteLine("\n== SendRawCommand(" + hex + ") ==");
        Call(hd, "SendRawCommand", hex);

        System.Threading.Thread.Sleep(1500);
        Console.WriteLine("\n== 读响应 ==");
        Call(hd, "getAtCmdRsp");
        Call(hd, "getCurrentLogPath");
        Call(hd, "closeComport");
        Call(mgr, "destroyHandle", id);
        Call(mgr, "globalFreeResource");
    }
}
