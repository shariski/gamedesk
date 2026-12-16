// Temporary streaming host watchdog and native performance sampler. No recording.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Threading;
using System.Web.Script.Serialization;
public static class SunshineTrial {
    static readonly string Root=AppDomain.CurrentDomain.BaseDirectory;
    static readonly JavaScriptSerializer Json=new JavaScriptSerializer();
    [StructLayout(LayoutKind.Sequential)] struct Memory {public uint length,load;public ulong total,free,pageTotal,pageFree,virtualTotal,virtualFree,extendedFree;}
    [DllImport("kernel32.dll")] static extern bool GlobalMemoryStatusEx(ref Memory memory);
    [DllImport("kernel32.dll")] static extern bool AttachConsole(uint pid);
    [DllImport("kernel32.dll")] static extern bool FreeConsole();
    [DllImport("kernel32.dll")] static extern bool SetConsoleCtrlHandler(IntPtr handler,bool add);
    [DllImport("kernel32.dll")] static extern bool GenerateConsoleCtrlEvent(uint type,uint group);
    [DllImport("gdi32.dll")] static extern int D3DKMTGetProcessSchedulingPriorityClass(IntPtr process,out int priority);
    [DllImport("gdi32.dll")] static extern int D3DKMTSetProcessSchedulingPriorityClass(IntPtr process,int priority);
    static void Save(object value){File.WriteAllText(Path.Combine(Root,"trial-state.json"),Json.Serialize(value));}
    static void Close(Process p){
        if(p==null || p.HasExited)return;
        if(AttachConsole((uint)p.Id)){
            SetConsoleCtrlHandler(IntPtr.Zero,true);
            GenerateConsoleCtrlEvent(0,0);p.WaitForExit(5000);FreeConsole();
            SetConsoleCtrlHandler(IntPtr.Zero,false);
        }
        if(!p.HasExited){p.Kill();p.WaitForExit();}
    }
    public static int Main(string[] args){
        Process host=null,game=null;var samples=new List<object>();
        try{
            bool background=args.Length==1 && (args[0]=="background" || args[0]=="below-normal");
            bool belowNormal=args.Length==1 && args[0]=="below-normal";
            if(args.Length>1 || (args.Length==1 && !background))throw new Exception("Unsupported trial mode");
            if(Process.GetProcessesByName("sunshine").Length!=0)throw new Exception("Sunshine already running");
            string stop=Path.Combine(Root,"trial.stop");if(File.Exists(stop))File.Delete(stop);
            var info=new ProcessStartInfo(Path.Combine(Root,"sunshine.exe"),"\""+Path.Combine(Root,"trial.conf")+"\"");
            info.WorkingDirectory=Root;info.UseShellExecute=false;info.CreateNoWindow=false;info.WindowStyle=ProcessWindowStyle.Minimized;
            host=Process.Start(info);Save(new{phase="hosting",pid=host.Id});
            var clock=Stopwatch.StartNew();double previousHost=0,previousGame=0;long previousTime=0;
            while(!host.HasExited && clock.ElapsedMilliseconds<900000 && !File.Exists(stop)){
                Thread.Sleep(1000);if(host.HasExited)break;
                int gpuPriority=-1,gpuStatus=D3DKMTGetProcessSchedulingPriorityClass(host.Handle,out gpuPriority);
                if(background){
                    var cpuPriority=belowNormal?ProcessPriorityClass.BelowNormal:ProcessPriorityClass.Normal;
                    if(host.PriorityClass!=cpuPriority)host.PriorityClass=cpuPriority;
                    if(gpuStatus!=0)throw new Exception("Unable to read host GPU priority: "+gpuStatus);
                    if(gpuPriority!=2){
                        int status=D3DKMTSetProcessSchedulingPriorityClass(host.Handle,2);
                        if(status!=0)throw new Exception("Unable to normalize host GPU priority: "+status);
                        gpuStatus=D3DKMTGetProcessSchedulingPriorityClass(host.Handle,out gpuPriority);
                        if(gpuStatus!=0 || gpuPriority!=2)throw new Exception("Host GPU priority verification failed");
                    }
                }
                if(game==null || game.HasExited){game=null;foreach(var p in Process.GetProcessesByName("eFootball")){if(p.SessionId==Process.GetCurrentProcess().SessionId){game=p;break;}p.Dispose();}previousGame=0;}
                host.Refresh();double hc=host.TotalProcessorTime.TotalSeconds,gc=0;
                if(game!=null){game.Refresh();gc=game.TotalProcessorTime.TotalSeconds;}
                Memory memory=new Memory();memory.length=(uint)Marshal.SizeOf(memory);GlobalMemoryStatusEx(ref memory);
                double elapsed=(clock.ElapsedMilliseconds-previousTime)/1000.0;
                if(previousTime>0)samples.Add(new{seconds=clock.ElapsedMilliseconds/1000.0,utc=DateTime.UtcNow.ToString("o"),
                    host_cpu_percent=Math.Round((hc-previousHost)/elapsed/Environment.ProcessorCount*100,2),
                    game_cpu_percent=previousGame>0?Math.Round((gc-previousGame)/elapsed/Environment.ProcessorCount*100,2):0,
                    host_working_set_mb=host.WorkingSet64/1048576,free_ram_mb=memory.free/1048576,
                    host_cpu_priority=host.PriorityClass.ToString(),host_gpu_priority=gpuPriority,background_mode=background});
                previousTime=clock.ElapsedMilliseconds;previousHost=hc;previousGame=gc;
                if(samples.Count%5==0)File.WriteAllText(Path.Combine(Root,"trial-metrics.json"),Json.Serialize(samples));
            }
            Close(host);Save(new{phase="finished",exit_code=host.ExitCode,metrics=samples});return 0;
        }catch(Exception e){Close(host);Save(new{phase="error",error=e.Message,metrics=samples});return 1;}
        finally{if(game!=null)game.Dispose();if(host!=null)host.Dispose();}
    }
}
