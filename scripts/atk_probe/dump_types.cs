// 列出 Airoha.Project.dll 里所有类型与方法，重点看封装 btapi 的托管类。
using System;
using System.IO;
using System.Linq;
using System.Reflection;

class Dump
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

    static void Main(string[] argv)
    {
        atk = argv.Length > 0 ? argv[0] : Directory.GetCurrentDirectory();
        AppDomain.CurrentDomain.AssemblyResolve += Resolve;
        var asm = Assembly.LoadFrom(Path.Combine(atk, "Airoha.Project.dll"));

        Type[] types;
        try { types = asm.GetTypes(); }
        catch (ReflectionTypeLoadException e) { types = e.Types.Where(t => t != null).ToArray(); }
        Console.WriteLine("types: " + types.Length);

        // 只看跟 btapi / 串口 / 日志 / race 相关的类型
        var keys = new[] { "btapi", "bt", "race", "log", "port", "com", "uart", "device", "handler" };
        foreach (var t in types.OrderBy(x => x.FullName))
        {
            var fn = (t.FullName ?? "").ToLower();
            if (!keys.Any(k => fn.Contains(k))) continue;
            // 太泛的跳过
            if (fn.Contains("buttonbinding") || fn.Contains("window")) { }
            Console.WriteLine("\n== " + t.FullName + "  [" + (t.IsPublic ? "public" : "internal") + "]");
            MethodInfo[] ms;
            try
            {
                ms = t.GetMethods(BindingFlags.Public | BindingFlags.NonPublic |
                                  BindingFlags.Static | BindingFlags.Instance | BindingFlags.DeclaredOnly);
            }
            catch { continue; }
            foreach (var m in ms.Take(40))
            {
                if (m.IsSpecialName) continue;
                var ps = m.GetParameters().Select(p => p.ParameterType.Name + " " + p.Name);
                Console.WriteLine(string.Format("     {0} {1}({2})",
                    m.ReturnType.Name, m.Name, string.Join(", ", ps)));
            }
        }
    }
}
