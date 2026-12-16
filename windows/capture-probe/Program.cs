using System.Diagnostics;
using System.Text.Json;

namespace GameDesk.CaptureProbe;

internal static class Program
{
    [STAThread]
    private static void Main(string[] args)
    {
        if (args is ["--pattern", var stateFile, var runSeconds] &&
            int.TryParse(runSeconds, out int patternDuration) && patternDuration is >= 1 and <= 120)
        {
            RunPattern(stateFile, patternDuration);
            return;
        }

        if (args is not [var mode, var file, var report, var rate, var seconds] ||
            mode is not ("--self-test" or "--efootball") ||
            !int.TryParse(rate, out int fps) || fps is not (30 or 60) ||
            !int.TryParse(seconds, out int duration) || duration is < 1 or > 120)
        {
            Environment.ExitCode = 2;
            return;
        }

        ApplicationConfiguration.Initialize();
        using var target = new TestPattern { Opacity = mode == "--self-test" ? 1 : 0 };
        target.Shown += async (_, _) =>
        {
            try
            {
                if (mode == "--self-test")
                    await Task.Delay(300);
                nint window = mode == "--self-test" ? target.Handle : FindGameWindow();
                var result = await WindowRecorder.RecordAsync(window, file, fps, TimeSpan.FromSeconds(duration));
                File.WriteAllText(report, JsonSerializer.Serialize(new { passed = true, pid = Environment.ProcessId,
                    result, sourcePaints = mode == "--self-test" ? target.Paints : (int?)null }));
            }
            catch (Exception error)
            {
                File.WriteAllText(report, JsonSerializer.Serialize(new { passed = false, error = error.ToString(),
                    sourcePaints = mode == "--self-test" ? target.Paints : (int?)null }));
                Environment.ExitCode = 1;
            }
            finally
            {
                target.Close();
            }
        };
        Application.Run(target);
    }

    private static void RunPattern(string stateFile, int duration)
    {
        ApplicationConfiguration.Initialize();
        using var target = new TestPattern { ShowInTaskbar = false };
        using var timeout = new System.Windows.Forms.Timer { Interval = duration * 1000 };
        timeout.Tick += (_, _) => target.Close();
        target.Shown += (_, _) =>
        {
            File.WriteAllText(stateFile, JsonSerializer.Serialize(new { window = target.Handle.ToInt64(),
                pid = Environment.ProcessId }));
            timeout.Start();
        };
        Application.Run(target);
    }

    private static nint FindGameWindow()
    {
        using var current = Process.GetCurrentProcess();
        foreach (var process in Process.GetProcessesByName("eFootball"))
        {
            using (process)
            {
                if (process.SessionId == current.SessionId && process.MainWindowHandle != 0)
                    return process.MainWindowHandle;
            }
        }
        throw new InvalidOperationException("Open the eFootball window on this Windows desktop before starting the capture test.");
    }

    private sealed class TestPattern : Form
    {
        private readonly System.Windows.Forms.Timer timer = new() { Interval = 15 };
        private readonly Font font = new("Segoe UI", 22);
        private readonly long start = Stopwatch.GetTimestamp();

        public int Paints { get; private set; }

        public TestPattern()
        {
            Text = "GameDesk capture test";
            FormBorderStyle = FormBorderStyle.None;
            ClientSize = new Size(1280, 720);
            StartPosition = FormStartPosition.CenterScreen;
            DoubleBuffered = true;
            timer.Tick += (_, _) => Invalidate();
            Shown += (_, _) => { if (Opacity > 0) timer.Start(); };
        }

        protected override bool ShowWithoutActivation => Opacity == 0 || !ShowInTaskbar;

        protected override void OnPaint(PaintEventArgs e)
        {
            Paints++;
            var elapsed = Stopwatch.GetElapsedTime(start);
            int x = (int)(elapsed.TotalMilliseconds / 3 % Math.Max(1, ClientSize.Width - 110));
            e.Graphics.Clear(Color.FromArgb(18, 29, 43));
            e.Graphics.FillRectangle(Brushes.CornflowerBlue, x, ClientSize.Height / 2, 110, 110);
            e.Graphics.DrawString($"{elapsed.TotalSeconds:0.000} s", font, Brushes.White, 35, 35);
        }

        protected override void Dispose(bool disposing)
        {
            if (disposing)
            {
                timer.Dispose();
                font.Dispose();
            }
            base.Dispose(disposing);
        }
    }
}
