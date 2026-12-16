using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Text.RegularExpressions;
using System.Threading;
using System.Web.Script.Serialization;

public static class GameDeskCapture {
    static readonly string Root = AppDomain.CurrentDomain.BaseDirectory;
    static readonly JavaScriptSerializer Json = new JavaScriptSerializer();
    static Dictionary<string, object> Read(string file) {
        return Json.Deserialize<Dictionary<string, object>>(File.ReadAllText(file));
    }
    static bool GameRunning() {
        bool found = false;
        int session = Process.GetCurrentProcess().SessionId;
        foreach (Process process in Process.GetProcessesByName("eFootball")) {
            using (process) { if (process.SessionId == session) found = true; }
        }
        return found;
    }
    public static int Main(string[] args) {
        if (args.Length != 1 || !Regex.IsMatch(args[0], "^[a-f0-9]{32}$")) return 1;
        string id = args[0], directory = Path.Combine(Root, "sessions", id);
        string stop = Path.Combine(directory, "stop");
        Process process = null;
        GameDesk.LoopbackAudio audio = null;
        try {
            var cfg = Read(Path.Combine(Root, "record-config.json"));
            var state = Read(Path.Combine(directory, "session.json"));
            int width = Convert.ToInt32(cfg["width"]), height = Convert.ToInt32(cfg["height"]), rate = Convert.ToInt32(cfg["fps"]);
            bool desktop = Convert.ToBoolean(state["allow_desktop"]);
            if (width < 320 || width > 1920 || height < 180 || height > 1080 || rate < 1 || rate > 60 ||
                width % 2 != 0 || height % 2 != 0) throw new ArgumentException("Invalid capture dimensions.");
            audio = new GameDesk.LoopbackAudio();
            audio.Start("gamedesk-audio-" + id);
            string codec = cfg.ContainsKey("transport_codec") ? Convert.ToString(cfg["transport_codec"]) : "h264_nvenc";
            if (codec != "h264_nvenc" && codec != "h264_qsv" && codec != "utvideo") throw new ArgumentException("Invalid transport codec.");
            // A display on another adapter cannot be handed directly to NVENC.
            // Copy pixels, then let NVIDIA encode; no CPU compression or scaling.
            string filter = "ddagrab=framerate=" + rate + ":draw_mouse=0:video_size=" + width + "x" + height +
                ",hwdownload,format=bgra,format=bgr0";
            string encoding = "-c:v h264_nvenc -preset p1 -tune ll -profile:v high -rc cbr " +
                "-b:v 12M -maxrate 12M -bufsize 6M -g 120 -bf 0 -rc-lookahead 0 -surfaces 8 ";
            if (codec == "h264_qsv") {
                // Keep desktop capture, color conversion, and encoding on Intel.
                // Direct mapping must succeed; never fall back to CPU transfer/encoding.
                filter = "ddagrab=framerate=" + rate + ":draw_mouse=0:video_size=" + width + "x" + height +
                    ",hwmap=derive_device=qsv:mode=direct,format=qsv,vpp_qsv=format=nv12:async_depth=1";
                encoding = "-c:v h264_qsv -preset veryfast -async_depth 1 -look_ahead 0 " +
                    "-b:v 12M -maxrate 12M -bufsize 6M -g 120 -bf 0 ";
            }
            if (codec == "utvideo") {
                filter = "ddagrab=framerate=" + rate + ":draw_mouse=0,hwdownload,format=bgra,scale=" +
                    width + ":" + height + ":flags=fast_bilinear:out_color_matrix=bt709:out_range=tv,format=yuv420p";
                encoding = "-c:v utvideo -pred left -threads:v 2 -pix_fmt yuv420p ";
            }
            string input = codec == "h264_qsv" ?
                "-init_hw_device d3d11va=desktop:,vendor_id=0x8086 -filter_hw_device desktop -filter_complex \"" + filter + "\" " :
                "-f lavfi -i \"" + filter + "\" ";
            string arguments = "-hide_banner -loglevel warning -filter_threads 1 -filter_complex_threads 1 " +
                input + "-an " + encoding +
                "-colorspace bt709 -color_primaries bt709 -color_trc bt709 -color_range tv " +
                "-progress \"" + Path.Combine(directory, "progress.txt") + "\" -stats_period 0.5 -f nut -y \"\\\\.\\pipe\\gamedesk-video-" + id + "\"";
            ProcessStartInfo info = new ProcessStartInfo(Path.Combine(Root, "ffmpeg.exe"), arguments);
            info.UseShellExecute = false; info.CreateNoWindow = true;
            info.RedirectStandardInput = true; info.RedirectStandardError = true;
            process = Process.Start(info);
            var errors = process.StandardError.ReadToEndAsync();
            File.WriteAllText(Path.Combine(directory, "worker.json"), Json.Serialize(new {
                pid = process.Id, capture_pid = Process.GetCurrentProcess().Id,
                session = process.SessionId, transport_codec = codec, started = DateTime.UtcNow.ToString("o")
            }));
            while (!process.HasExited) {
                if (audio.Error != null) throw new IOException("Audio capture: " + audio.Error);
                if (File.Exists(stop) || (!desktop && !GameRunning())) {
                    process.StandardInput.WriteLine("q"); process.StandardInput.Flush();
                    if (!process.WaitForExit(5000)) process.Kill();
                    break;
                }
                Thread.Sleep(200);
            }
            process.WaitForExit();
            string log = errors.GetAwaiter().GetResult();
            File.WriteAllText(Path.Combine(directory, "capture.log"), log);
            if (process.ExitCode != 0 && !File.Exists(stop)) throw new IOException("FFmpeg capture: " + log);
            return 0;
        } catch (Exception error) {
            File.WriteAllText(Path.Combine(directory, "error.txt"), error.Message);
            return 1;
        } finally {
            if (process != null) { if (!process.HasExited) process.Kill(); process.Dispose(); }
            if (audio != null) audio.Dispose();
            File.WriteAllText(Path.Combine(directory, "done"), "done");
        }
    }
}
