// Temporary resolution trial on the identified Xiaomi monitor; no registry update.
using System;
using System.IO;
using System.Collections.Generic;
using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Threading;
using System.Web.Script.Serialization;
public static class DisplayTrial {
    [DllImport("user32.dll",CharSet=CharSet.Unicode,EntryPoint="EnumDisplaySettingsW")] static extern bool EnumMode(string device,int mode,[In,Out]byte[] data);
    [DllImport("user32.dll",CharSet=CharSet.Unicode,EntryPoint="ChangeDisplaySettingsExW")] static extern int ChangeMode(string device,[In,Out]byte[] data,IntPtr window,uint flags,IntPtr parameters);
    [DllImport("user32.dll")] static extern bool SetProcessDPIAware();
    [StructLayout(LayoutKind.Sequential)] struct Rect {public int left,top,right,bottom;}
    [DllImport("user32.dll")] static extern bool GetClientRect(IntPtr window,out Rect rect);
    static byte[] Read(string device,int index){byte[] d=new byte[220];BitConverter.GetBytes((short)220).CopyTo(d,68);return EnumMode(device,index,d)?d:null;}
    static int N(byte[] d,int offset){return BitConverter.ToInt32(d,offset);}
    static object Describe(byte[] d){return d==null?null:new{width=N(d,172),height=N(d,176),hz=N(d,184),bits=N(d,168)};}
    static object Game(){foreach(var p in Process.GetProcessesByName("eFootball"))using(p){Rect r;if(p.SessionId==Process.GetCurrentProcess().SessionId && GetClientRect(p.MainWindowHandle,out r))return new{pid=p.Id,width=r.right-r.left,height=r.bottom-r.top};}return null;}
    public static int Main(string[] args){
        if(args.Length!=1 || (args[0]!="720" && args[0]!="900" && args[0]!="probe"))return 1;
        SetProcessDPIAware();var json=new JavaScriptSerializer();string root=AppDomain.CurrentDomain.BaseDirectory;
        var routes=json.DeserializeObject(File.ReadAllText(Path.Combine(root,"gpu-route.json"))) as object[];
        int width=args[0]=="720"?1280:1600,height=args[0]=="720"?720:900;
        var results=new List<object>();
        foreach(Dictionary<string,object> route in routes){
            if((Convert.ToInt32(route["flags"])&1)==0)continue;
            bool xiaomi=false;foreach(Dictionary<string,object> mon in (object[])route["monitors"])
                if(((string)mon["id"]).IndexOf("XMI27A1",StringComparison.OrdinalIgnoreCase)>=0)xiaomi=true;
            if(!xiaomi)continue;
            string device=(string)route["name"];byte[] before=Read(device,-1),target=null;object gameBefore=Game();
            for(int i=0;i<1024;i++){byte[] mode=Read(device,i);if(mode==null)break;
                if(N(mode,172)==width && N(mode,176)==height && N(mode,184)==60 && N(mode,168)==32){target=mode;break;}}
            int? test=null,apply=null;
            if(args[0]!="probe"){
                if(target==null)throw new Exception("Requested 60 Hz mode is not supported");
                test=ChangeMode(device,target,IntPtr.Zero,2,IntPtr.Zero);
                if(test==0)apply=ChangeMode(device,target,IntPtr.Zero,0,IntPtr.Zero);
                Thread.Sleep(2000);
            }
            results.Add(new{device=device,before=Describe(before),after=Describe(Read(device,-1)),test=test,apply=apply,
                game_before=gameBefore,game_after=Game(),temporary=true});
        }
        File.WriteAllText(Path.Combine(root,"display-trial.json"),json.Serialize(results));
        return results.Count==1?0:2;
    }
}
