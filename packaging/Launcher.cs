using System;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;

class Launcher
{
    [STAThread]
    static int Main(string[] args)
    {
        string dir = AppDomain.CurrentDomain.BaseDirectory;
        try
        {
            var start = new ProcessStartInfo();
            start.FileName = Path.Combine(dir, @"runtime\pythonw.exe");
            start.WorkingDirectory = dir;
            start.Arguments = "-B \"" + Path.Combine(dir, @"app\server.py") + "\"";
            if (Array.IndexOf(args, "--no-browser") >= 0)
                start.Arguments += " --no-browser";
            start.UseShellExecute = false;
            Process.Start(start);
            return 0;
        }
        catch (Exception)
        {
            MessageBox.Show("无法启动随包运行时。请先完整解压 Personalbot，再双击启动。", "Personalbot");
            return 1;
        }
    }
}

