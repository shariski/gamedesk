// Mac-style app switching and region screenshot for injected Deskflow shortcuts.
// Ordinary typing is neither recorded nor modified. Physical Ctrl+Tab passes through.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Threading;
using System.Windows.Forms;

public struct SwitcherKey {
    public int Key; public bool Up;
    public SwitcherKey(int key,bool up) {Key=key;Up=up;}
}

public sealed class SwitcherState {
    public const int Ctrl=0xA2,RCtrl=0xA3,Alt=0xA4,Shift=0xA0,Tab=9,Tick=0xC0;
    readonly Action<SwitcherKey[]> emit;
    readonly HashSet<int> swallowed=new HashSet<int>();
    int controls;
    bool screenshotControlSuppressed;
    HashSet<string> connections;
    public bool Active {get;private set;}
    public int ForwardCount {get;private set;}
    public int ReverseCount {get;private set;}
    public int ScreenshotCount {get;private set;}
    public SwitcherState(Action<SwitcherKey[]> output) {emit=output;}
    public void ObserveConnections(HashSet<string> current) {
        // A failed TCP query leaves the last known connection intact.
        if(current==null)return;
        bool disconnected=connections!=null && connections.Count!=0 && !connections.Overlaps(current);
        connections=current;
        if(disconnected)ResetInput();
    }
    public void ResetInput() {
        controls=0;
        screenshotControlSuppressed=false;
        swallowed.Clear();
        Finish(false);
    }
    public void Finish(bool restoreControl) {
        if(!Active)return;
        var keys=new List<SwitcherKey>{new SwitcherKey(Alt,true)};
        if(restoreControl) {
            if((controls&1)!=0)keys.Add(new SwitcherKey(Ctrl,false));
            if((controls&2)!=0)keys.Add(new SwitcherKey(RCtrl,false));
        }
        Active=false;emit(keys.ToArray());
    }
    public bool Handle(int key,bool up,bool shared,bool shift,bool alt,bool win) {
        if(!shared)return false;
        if(key==Ctrl || key==RCtrl || key==0x11) {
            int bit=key==RCtrl?2:1;
            controls=up?(controls&~bit):(controls|bit);
            if(screenshotControlSuppressed) {
                if(controls==0)screenshotControlSuppressed=false;
                return true;
            }
            if(Active) {if(up && controls==0)Finish(false);return true;}
            return false;
        }
        if(up && swallowed.Remove(key))return true;
        if(up)return false;
        if(screenshotControlSuppressed && key==0x34) {
            swallowed.Add(key);return true; // Ignore repeats/duplicates until the macro releases Cmd.
        }
        if(screenshotControlSuppressed && key!=0x10 && key!=Shift && key!=0xA1 && key!=0x5B && key!=0x5C) {
            var restore=new List<SwitcherKey>();
            if((controls&1)!=0)restore.Add(new SwitcherKey(Ctrl,false));
            if((controls&2)!=0)restore.Add(new SwitcherKey(RCtrl,false));
            screenshotControlSuppressed=false;emit(restore.ToArray());
        }
        if(key==0x34 && controls!=0 && shift && win && !alt && !Active) {
            // The keyboard's Cmd+Ctrl+Shift+4 macro arrives as Ctrl+Win+Shift+4.
            // Keep the existing Win+Shift held, temporarily release Ctrl, and
            // send S so Windows receives its native region-to-clipboard chord.
            // Consume both original 4 events to prevent taskbar/admin shortcuts.
            var keys=new List<SwitcherKey>();
            if((controls&1)!=0)keys.Add(new SwitcherKey(Ctrl,true));
            if((controls&2)!=0)keys.Add(new SwitcherKey(RCtrl,true));
            keys.Add(new SwitcherKey(0x53,false));keys.Add(new SwitcherKey(0x53,true));
            // Do not restore Ctrl while the original 4/Win/Shift are still held:
            // that can reactivate Windows' taskbar "run as administrator" chord.
            screenshotControlSuppressed=true;
            emit(keys.ToArray());swallowed.Add(key);ScreenshotCount++;return true;
        }
        if(key==Tab && controls!=0 && !win && (!alt || Active) && (!shift || Active)) {
            var keys=new List<SwitcherKey>();
            if(!Active) {
                if((controls&1)!=0)keys.Add(new SwitcherKey(Ctrl,true));
                if((controls&2)!=0)keys.Add(new SwitcherKey(RCtrl,true));
                keys.Add(new SwitcherKey(Alt,false));Active=true;
            }
            keys.Add(new SwitcherKey(Tab,false));keys.Add(new SwitcherKey(Tab,true));
            emit(keys.ToArray());swallowed.Add(Tab);ForwardCount++;return true;
        }
        if(key==Tick && Active && controls!=0) {
            var keys=new List<SwitcherKey>();
            if(!shift)keys.Add(new SwitcherKey(Shift,false));
            keys.Add(new SwitcherKey(Tab,false));keys.Add(new SwitcherKey(Tab,true));
            if(!shift)keys.Add(new SwitcherKey(Shift,true));
            emit(keys.ToArray());swallowed.Add(Tick);ReverseCount++;return true;
        }
        if(key==0x1B && Active) {
            // Cancel the Windows switcher before releasing Alt, rather than
            // selecting its highlighted window and sending Escape to that app.
            emit(new SwitcherKey[]{new SwitcherKey(0x1B,false),new SwitcherKey(0x1B,true)});
            Finish(true);swallowed.Add(0x1B);return true;
        }
        // Allow Cmd+C and other chords to resume normally if used mid-switch.
        if(Active && key!=Shift && key!=0xA1 && key!=0x10)Finish(true);
        return false;
    }
}

