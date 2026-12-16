// Calibration only: periodic game-window JPEGs and per-second UDP metadata.
// No video recording, packet payloads, game-memory reads, or network modifications.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Imaging;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Runtime.InteropServices;
using System.Text.RegularExpressions;
using System.Threading;
using System.Web.Script.Serialization;
using Microsoft.Diagnostics.Tracing;
using Microsoft.Diagnostics.Tracing.Session;

public static class GameDeskMatchObserver {
    static readonly string Root = AppDomain.CurrentDomain.BaseDirectory;
    static readonly JavaScriptSerializer Json = new JavaScriptSerializer();
    static readonly object Gate = new object();
    static Dictionary<string, long[]> traffic = new Dictionary<string, long[]>();
    static volatile int gamePid;
    static volatile bool stopping;
    static long packets;
    struct Rect { public int left, top, right, bottom; }
    struct Point { public int x, y; }
    [DllImport("user32.dll")] static extern bool SetProcessDPIAware();
    [DllImport("user32.dll")] static extern bool GetClientRect(IntPtr window, out Rect rect);
    [DllImport("user32.dll")] static extern bool ClientToScreen(IntPtr window, ref Point point);
    [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr window, out uint pid);
    [DllImport("user32.dll")] static extern int GetSystemMetrics(int metric);
    static long Now() { return (long)(DateTime.UtcNow - new DateTime(1970,1,1)).TotalMilliseconds; }
    static string ReadShared(string file) {
        for (int attempt=0; ; attempt++) {
            try {
                using (var stream = new FileStream(file, FileMode.Open, FileAccess.Read,
                                                  FileShare.ReadWrite | FileShare.Delete))
                using (var reader = new StreamReader(stream)) return reader.ReadToEnd();
            } catch (IOException) {
                if (attempt>=9) throw;
                Thread.Sleep(25);
            }
        }
    }
    static void Save(string file, object data) {
        string tmp = file + ".tmp";
        File.WriteAllText(tmp, Json.Serialize(data));
        for (int attempt=0; ; attempt++) {
            try {
                if (File.Exists(file)) File.Replace(tmp, file, null); else File.Move(tmp, file);
                return;
            } catch (IOException) {
                if (attempt>=9) throw;
                Thread.Sleep(25);
            }
        }
    }
    static Process Game() {
        int session = Process.GetCurrentProcess().SessionId;
        foreach (Process process in Process.GetProcessesByName("eFootball")) {
            if (process.SessionId == session && process.MainWindowHandle != IntPtr.Zero) return process;
            process.Dispose();
        }
        return null;
    }
    static string Address(object value) {
        if (value is uint) return new IPAddress(BitConverter.GetBytes((uint)value)).ToString();
        if (value is int) return new IPAddress(BitConverter.GetBytes(unchecked((uint)(int)value))).ToString();
        if (value is byte[]) return new IPAddress((byte[])value).ToString();
        return Convert.ToString(value);
    }
    static void Network(TraceEvent e) {
        int id = (int)e.ID;
        if (id != 42 && id != 43 && id != 58 && id != 59) return;
        try {
            int pid = Convert.ToInt32(e.PayloadByName("PID"));
            if (pid == 0 || pid != gamePid) return;
            ushort sport=unchecked((ushort)IPAddress.NetworkToHostOrder(unchecked((short)Convert.ToInt32(e.PayloadByName("sport")))));
            ushort dport=unchecked((ushort)IPAddress.NetworkToHostOrder(unchecked((short)Convert.ToInt32(e.PayloadByName("dport")))));
            string key = Address(e.PayloadByName("saddr")) + ":" + sport + " > " +
                Address(e.PayloadByName("daddr")) + ":" + dport + " event=" + id;
            long size = Convert.ToInt64(e.PayloadByName("size"));
            lock (Gate) {
                if (!traffic.ContainsKey(key) && traffic.Count < 256) traffic[key] = new long[2];
                if (traffic.ContainsKey(key)) { traffic[key][0]++; traffic[key][1] += size; }
                packets++;
            }
        } catch { } // Ignore events whose schema does not expose the expected UDP fields.
    }
    static long Snapshot(string path, Process game, bool fixture) {
        Rect rect; Point point = new Point();
        if (fixture) rect = new Rect { right=GetSystemMetrics(0), bottom=GetSystemMetrics(1) };
        else {
            uint foreground; GetWindowThreadProcessId(GetForegroundWindow(), out foreground);
            if (foreground != game.Id) return 0;
            if (!GetClientRect(game.MainWindowHandle, out rect)) return 0;
            ClientToScreen(game.MainWindowHandle, ref point);
        }
        int width=rect.right-rect.left, height=rect.bottom-rect.top;
        if (width<320 || height<180 || width>7680 || height>4320) return 0;
        int outputWidth=Math.Min(1280,width), outputHeight=height*outputWidth/width;
        using (Bitmap source = new Bitmap(width,height))
        using (Graphics graphics = Graphics.FromImage(source)) {
            graphics.CopyFromScreen(point.x,point.y,0,0,source.Size);
            using (Bitmap image = new Bitmap(source,new Size(outputWidth,outputHeight))) {
                ImageCodecInfo jpeg=null;
                foreach(var codec in ImageCodecInfo.GetImageEncoders()) if(codec.MimeType=="image/jpeg") jpeg=codec;
                using(EncoderParameters options=new EncoderParameters(1)) {
                    options.Param[0]=new EncoderParameter(System.Drawing.Imaging.Encoder.Quality,60L);
                    image.Save(path,jpeg,options);
                }
            }
        }
        return new FileInfo(path).Length;
    }
    static int Observe(string directory, string id) {
        SetProcessDPIAware();
        var cfg=Json.Deserialize<Dictionary<string,object>>(File.ReadAllText(Path.Combine(directory,"session.json")));
        bool fixture=cfg.ContainsKey("test") && Convert.ToBoolean(cfg["test"]);
        int seconds=Math.Max(5,Math.Min(2400,Convert.ToInt32(cfg["seconds"])));
        string frames=Path.Combine(directory,"frames");Directory.CreateDirectory(frames);
        TraceEventSession session=null;Thread consumer=null;
        string networkError=null, reason="time_limit";
        long start=Now(), bytes=0;int count=0, absent=0;bool seen=false;
        using(StreamWriter timeline=new StreamWriter(Path.Combine(directory,"timeline.jsonl"))) {
            timeline.AutoFlush=true;
            try {
                try {
                    session=new TraceEventSession("GameDesk-Calibrate-"+id);
                    session.BufferSizeMB=4;
                    session.Source.Dynamic.All+=Network;
                    session.EnableProvider("Microsoft-Windows-Kernel-Network",TraceEventLevel.Verbose,0x30);
                    var active=session;
                    consumer=new Thread(()=>{try{active.Source.Process();}catch(Exception ex){if(!stopping)networkError=ex.Message;}});
                    consumer.IsBackground=true;consumer.Start();
                } catch(Exception error) {networkError=error.Message;}
                while(Now()-start<seconds*1000L) {
                    if(File.Exists(Path.Combine(directory,"stop"))){reason="manual_stop";break;}
                    Process game=Game();gamePid=fixture?Process.GetCurrentProcess().Id:(game==null?0:game.Id);
                    if(game!=null) {seen=true;absent=0;} else if(seen && ++absent>=3) {reason="game_exited";break;}
                    long timestamp=Now();string frame=null;
                    if(fixture || game!=null) {
                        string name=timestamp+".jpg";long size=Snapshot(Path.Combine(frames,name),game,fixture);
                        if(size>0){frame="frames/"+name;bytes+=size;count++;}
                    }
                    if(game!=null)game.Dispose();
                    Dictionary<string,long[]> flows;
                    lock(Gate){flows=traffic;traffic=new Dictionary<string,long[]>();}
                    timeline.WriteLine(Json.Serialize(new {timestamp_ms=timestamp,game_pid=gamePid,frame=frame,udp=flows}));
                    Save(Path.Combine(directory,"status.json"),new {phase="collecting",id=id,frames=count,bytes=bytes,udp_packets=packets,network_error=networkError});
                    if(bytes>=200L*1024*1024){reason="storage_limit";break;}
                    if(fixture)using(UdpClient sender=new UdpClient()){
                        byte[] payload=System.Text.Encoding.ASCII.GetBytes("gamedesk-calibration-test");
                        for(int i=0;i<10;i++)sender.Send(payload,payload.Length,"127.0.0.1",47891);
                    }
                    Thread.Sleep(1000);
                }
            } catch(Exception error){reason="error";networkError=error.Message;}
            finally {
                stopping=true;
                if(session!=null){session.Dispose();}
                if(consumer!=null)consumer.Join(3000);
                Save(Path.Combine(directory,"summary.json"),new {phase=reason=="error"?"error":"complete",id=id,reason=reason,
                    frames=count,bytes=bytes,udp_packets=packets,network_error=networkError,game_seen=seen,test=fixture,
                    peak_working_set_mb=Process.GetCurrentProcess().PeakWorkingSet64/1048576});
            }
        }
        return reason=="error"?1:0;
    }
    public static int Main(string[] args) {
        if(args.Length!=2 || !Regex.IsMatch(args[1],"^[a-f0-9]{32}$"))return 1;
        string directory=Path.Combine(Root,"calibrations",args[1]);
        try {
            if(args[0]=="observe")return Observe(directory,args[1]);
            if(args[0]=="stop"){File.WriteAllText(Path.Combine(directory,"stop"),"stop");return 0;}
            if(args[0]=="status") {
                string file=Path.Combine(directory,"summary.json");
                if(!File.Exists(file))file=Path.Combine(directory,"status.json");
                Console.WriteLine(File.Exists(file)?ReadShared(file):"{\"phase\":\"starting\"}");return 0;
            }
        }catch(Exception error){Console.Error.WriteLine(error.Message);return 1;}
        return 1;
    }
}
