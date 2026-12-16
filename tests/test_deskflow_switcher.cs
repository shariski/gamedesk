using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Net;
using System.Net.Sockets;
public static class SwitcherTests {
    static void Check(bool condition,string message){if(!condition)throw new Exception(message);}
    static bool Key(SwitcherState state,int key,bool up=false,bool shared=true){return state.Handle(key,up,shared,false,state.Active,false);}
    static HashSet<string> Connection(string id) {return new HashSet<string>{id};}

    static void TestReconnect() {
        var sent=new List<SwitcherKey>();
        var state=new SwitcherState(keys=>sent.AddRange(keys));
        state.ObserveConnections(Connection("before"));
        Key(state,SwitcherState.Ctrl);
        Key(state,SwitcherState.Tab);
        int count=sent.Count;
        state.ObserveConnections(Connection("before"));
        state.ObserveConnections(null);
        Check(state.Active && sent.Count==count,"Holding Cmd must survive the same connection and a failed TCP probe");
        state.ObserveConnections(new HashSet<string>());
        Check(!state.Active && sent.Count==count+1 && sent[count].Key==SwitcherState.Alt && sent[count].Up,
            "Disconnect without Cmd-up must release only the synthetic Alt");
        Check(!Key(state,SwitcherState.Tab,true),"A disconnected session's swallowed releases must be forgotten");

        state.ObserveConnections(Connection("after"));
        Check(!Key(state,SwitcherState.Tab),"A disconnected session's held Cmd must be forgotten");
        Check(!Key(state,SwitcherState.Ctrl) && Key(state,SwitcherState.Tab),"A new Cmd+Tab must work after reconnect");
        state.ObserveConnections(Connection("quick reconnect"));
        Check(!state.Active && sent[sent.Count-1].Key==SwitcherState.Alt && sent[sent.Count-1].Up,
            "Replacing the TCP connection between polls must also release Alt");

        Key(state,SwitcherState.Ctrl);
        Check(state.Handle(0x34,false,true,true,false,true),"Screenshot must start before the drop");
        count=sent.Count;
        state.ObserveConnections(Connection("after screenshot"));
        Check(sent.Count==count && !Key(state,SwitcherState.Ctrl),"Disconnect must clear screenshot suppression without putting Ctrl back down");
        Check(state.Handle(0x34,false,true,true,false,true) && state.ScreenshotCount==2,
            "The screenshot shortcut must work again on the next connection");
    }

    static void TestTcpSnapshot(IPAddress loopback) {
        var listener=new TcpListener(loopback,0);
        var pids=new HashSet<int>{Process.GetCurrentProcess().Id};
        listener.Start();
        try {
            var before=DeskflowTcpConnections.Snapshot(pids);
            Check(before!=null,"IP Helper must read TCP tables");
            using(var client=new TcpClient(loopback.AddressFamily)) {
                client.Connect((IPEndPoint)listener.LocalEndpoint);
                using(var peer=listener.AcceptTcpClient()) {
                    var connected=DeskflowTcpConnections.Snapshot(pids);
                    Check(connected.IsSupersetOf(before) && connected.Count==before.Count+2,
                        "The snapshot must identify both established endpoints for "+loopback.AddressFamily);
                }
            }
            Check(DeskflowTcpConnections.Snapshot(pids).SetEquals(before),"Closed TCP endpoints must disappear from the snapshot");
        } finally {listener.Stop();}
    }

