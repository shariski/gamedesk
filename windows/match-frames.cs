// Small grayscale UI observations only. No video encoder, ETW, or persistent images.
using System;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.IO;
using System.IO.Pipes;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Web.Script.Serialization;

public static class GameDeskMatchFrames {
    struct Rect { public int left, top, right, bottom; }
    struct Point { public int x,y; }
    [DllImport("user32.dll")] static extern bool SetProcessDPIAware();
    [DllImport("user32.dll")] static extern bool GetClientRect(IntPtr window,out Rect rect);
    [DllImport("user32.dll")] static extern bool ClientToScreen(IntPtr window,ref Point point);
    [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr window,out uint pid);
    static Process Game() {
        int session=Process.GetCurrentProcess().SessionId;
        foreach(Process p in Process.GetProcessesByName("eFootball")) {
            if(p.SessionId==session && p.MainWindowHandle!=IntPtr.Zero)return p;
            p.Dispose();
        }
        return null;
    }
    static string Snapshot(Process game) {
        uint foreground;GetWindowThreadProcessId(GetForegroundWindow(),out foreground);
        if(foreground!=game.Id)return null;
        Rect rect;Point point=new Point();
        if(!GetClientRect(game.MainWindowHandle,out rect))return null;
        ClientToScreen(game.MainWindowHandle,ref point);
        int w=rect.right-rect.left,h=rect.bottom-rect.top;
        if(w<320 || h<180 || w>7680 || h>4320)return null;
        using(Bitmap source=new Bitmap(w,h))
        using(Graphics capture=Graphics.FromImage(source)) {
            capture.CopyFromScreen(point.x,point.y,0,0,source.Size);
            return Convert.ToBase64String(Gray(source));
        }
    }
    public static byte[] Gray(Bitmap source) {
            using(Bitmap small=new Bitmap(320,180,PixelFormat.Format24bppRgb)) {
                using(Graphics graphics=Graphics.FromImage(small)) {
                    graphics.InterpolationMode=InterpolationMode.HighQualityBilinear;
                    graphics.PixelOffsetMode=PixelOffsetMode.HighQuality;
                    graphics.DrawImage(source,new Rectangle(0,0,320,180));
                }
                BitmapData data=small.LockBits(new Rectangle(0,0,320,180),ImageLockMode.ReadOnly,PixelFormat.Format24bppRgb);
                try {
                    byte[] rgb=new byte[data.Stride*180],gray=new byte[320*180];
                    Marshal.Copy(data.Scan0,rgb,0,rgb.Length);
                    for(int y=0;y<180;y++)for(int x=0;x<320;x++) {
                        int i=y*data.Stride+x*3;
                        gray[y*320+x]=(byte)((299*rgb[i+2]+587*rgb[i+1]+114*rgb[i]+500)/1000);
                    }
                    return gray;
                } finally {small.UnlockBits(data);}
            }
    }
    public static int Main(string[] args) {
        if(args.Length!=1 || !Regex.IsMatch(args[0],"^[a-f0-9]{32}$"))return 1;
        string root=AppDomain.CurrentDomain.BaseDirectory;
        string directory=Path.Combine(root,"sessions",args[0]);
        var json=new JavaScriptSerializer();
        try {
            SetProcessDPIAware();
            using(var pipe=new NamedPipeClientStream(".","gamedesk-watch-"+args[0],PipeDirection.Out)) {
                pipe.Connect(25000);
                using(var writer=new StreamWriter(pipe,new UTF8Encoding(false))) {
                    writer.AutoFlush=true;
                    int missing=0;bool seen=false;
                    while(!File.Exists(Path.Combine(directory,"stop"))) {
                        Process game=Game();
                        if(game!=null) {seen=true;missing=0;} else if(++missing>=(seen?3:30))break;
                        long timestamp=(long)(DateTime.UtcNow-new DateTime(1970,1,1)).TotalMilliseconds;
                        string gray=null;int pid=0;
                        if(game!=null)using(game){pid=game.Id;gray=Snapshot(game);}
                        writer.WriteLine(json.Serialize(new {timestamp_ms=timestamp,game_pid=pid,gray=gray}));
                        Thread.Sleep(500);
                    }
                }
            }
            return 0;
        }catch(Exception e){File.WriteAllText(Path.Combine(directory,"error.txt"),e.Message);return 1;}
        finally{File.WriteAllText(Path.Combine(directory,"done"),"done");}
    }
}
