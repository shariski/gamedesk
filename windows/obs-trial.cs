// Bounded, isolated OBS trial. Never starts at login or changes the game.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;

public static class GameDeskObsTrial {
    static readonly string Root=AppDomain.CurrentDomain.BaseDirectory;
    static readonly JavaScriptSerializer Json=new JavaScriptSerializer();
    delegate bool WindowCallback(IntPtr window,IntPtr param);
    [DllImport("user32.dll")] static extern bool EnumWindows(WindowCallback callback,IntPtr param);
    [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr window,out uint pid);
    [DllImport("user32.dll",CharSet=CharSet.Unicode)] static extern int GetWindowText(IntPtr window,StringBuilder text,int size);
    [DllImport("user32.dll")] static extern bool PostMessage(IntPtr window,uint message,IntPtr wparam,IntPtr lparam);
    [StructLayout(LayoutKind.Sequential)] struct Memory {public uint length,load;public ulong total,free,pageTotal,pageFree,virtualTotal,virtualFree,extendedFree;}
    [DllImport("kernel32.dll")]static extern bool GlobalMemoryStatusEx(ref Memory memory);
    static void Save(object value){File.WriteAllText(Path.Combine(Root,"obs-trial-state.json"),Json.Serialize(value));}
    static void Close(Process process) {
        if(process==null || process.HasExited)return;
        var clock=Stopwatch.StartNew();
        while(!process.HasExited && clock.ElapsedMilliseconds<10000){
        EnumWindows((window,unused)=>{
            uint pid;GetWindowThreadProcessId(window,out pid);
            if(pid==process.Id){var title=new StringBuilder(512);GetWindowText(window,title,title.Capacity);
                if(title.ToString().Contains("OBS"))PostMessage(window,0x0010,IntPtr.Zero,IntPtr.Zero);}
            return true;
        },IntPtr.Zero);
        process.WaitForExit(1000);
        }
        if(!process.HasExited){process.Kill();process.WaitForExit();}
    }
    public static int Main(string[]args) {
        if(args.Length!=1 || (args[0]!="probe" && args[0]!="record"))return 1;
        Process process=null;
        try {
            if(Process.GetProcessesByName("obs64").Length!=0)throw new Exception("An OBS instance is already running; trial refused.");
            string obs=Path.GetFullPath(Path.Combine(Root,"..","obs"));
            string stop=Path.Combine(Root,"obs-trial.stop");if(File.Exists(stop))File.Delete(stop);
            string config=Path.Combine(obs,"config","obs-studio");
            string videos=Path.Combine(Root,"obs-trial-videos");Directory.CreateDirectory(videos);
            var info=new ProcessStartInfo(Path.Combine(obs,"bin","64bit","obs64.exe"),
                "--portable --profile GameDesk --collection GameDesk --minimize-to-tray --disable-updater --disable-shutdown-check --disable-missing-files-check"+
                (args[0]=="record"?" --startrecording":""));
            info.WorkingDirectory=Path.Combine(obs,"bin","64bit");info.UseShellExecute=false;
            process=Process.Start(info);
            Save(new{phase="starting",pid=process.Id,mode=args[0],time=DateTime.UtcNow.ToString("o")});
            var samples=new List<object>();
            Process game=null;foreach(var candidate in Process.GetProcessesByName("eFootball")){
                if(candidate.SessionId==Process.GetCurrentProcess().SessionId){game=candidate;break;}candidate.Dispose();}
            double previousCpu=0,previousGameCpu=0;long previousTime=0;
            var clock=Stopwatch.StartNew();long? ready=null;string reason="time_limit";
            while(!process.HasExited && clock.ElapsedMilliseconds<60000) {
                if(File.Exists(stop)){reason="manual_stop";break;}
                bool output=false;
                if(args[0]=="record")foreach(string f in Directory.GetFiles(videos,"*.mkv")) {
                    var file=new FileInfo(f);
                    if(file.LastWriteTimeUtc>=process.StartTime.ToUniversalTime() && file.Length>4096)output=true;
                }
                if(args[0]=="probe") {
                    string logs=Path.Combine(config,"logs");
                    if(Directory.Exists(logs))foreach(string log in Directory.GetFiles(logs,"*.txt")) {
                        if(File.GetLastWriteTimeUtc(log)>=process.StartTime.ToUniversalTime())
                            using(var f=new FileStream(log,FileMode.Open,FileAccess.Read,FileShare.ReadWrite))
                            using(var reader=new StreamReader(f))if(reader.ReadToEnd().Contains("Loaded scenes:"))output=true;
                    }
                }
                if(output && ready==null){ready=clock.ElapsedMilliseconds;Save(new{phase=args[0]=="record"?"recording":"probing",pid=process.Id,mode=args[0]});}
                int seconds=args[0]=="record"?20:2;
                if(ready!=null && clock.ElapsedMilliseconds-ready.Value>=seconds*1000)break;
                if(clock.ElapsedMilliseconds-previousTime>=1000){
                    process.Refresh();double cpu=process.TotalProcessorTime.TotalSeconds,gameCpu=0;
                    if(game!=null && !game.HasExited){game.Refresh();gameCpu=game.TotalProcessorTime.TotalSeconds;}
                    Memory memory=new Memory();memory.length=(uint)Marshal.SizeOf(memory);GlobalMemoryStatusEx(ref memory);
                    double elapsed=(clock.ElapsedMilliseconds-previousTime)/1000.0;
                    if(previousTime>0)samples.Add(new{seconds=clock.ElapsedMilliseconds/1000.0,recording=ready!=null,
                        obs_cpu_percent=Math.Round((cpu-previousCpu)/elapsed/Environment.ProcessorCount*100,2),
                        game_cpu_percent=Math.Round((gameCpu-previousGameCpu)/elapsed/Environment.ProcessorCount*100,2),
                        obs_working_set_mb=process.WorkingSet64/1048576,free_ram_mb=memory.free/1048576});
                    previousCpu=cpu;previousGameCpu=gameCpu;previousTime=clock.ElapsedMilliseconds;
                }
                Thread.Sleep(200);
            }
            Close(process);
            if(game!=null)game.Dispose();
            Save(new{phase="finished",pid=process.Id,mode=args[0],reason=reason,ready=ready!=null,exit_code=process.ExitCode,metrics=samples});
            return 0;
        }catch(Exception error){Close(process);Save(new{phase="error",error=error.Message});return 1;}
    }
}
