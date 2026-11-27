// AP-Url 启动器：找到本机 Python，用它无控制台地跑 run.py。
// 编译：build_launcher.ps1（csc /target:winexe），产物几十 KB，不打包 Python 和 Qt。
using System;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;

internal static class Launcher
{
    private static string Dir()
    {
        return Path.GetDirectoryName(Application.ExecutablePath);
    }

    private static string Pick(string path)
    {
        if (path == null) return null;
        try
        {
            if (File.Exists(path) && Path.GetFileName(path).ToLower().StartsWith("python"))
                return path;
        }
        catch { }
        return null;
    }

    // 统一换成 pythonw.exe：不弹黑框
    private static string ToWindowless(string path)
    {
        if (path == null) return null;
        try
        {
            string dir = Path.GetDirectoryName(path);
            string pw = Path.Combine(dir, "pythonw.exe");
            if (File.Exists(pw)) return pw;
        }
        catch { }
        return path;
    }

    private static string FromTxt(string dir)
    {
        string f = Path.Combine(dir, "python.txt");
        if (!File.Exists(f)) return null;
        try
        {
            foreach (string raw in File.ReadAllLines(f))
            {
                string line = raw.Trim();
                if (line.Length == 0 || line[0] == '#') continue;
                return Pick(line);
            }
        }
        catch { }
        return null;
    }

    private static string FromLocalVenv(string dir)
    {
        string[] rel = {
            @"\.venv\Scripts\pythonw.exe",
            @"\venv\Scripts\pythonw.exe",
            @"\pythonw.exe",
            @"\python\pythonw.exe",
        };
        foreach (string r in rel)
        {
            string p = dir + r;
            if (File.Exists(p)) return p;
        }
        return null;
    }

    private static string FromInstallDirs()
    {
        string local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
        string pf = Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles);
        string[] roots = {
            Path.Combine(local, "Programs", "Python"),
            pf,
            Path.Combine(pf, "Python"),
        };
        foreach (string root in roots)
        {
            if (root == null || !Directory.Exists(root)) continue;
            try
            {
                string[] dirs = Directory.GetDirectories(root, "Python3*");
                Array.Sort(dirs);
                Array.Reverse(dirs);            // 版本号大的先试
                foreach (string d in dirs)
                {
                    string pw = Path.Combine(d, "pythonw.exe");
                    if (File.Exists(pw)) return pw;
                }
            }
            catch { }
        }
        return null;
    }

    private static string FromPathVar()
    {
        string pathVar = Environment.GetEnvironmentVariable("PATH");
        if (pathVar == null) return null;
        foreach (string p in pathVar.Split(';'))
        {
            string t = p.Trim();
            if (t.Length == 0) continue;
            try
            {
                string cand = Path.Combine(t, "pythonw.exe");
                if (!File.Exists(cand)) continue;
                if (cand.ToLower().Contains("windowsapps")) continue;   // 商店壳子，跳过
                return cand;
            }
            catch { }
        }
        return null;
    }

    [STAThread]
    private static int Main(string[] args)
    {
        string dir = Dir();
        string runPy = Path.Combine(dir, "run.py");
        if (!File.Exists(runPy))
        {
            MessageBox.Show(
                "找不到 run.py。\n\n请把 AP-Url.exe 放在项目根目录，和 run.py 同级。\n\n当前目录：" + dir,
                "AP-Url", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 2;
        }

        string python = ToWindowless(Pick(Environment.GetEnvironmentVariable("APURL_PYTHON")));
        if (python == null) python = ToWindowless(FromTxt(dir));
        if (python == null) python = ToWindowless(FromLocalVenv(dir));
        if (python == null) python = FromInstallDirs();
        if (python == null) python = FromPathVar();

        if (python == null)
        {
            MessageBox.Show(
                "没找到 Python 解释器。任选一种办法：\n\n"
                + "1) 在项目根目录新建 python.txt，里面写一行 pythonw.exe 的完整路径；\n"
                + "2) 设置环境变量 APURL_PYTHON，指向 pythonw.exe；\n"
                + "3) 安装 Python 3.10 以上版本并勾选加入 PATH。\n\n"
                + "当前目录：" + dir,
                "AP-Url 启动失败", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 3;
        }

        try
        {
            ProcessStartInfo psi = new ProcessStartInfo();
            psi.FileName = python;
            psi.Arguments = "\"" + runPy + "\"";
            psi.WorkingDirectory = dir;
            psi.UseShellExecute = false;
            psi.CreateNoWindow = true;
            Process.Start(psi);
            return 0;
        }
        catch (Exception ex)
        {
            MessageBox.Show(
                "启动失败：\n" + ex.Message + "\n\n使用的解释器：" + python,
                "AP-Url 启动失败", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 4;
        }
    }
}
