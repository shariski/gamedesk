// Small SSH data bridge. PowerShell is used briefly for Task Scheduler, not kept
// resident while transferring video/audio. The named pipes allow only this user.
using System;
using System.Diagnostics;
using System.IO;
using System.IO.Pipes;
using System.Security.AccessControl;
using System.Security.Principal;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;

public static class GameDeskRecordBridge {
    static readonly string Root = AppDomain.CurrentDomain.BaseDirectory;
    static string Quote(string value) { return "'" + value.Replace("'", "''") + "'"; }
    static void PowerShell(string script) {
        ProcessStartInfo start = new ProcessStartInfo("powershell.exe", "-NoProfile -NonInteractive -EncodedCommand " +
            Convert.ToBase64String(Encoding.Unicode.GetBytes("$ProgressPreference='SilentlyContinue';$ErrorActionPreference='Stop';" + script)));
        start.UseShellExecute = false; start.CreateNoWindow = true;
        start.RedirectStandardOutput = true; start.RedirectStandardError = true;
        using (Process process = Process.Start(start)) {
            var output = process.StandardOutput.ReadToEndAsync();
            var error = process.StandardError.ReadToEndAsync();
            if (!process.WaitForExit(20000)) { process.Kill(); throw new IOException("Task Scheduler timed out."); }
            if (process.ExitCode != 0) throw new IOException(error.GetAwaiter().GetResult());
            output.GetAwaiter().GetResult();
        }
    }
    static string DirectoryFor(string id) { return Path.Combine(Root, "sessions", id); }
    static void Stop(string directory) {
        if (Directory.Exists(directory)) File.WriteAllText(Path.Combine(directory, "stop"), "stop");
    }
    public static int Main(string[] args) {
        try {
            if (args.Length < 2 || !Regex.IsMatch(args[1], "^[a-f0-9]{32}$")) throw new ArgumentException("Invalid recording session.");
            string mode = args[0], id = args[1], directory = DirectoryFor(id);
            if (mode == "stop") { Stop(directory); return 0; }
            if (mode == "audio") {
                using (NamedPipeClientStream pipe = new NamedPipeClientStream(".", "gamedesk-audio-" + id,
                    PipeDirection.In, PipeOptions.Asynchronous)) {
                    pipe.Connect(25000); pipe.CopyTo(Console.OpenStandardOutput(), 65536);
                }
                return 0;
            }
            bool watching = mode == "watch";
            if (mode != "video" && !watching) throw new ArgumentException("Invalid recording mode.");
            bool desktop = args.Length == 3 && args[2] == "--desktop";
            if (!desktop && Process.GetProcessesByName("eFootball").Length == 0) throw new IOException("Buka eFootball dahulu.");
            Directory.CreateDirectory(directory);
            File.WriteAllText(Path.Combine(directory, "session.json"), "{\"session_id\":\"" + id +
                "\",\"allow_desktop\":" + (desktop ? "true" : "false") + "}");
            PipeSecurity security = new PipeSecurity();
            security.SetAccessRuleProtection(true, false);
            security.AddAccessRule(new PipeAccessRule(WindowsIdentity.GetCurrent().User,
                PipeAccessRights.FullControl, AccessControlType.Allow));
            string task = (watching ? "GameDesk-Watch-" : "GameDesk-Record-") + id;
            using (NamedPipeServerStream pipe = new NamedPipeServerStream((watching ? "gamedesk-watch-" : "gamedesk-video-") + id,
                PipeDirection.In, 1, PipeTransmissionMode.Byte, PipeOptions.Asynchronous, 1048576, 0, security)) {
                bool registered = false;
                try {
                    registered = true; // Also clean up a task if Start-ScheduledTask fails.
                    PowerShell("$a=New-ScheduledTaskAction -Execute " + Quote(Path.Combine(Root, watching ? "match-frames.exe" : "record-capture.exe")) +
                        " -Argument " + Quote(id) + ";" +
                        "$p=New-ScheduledTaskPrincipal -UserId ($env:COMPUTERNAME+'\\'+$env:USERNAME) -LogonType Interactive -RunLevel Limited;" +
                        "$s=New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries;" +
                        "Register-ScheduledTask -TaskName " + Quote(task) + " -Action $a -Principal $p -Settings $s|Out-Null;Start-ScheduledTask " + Quote(task));
                    IAsyncResult pending = pipe.BeginWaitForConnection(null, null);
                    if (!pending.AsyncWaitHandle.WaitOne(25000)) {
                        string error = Path.Combine(directory, "error.txt");
                        throw new IOException(File.Exists(error) ? File.ReadAllText(error) : "Capture Windows timed out.");
                    }
                    pipe.EndWaitForConnection(pending);
                    pipe.CopyTo(Console.OpenStandardOutput(), 1048576);
                    string errorFile = Path.Combine(directory, "error.txt");
                    if (File.Exists(errorFile)) throw new IOException(File.ReadAllText(errorFile));
                } finally {
                    Stop(directory); pipe.Dispose();
                    if (registered) {
                        for (int i = 0; i < 100 && !File.Exists(Path.Combine(directory, "done")); i++) Thread.Sleep(100);
                        PowerShell("Stop-ScheduledTask -TaskName " + Quote(task) + " -ErrorAction SilentlyContinue;" +
                            "Unregister-ScheduledTask -TaskName " + Quote(task) + " -Confirm:$false -ErrorAction SilentlyContinue");
                    }
                }
            }
            return 0;
        } catch (Exception error) { Console.Error.WriteLine(error.Message); return 1; }
    }
}
