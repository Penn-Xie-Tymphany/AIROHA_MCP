// 32 位反射工具：加载 Airoha.Project.dll，打印所有 btapi.dll 的 P/Invoke 签名。
// 用途：搞清 btapi 的调用约定和参数类型，为"不开 GUI 直接调用"做准备。
using System;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Runtime.InteropServices;

class Probe
{
    static string atk;

    static Assembly Resolve(object sender, ResolveEventArgs args)
    {
        try
        {
            var name = new AssemblyName(args.Name).Name + ".dll";
            var p = Path.Combine(atk, name);
            if (File.Exists(p)) return Assembly.LoadFrom(p);
        }
        catch { }
        return null;
    }

    static void Main(string[] argv)
    {
        atk = argv.Length > 0 ? argv[0] : Directory.GetCurrentDirectory();
        AppDomain.CurrentDomain.AssemblyResolve += Resolve;

        var path = Path.Combine(atk, "Airoha.Project.dll");
        Assembly asm;
        try { asm = Assembly.LoadFrom(path); }
        catch (Exception e) { Console.WriteLine("LOAD FAILED: " + e.Message); return; }
        Console.WriteLine("assembly: " + asm.GetName().Name + " " + asm.GetName().Version);

        int total = 0;
        Type[] types;
        try { types = asm.GetTypes(); }
        catch (ReflectionTypeLoadException e) { types = e.Types.Where(t => t != null).ToArray(); }

        foreach (var t in types)
        {
            MethodInfo[] methods;
            try
            {
                methods = t.GetMethods(BindingFlags.Public | BindingFlags.NonPublic |
                                       BindingFlags.Static | BindingFlags.Instance);
            }
            catch { continue; }
            foreach (var m in methods)
            {
                DllImportAttribute dll = null;
                try { dll = m.GetCustomAttributes(typeof(DllImportAttribute), false)
                              .Cast<DllImportAttribute>().FirstOrDefault(); }
                catch { }
                if (dll == null || dll.Value == null) continue;
                if (dll.Value.IndexOf("btapi", StringComparison.OrdinalIgnoreCase) < 0) continue;

                var ps = m.GetParameters()
                          .Select(p => p.ParameterType.Name + " " + p.Name)
                          .ToArray();
                Console.WriteLine(string.Format("{0} {1}({2})  [{3}!{4}]",
                    m.ReturnType.Name, m.Name, string.Join(", ", ps),
                    dll.Value, dll.EntryPoint ?? m.Name));
                total++;
            }
        }
        Console.WriteLine("---- total btapi methods: " + total + " ----");
    }
}