internal static class DeskflowTcpConnections {
    const uint OwnerPidConnections=4; // TCP_TABLE_OWNER_PID_CONNECTIONS
    const uint InsufficientBuffer=122;
    const int Established=5;

    [DllImport("iphlpapi.dll")]
    static extern uint GetExtendedTcpTable([Out] byte[] table,ref int size,bool sorted,uint family,uint tableClass,uint reserved);

    static bool Read(uint family,HashSet<int> pids,HashSet<string> connections) {
        int size=0;
        if(GetExtendedTcpTable(null,ref size,false,family,OwnerPidConnections,0)!=InsufficientBuffer)return false;
        var table=new byte[size];
        if(GetExtendedTcpTable(table,ref size,false,family,OwnerPidConnections,0)!=0)return false;

        // MIB_TCPROW_OWNER_PID places state first. MIB_TCP6ROW_OWNER_PID
        // puts it after the two address/scope/port tuples. PID is last in both.
        bool ipv4=family==2;
        int rowSize=ipv4?24:56;
        int stateOffset=ipv4?0:48;
        int endpointOffset=ipv4?4:0;
        int endpointSize=ipv4?16:48;
        int count=BitConverter.ToInt32(table,0);
        for(int i=0,row=4;i<count;i++,row+=rowSize) {
            int pid=BitConverter.ToInt32(table,row+rowSize-4);
            if(pids.Contains(pid) && BitConverter.ToInt32(table,row+stateOffset)==Established)
                connections.Add(pid+":"+Convert.ToBase64String(table,row+endpointOffset,endpointSize));
        }
        return true;
    }

    public static HashSet<string> Snapshot(HashSet<int> pids) {
        var connections=new HashSet<string>();
        if(pids.Count==0)return connections;
        return Read(2,pids,connections) && Read(23,pids,connections)?connections:null; // AF_INET, AF_INET6
    }
}