    public static int Main(){
        var sent=new List<SwitcherKey>();
        var state=new SwitcherState(keys=>sent.AddRange(keys));
        Check(!Key(state,SwitcherState.Ctrl),"Cmd must start as ordinary Ctrl for copy/paste");
        Check(!Key(state,SwitcherState.Tick),"Backtick before Tab must pass through");
        Check(!Key(state,SwitcherState.Tick,true),"Backtick release before Tab must pass through");
        Check(Key(state,SwitcherState.Tab),"Cmd+Tab must be consumed");
        Check(state.Active && sent[0].Key==SwitcherState.Ctrl && sent[0].Up,"Ctrl must be released before Alt+Tab");
        Check(sent[1].Key==SwitcherState.Alt && !sent[1].Up,"Alt must be held");
        Check(Key(state,SwitcherState.Tab,true) && state.Active,"Tab release must keep switcher open");
        Check(Key(state,SwitcherState.Ctrl) && state.Active,"Repeated shared modifier down must not reintroduce Ctrl while Alt is held");
        Check(Key(state,SwitcherState.Tick),"Backtick must reverse only after Tab");
        Check(sent[sent.Count-4].Key==SwitcherState.Shift && !sent[sent.Count-4].Up,"Reverse requires Shift down");
        Check(sent[sent.Count-1].Key==SwitcherState.Shift && sent[sent.Count-1].Up,"Synthetic Shift must be released");
        Check(Key(state,SwitcherState.Tick,true),"Backtick release must not reach the app");
        Check(Key(state,SwitcherState.Tab) && state.ForwardCount==2 && state.ReverseCount==1,"Repeated Tab must stay in one switcher session");
        Check(Key(state,SwitcherState.Ctrl,true),"Cmd release must end Alt+Tab");
        Check(!state.Active && sent[sent.Count-1].Key==SwitcherState.Alt && sent[sent.Count-1].Up,"Alt must be released with Cmd");
        Check(Key(state,SwitcherState.Tab,true),"Late Tab release must still be consumed");

        sent.Clear();state=new SwitcherState(keys=>sent.AddRange(keys));
        Check(!Key(state,SwitcherState.Ctrl,false,false),"Physical Ctrl must pass through");
        Check(!Key(state,SwitcherState.Tab,false,false) && !state.Active && sent.Count==0,"Physical Ctrl+Tab must keep native Windows behavior");
        Key(state,SwitcherState.Ctrl);
        Check(!Key(state,0x43) && sent.Count==0,"Cmd+C must pass through unchanged");
        Key(state,SwitcherState.Tab);Key(state,SwitcherState.Tab,true);
        Check(!Key(state,0x43) && !state.Active,"Other Cmd chords must close switcher and pass through");
        Check(sent[sent.Count-1].Key==SwitcherState.Ctrl && !sent[sent.Count-1].Up,"Original Ctrl state must be restored");
        Key(state,SwitcherState.Ctrl,true);
        Key(state,SwitcherState.RCtrl);Key(state,SwitcherState.Tab);
        Check(state.Active,"Right Cmd must be supported");state.Finish(true);
        Check(!state.Active && sent[sent.Count-1].Key==SwitcherState.RCtrl,"Stopping must release Alt and restore held right Ctrl");
        Key(state,SwitcherState.Tab);Key(state,SwitcherState.Tab,true);
        Check(Key(state,0x1B) && !state.Active,"Escape must cancel the switcher");
        Check(sent[sent.Count-4].Key==0x1B && sent[sent.Count-2].Key==SwitcherState.Alt,"Escape must be emitted before Alt release");
        Check(Key(state,0x1B,true),"Cancel key release must be consumed");
        sent.Clear();state=new SwitcherState(keys=>sent.AddRange(keys));
        Key(state,SwitcherState.Ctrl);
        Check(state.Handle(0x34,false,true,true,false,true),"Mapped screenshot macro must be consumed before Windows taskbar hotkeys");
        Check(state.ScreenshotCount==1 && !state.Active,"Screenshot must not enter the app switcher");
        Check(sent.Count==3 && sent[0].Key==SwitcherState.Ctrl && sent[0].Up,"Ctrl must be released before Win+Shift+S");
        Check(sent[1].Key==0x53 && !sent[1].Up && sent[2].Key==0x53 && sent[2].Up,"Screenshot must send S, never the taskbar number");
        Check(!sent.Exists(k=>k.Key==SwitcherState.Ctrl && !k.Up),"Ctrl must not be restored while screenshot macro modifiers are held");
        Check(state.Handle(0x34,true,true,true,false,true),"Original digit release must be consumed");
        Check(state.Handle(0x34,false,true,true,false,true) && state.ScreenshotCount==1,"Duplicate digit down must not reopen screenshot or reach the taskbar");
        Check(state.Handle(0x34,true,true,true,false,true),"Duplicate digit up must be consumed");
        Check(Key(state,SwitcherState.Ctrl,true),"Original Cmd release must finish suppressed Ctrl without reinjection");
        Check(sent.Count==3,"The entire macro must emit only Ctrl-up and the screenshot S tap");

        sent.Clear();state=new SwitcherState(keys=>sent.AddRange(keys));Key(state,SwitcherState.Ctrl);
        Check(!state.Handle(0x34,false,true,true,false,false),"Ordinary Ctrl+Shift+4 must pass through");
        Check(!state.Handle(0x34,false,true,false,false,true),"Ordinary Ctrl+Win+4 must pass through");
        Check(!state.Handle(0x34,false,false,true,false,true),"Physical Windows shortcut must not be remapped");
        Key(state,SwitcherState.Ctrl,true);
        Check(!state.Handle(0x34,false,true,true,false,true),"Win+Shift+4 without mapped Cmd must pass through");
        TestReconnect();
        TestTcpSnapshot(IPAddress.Loopback);
        if(Socket.OSSupportsIPv6)TestTcpSnapshot(IPAddress.IPv6Loopback);
        Console.WriteLine("PASS: app switching, screenshot macro, lost Cmd release, reconnect, and Windows TCP snapshots.");
        return 0;
    }
}
