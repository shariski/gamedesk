// On-demand Sunshine owner. Stops when the game ends or the Mac lease expires.
using System;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Threading;
using System.Web.Script.Serialization;
public static class SunshineHost {
    static readonly string Root=AppDomain.CurrentDomain.BaseDirectory;
    static readonly JavaScriptSerializer Json=new JavaScriptSerializer();
    [DllImport("kernel32.dll")] static extern bool AttachConsole(uint pid);
    [DllImport("kernel32.dll")] static extern bool FreeConsole();
    [DllImport("kernel32.dll")] static extern bool SetConsoleCtrlHandler(IntPtr handler,bool add);
    [DllImport("kernel32.dll")] static extern bool GenerateConsoleCtrlEvent(uint type,uint group);
    [DllImport("gdi32.dll")] static extern int D3DKMTGetProcessSchedulingPriorityClass(IntPtr process,out int priority);
    [DllImport("gdi32.dll")] static extern int D3DKMTSetProcessSchedulingPriorityClass(IntPtr process,int priority);
    static void Save(object value){
        string file=Path.Combine(Root,"host-state.json"),temp=file+".new";
        File.WriteAllText(temp,Json.Serialize(value));
        if(File.Exists(file))File.Replace(temp,file,null);else File.Move(temp,file);
    }
    static bool GamePresent(){
        bool found=false;
        foreach(var p in Process.GetProcessesByName("eFootball"))using(p){
            if(p.SessionId==Process.GetCurrentProcess().SessionId)found=true;
        }
        return found;
    }
    static void Close(Process p){
        if(p==null || p.HasExited)return;
        if(AttachConsole((uint)p.Id)){
            SetConsoleCtrlHandler(IntPtr.Zero,true);GenerateConsoleCtrlEvent(0,0);
            p.WaitForExit(5000);FreeConsole();SetConsoleCtrlHandler(IntPtr.Zero,false);
        }
        if(!p.HasExited){p.Kill();p.WaitForExit();}
    }
    public static int Main(string[] args){
        string stop=Path.Combine(Root,"host.stop"),lease=Path.Combine(Root,"host.lease");
        if(args.Length!=1)return 1;
        if(args[0]=="heartbeat"){File.WriteAllText(lease,DateTime.UtcNow.ToString("o"));return 0;}
        if(args[0]=="stop"){File.WriteAllText(stop,"stop");return 0;}
        if(args[0]!="serve")return 1;
        bool created;
        using(var mutex=new Mutex(true,"Local\\GameDeskSunshineHost",out created)){
            if(!created)return 0;
            Process host=null;
            try{
                if(!GamePresent())throw new Exception("eFootball is not running in this desktop session");
                if(Process.GetProcessesByName("sunshine").Length!=0)throw new Exception("Another Sunshine instance is running");
                if(File.Exists(stop))File.Delete(stop);
                File.WriteAllText(lease,DateTime.UtcNow.ToString("o"));
                var info=new ProcessStartInfo(Path.Combine(Root,"sunshine.exe"),"\""+Path.Combine(Root,"trial.conf")+"\"");
                info.WorkingDirectory=Root;info.UseShellExecute=false;info.CreateNoWindow=false;info.WindowStyle=ProcessWindowStyle.Hidden;
                host=Process.Start(info);int missing=0;string reason="host_exited";
                var clock=Stopwatch.StartNew();
                while(!host.HasExited){
                    if(File.Exists(stop)){reason="requested";break;}
                    if(!File.Exists(lease) || (DateTime.UtcNow-File.GetLastWriteTimeUtc(lease)).TotalSeconds>90){reason="mac_lease_expired";break;}
                    missing=GamePresent()?0:missing+1;
                    if(missing>=5){reason="game_exited";break;}
                    host.Refresh();if(host.PriorityClass!=ProcessPriorityClass.Normal)host.PriorityClass=ProcessPriorityClass.Normal;
                    int priority,status=D3DKMTGetProcessSchedulingPriorityClass(host.Handle,out priority);
                    if(status!=0){
                        // The process has no GPU scheduling context until D3D initialization.
                        if(clock.Elapsed.TotalSeconds>30)throw new Exception("Cannot read GPU scheduling priority: "+status);
                        Thread.Sleep(1000);continue;
                    }
                    if(priority!=2 && D3DKMTSetProcessSchedulingPriorityClass(host.Handle,2)!=0)throw new Exception("Cannot normalize GPU scheduling priority");
                    if(((int)clock.Elapsed.TotalSeconds)%5==0)Save(new{phase="hosting",pid=host.Id,controller_pid=Process.GetCurrentProcess().Id,
                        uptime_seconds=(int)clock.Elapsed.TotalSeconds,cpu_priority=host.PriorityClass.ToString(),gpu_priority=2,updated=DateTime.UtcNow.ToString("o")});
                    Thread.Sleep(1000);
                }
                Close(host);Save(new{phase="stopped",reason=reason,exit_code=host.ExitCode,updated=DateTime.UtcNow.ToString("o")});return 0;
            }catch(Exception e){Close(host);Save(new{phase="error",error=e.Message,updated=DateTime.UtcNow.ToString("o")});return 1;}
            finally{if(host!=null)host.Dispose();mutex.ReleaseMutex();}
        }
    }
}