public static class DeskflowSwitcher {
    const uint OwnTag=0x47444B42;
    static readonly string Root=AppDomain.CurrentDomain.BaseDirectory;
    static readonly string StopFile=Path.Combine(Root,"deskflow-switcher.stop");
    static readonly string StateFile=Path.Combine(Root,"deskflow-switcher-state.json");
    static Hook callback;
    static IntPtr hook;
    static SwitcherState state;
    static ClipboardImageRepair clipboard;
    static bool deskflowRunning;
    static string error="";
    [StructLayout(LayoutKind.Sequential)] struct KeyInfo {public uint vk,scan,flags,time;public UIntPtr extra;}
    [StructLayout(LayoutKind.Sequential)] struct Keyboard {public ushort key,scan;public uint flags,time;public UIntPtr extra;}
    [StructLayout(LayoutKind.Sequential)] struct Mouse {public int x,y;public uint data,flags,time;public UIntPtr extra;}
    [StructLayout(LayoutKind.Explicit)] struct InputUnion {[FieldOffset(0)]public Keyboard key;[FieldOffset(0)]public Mouse mouse;}
    [StructLayout(LayoutKind.Sequential)] struct Input {public uint type;public InputUnion data;}
    delegate IntPtr Hook(int code,IntPtr message,IntPtr data);
    [DllImport("user32.dll",SetLastError=true)] static extern IntPtr SetWindowsHookEx(int kind,Hook callback,IntPtr module,uint thread);
    [DllImport("user32.dll")] static extern bool UnhookWindowsHookEx(IntPtr h);
    [DllImport("user32.dll")] static extern IntPtr CallNextHookEx(IntPtr h,int code,IntPtr message,IntPtr data);
    [DllImport("user32.dll")] static extern short GetAsyncKeyState(int key);
    [DllImport("user32.dll",SetLastError=true)] static extern uint SendInput(uint count,Input[] inputs,int size);
    [DllImport("kernel32.dll",CharSet=CharSet.Unicode)] static extern IntPtr GetModuleHandle(string module);
    static bool Down(int key) {return (GetAsyncKeyState(key)&0x8000)!=0;}
    static void Emit(SwitcherKey[] keys) {
        var inputs=new Input[keys.Length];
        for(int i=0;i<keys.Length;i++)inputs[i]=new Input {type=1,data=new InputUnion {key=new Keyboard {
            key=(ushort)keys[i].Key,flags=keys[i].Up?2u:0u,extra=new UIntPtr(OwnTag)}}};
        if(SendInput((uint)inputs.Length,inputs,Marshal.SizeOf(typeof(Input)))!=inputs.Length)
            throw new System.ComponentModel.Win32Exception(Marshal.GetLastWin32Error(),"App-switch key injection failed");
    }
    static IntPtr OnKey(int code,IntPtr message,IntPtr data) {
        if(code>=0) {
            var key=(KeyInfo)Marshal.PtrToStructure(data,typeof(KeyInfo));
            // Deskflow 1.27 injects keyboard events with extraInfo=0. Our own
            // marked output must bypass the remapper to avoid recursion.
            if(key.extra.ToUInt64()!=OwnTag) {
                bool shared=deskflowRunning && (key.flags&0x10)!=0 && key.extra==UIntPtr.Zero;
                int vk=(key.scan&0xff)==0x29?SwitcherState.Tick:(int)key.vk;
                try {
                    if(state.Handle(vk,(key.flags&0x80)!=0,shared,Down(0x10),Down(0x12),Down(0x5B)||Down(0x5C)))return new IntPtr(1);
                } catch(Exception e) {
                    error=e.Message;
                    try {state.Finish(true);}catch {}
                }
            }
        }
        return CallNextHookEx(hook,code,message,data);
    }
    static void Save(bool running) {
        string text=String.Format("{{\"running\":{0},\"pid\":{1},\"deskflow_running\":{2},\"switcher_active\":{3},\"forward\":{4},\"reverse\":{5},\"error\":\"{6}\",\"screenshots\":{7},\"clipboard\":{8}}}",
            running?"true":"false",Process.GetCurrentProcess().Id,deskflowRunning?"true":"false",state.Active?"true":"false",state.ForwardCount,state.ReverseCount,
            error.Replace("\\","\\\\").Replace("\"","\\\"").Replace("\r"," ").Replace("\n"," "),state.ScreenshotCount,
            clipboard==null?"null":clipboard.Status());
        string temp=StateFile+".tmp";File.WriteAllText(temp,text);
        if(File.Exists(StateFile))File.Replace(temp,StateFile,null);else File.Move(temp,StateFile);
    }
    [STAThread] public static int Main(string[] args) {
        if(args.Length==1 && args[0]=="--stop") {File.WriteAllText(StopFile,"stop");return 0;}
        bool created;
        using(var mutex=new Mutex(true,"Local\\GameDeskDeskflowSwitcher",out created)) {
            if(!created)return 0;
            state=new SwitcherState(Emit);
            try {
                if(File.Exists(StopFile))File.Delete(StopFile);
                callback=OnKey;hook=SetWindowsHookEx(13,callback,GetModuleHandle(null),0);
                if(hook==IntPtr.Zero)throw new System.ComponentModel.Win32Exception(Marshal.GetLastWin32Error());
                clipboard=new ClipboardImageRepair();
                int tick=0;
                int sessionId=Process.GetCurrentProcess().SessionId;
                var corePids=new HashSet<int>();
                using(var timer=new System.Windows.Forms.Timer {Interval=250}) {
                    timer.Tick+=(sender,e)=>{
                        if(File.Exists(StopFile)){Application.ExitThread();return;}
                        bool heartbeat=tick++%4==0;
                        if(heartbeat) {
                            corePids.Clear();
                            foreach(var p in Process.GetProcessesByName("deskflow-core"))using(p) {
                                if(p.SessionId==sessionId)corePids.Add(p.Id);
                            }
                            if(deskflowRunning && corePids.Count==0) {
                                try {state.ResetInput();}catch(Exception ex){error=ex.Message;}
                            }
                            deskflowRunning=corePids.Count!=0;
                        }
                        try {state.ObserveConnections(DeskflowTcpConnections.Snapshot(corePids));}
                        catch(Exception ex){error=ex.Message;}
                        if(heartbeat)Save(true);
                    };
                    timer.Start();Save(true);Application.Run();
                }
                return 0;
            } catch(Exception e) {error=e.Message;return 1;}
            finally {
                try {state.Finish(true);}catch {}
                if(hook!=IntPtr.Zero)UnhookWindowsHookEx(hook);
                if(clipboard!=null)clipboard.Dispose();
                Save(false);GC.KeepAlive(callback);mutex.ReleaseMutex();
            }
        }
    }
}
