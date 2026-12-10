// 查 CreateLoggingToFile / openFwLog 前后，系统里所有与 COM10 相关的命名管道。
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Threading;

class AllPipes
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

    static void DumpPipes(string tag, string[] keywords)
    {
        var hits = new List<string>();
        try
        {
            foreach (var p in Directory.GetFiles(@"\\.\pipe\"))
            {
                var n = p.Substring(@"\\.\pipe\".Length);
                foreach (var k in keywords)
                {
                    if (n.IndexOf(k, StringComparison.OrdinalIgnoreCase) >= 0) { hits.Add(n); break; }
                }
            }
        }
        catch (Exception e) { Console.WriteLine("  枚举失败: " + e.Message); }
        Console.WriteLine("  [" + tag + "] 命中 " + hits.Count + " 个");
        foreach (var h in hits) Console.WriteLine("     " + h);
    }

    static void Main(string[] argv)
    {
        atk = argv.Length > 0 ? argv[0] : Directory.GetCurrentDirectory();
        var port = argv.Length > 1 ? argv[1] : "COM10";
        var csv = argv.Length > 2 ? argv[2] : "";
        AppDomain.CurrentDomain.AssemblyResolve += Resolve;
        var keys = new[] { "dll_0", "wrsk", "COM10", "airoha", "btapi", "log" };

        var asm = Assembly.LoadFrom(Path.Combine(atk, "Airoha.Project.dll"));
        var mgrType = asm.GetType("Airoha.Project._Controller.BtApiManager");
        var hdType = asm.GetType("Airoha.Project._Controller.BtApiHandle");

        DumpPipes("启动前", keys);

        object mgr = Activator.CreateInstance(mgrType, true);
        var h = Call(mgr, "createHandle");
        int id = h == null ? 0 : Convert.ToInt32(h);
        var hd = Call(mgr, "getHandleById", id);
        if (hd == null) return;
        DumpPipes("createHandle 后", keys);

        var hsType = hdType.GetNestedType("Handshake", BindingFlags.Public | BindingFlags.NonPublic);
        object hs = hsType != null ? Enum.ToObject(hsType, 0) : null;
        Call(hd, "openComport", port, "3000000", true, "RACE", hs);
        Thread.Sleep(1500);
        DumpPipes("openComport 后", keys);

        if (csv.Length > 0 && File.Exists(csv))
        {
            Call(hd, "CreateLoggingToFile", csv);
            Thread.Sleep(2000);
            DumpPipes("CreateLoggingToFile 后", keys);

            Call(hd, "openFwLog");
            Thread.Sleep(2000);
            DumpPipes("openFwLog 后", keys);
        }

        Call(hd, "closeFwLog");
        Call(hd, "DestroyLoggingToFile");
        Call(hd, "closeComport");
        Call(mgr, "destroyHandle", id);
    }
}
