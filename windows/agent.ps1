# Runs in the logged-in Windows user's session so ControlMyMonitor can access displays.
$ErrorActionPreference = 'Stop'
$Config = Get-Content -Raw (Join-Path $PSScriptRoot 'config.json') | ConvertFrom-Json
if (-not (Test-Path -LiteralPath $Config.exe -PathType Leaf)) {
    throw "ControlMyMonitor tidak ditemukan: $($Config.exe)"
}
if ([string]::IsNullOrWhiteSpace($Config.monitor) -or $Config.monitor.Contains('"')) {
    throw 'Monitor identifier tidak valid.'
}
if ([int]$Config.mac_input -lt 1 -or [int]$Config.mac_input -gt 255) {
    throw 'Nilai input Mac tidak valid.'
}
# Prevent duplicates when startup or installer launches the agent again.
$Created = $false
$Mutex = New-Object System.Threading.Mutex($true, 'Local\GameDeskAgent', [ref]$Created)
if (-not $Created) { $Mutex.Dispose(); exit 0 }
$Headers = @{ Authorization = "Bearer $($Config.token)" }
$LastJob = ''
$Log = Join-Path $PSScriptRoot 'agent.log'
Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class GameDeskForeground {
    [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr window, out uint pid);
    public static int ProcessId() { uint pid; GetWindowThreadProcessId(GetForegroundWindow(), out pid); return (int)pid; }
    [StructLayout(LayoutKind.Sequential, CharSet=CharSet.Unicode)] struct DisplayDevice {
        public int cb;
        [MarshalAs(UnmanagedType.ByValTStr,SizeConst=32)] public string name;
        [MarshalAs(UnmanagedType.ByValTStr,SizeConst=128)] public string description;
        public uint flags;
        [MarshalAs(UnmanagedType.ByValTStr,SizeConst=128)] public string id;
        [MarshalAs(UnmanagedType.ByValTStr,SizeConst=128)] public string key;
    }
    [DllImport("user32.dll",CharSet=CharSet.Unicode)] static extern bool EnumDisplayDevices(string name,uint index,ref DisplayDevice device,uint flags);
    [DllImport("user32.dll",SetLastError=true)] static extern IntPtr SendMessageTimeout(IntPtr window,uint message,UIntPtr wp,IntPtr lp,uint flags,uint timeout,out UIntPtr result);
    [DllImport("kernel32.dll",SetLastError=true)] static extern uint SetThreadExecutionState(uint state);
    [UnmanagedFunctionPointer(CallingConvention.Winapi)] delegate uint PowerCallback(IntPtr context,uint type,IntPtr setting);
    [StructLayout(LayoutKind.Sequential)] struct Subscription {public PowerCallback callback;public IntPtr context;}
    [DllImport("powrprof.dll")] static extern uint PowerSettingRegisterNotification(ref Guid setting,uint flags,ref Subscription subscription,out IntPtr handle);
    [DllImport("powrprof.dll")] static extern uint PowerSettingUnregisterNotification(IntPtr handle);
    [StructLayout(LayoutKind.Sequential)] struct MouseInput {public int dx,dy;public uint data,flags,time;public UIntPtr extra;}
    [StructLayout(LayoutKind.Sequential)] struct Input {public uint type;public MouseInput mouse;}
    [DllImport("user32.dll",SetLastError=true)] static extern uint SendInput(uint count,Input[] inputs,int size);
    static readonly Guid DisplayGuid=new Guid("2B84C20E-AD23-4DDF-93DB-05FFBD7EFCA5");
    static PowerCallback powerCallback;
    static IntPtr powerRegistration;
    static volatile int displayState=-1;
    public static int DisplayState {get{return displayState;}}
    public static bool PowerFeedback {get{return powerRegistration!=IntPtr.Zero;}}
    public static void InitializeDisplayState() {
        if(PowerFeedback)return;
        powerCallback=(context,type,setting)=>{
            if(type==0x8013 && setting!=IntPtr.Zero && (Guid)Marshal.PtrToStructure(setting,typeof(Guid))==DisplayGuid && Marshal.ReadInt32(setting,16)>=4)
                displayState=Marshal.ReadInt32(setting,20);
            return 0;
        };
        var subscription=new Subscription {callback=powerCallback,context=IntPtr.Zero};
        var guid=DisplayGuid;
        uint error=PowerSettingRegisterNotification(ref guid,2,ref subscription,out powerRegistration);
        if(error!=0)throw new System.ComponentModel.Win32Exception((int)error,"Status daya display Windows tidak tersedia");
    }
    public static void CloseDisplayState() {
        if(PowerFeedback){PowerSettingUnregisterNotification(powerRegistration);powerRegistration=IntPtr.Zero;}
        GC.KeepAlive(powerCallback);
    }
    public static void RefreshDisplayState() {
        // Re-register after long uptime or a desktop/sleep transition. A retained
        // callback handle is not proof that its cached value is still current.
        CloseDisplayState();
        displayState=-1;
        InitializeDisplayState();
        var timer=System.Diagnostics.Stopwatch.StartNew();
        while(displayState<0 && timer.ElapsedMilliseconds<1000)System.Threading.Thread.Sleep(25);
        if(displayState<0)throw new Exception("Status awal display Windows belum diterima; sinyal Mac dipertahankan.");
    }
    static bool WaitDisplay(bool on,int milliseconds) {
        var timer=System.Diagnostics.Stopwatch.StartNew();
        do {
            if(on?(displayState==1 || displayState==2):displayState==0)return true;
            System.Threading.Thread.Sleep(50);
        }while(timer.ElapsedMilliseconds<milliseconds);
        return false;
    }
    public static bool MonitorPresent(string identifier) {
        for(uint i=0;;i++) {
            var adapter=new DisplayDevice(); adapter.cb=Marshal.SizeOf(adapter);
            if(!EnumDisplayDevices(null,i,ref adapter,0)) break;
            for(uint j=0;;j++) {
                var monitor=new DisplayDevice(); monitor.cb=Marshal.SizeOf(monitor);
                if(!EnumDisplayDevices(adapter.name,j,ref monitor,0)) break;
                if(monitor.id!=null && monitor.id.IndexOf(identifier,StringComparison.OrdinalIgnoreCase)>=0) return true;
            }
        }
        return false;
    }
    public static void ScreenPower(bool on) {
        RefreshDisplayState();
        UIntPtr result;
        if(SendMessageTimeout(new IntPtr(0xffff),0x112,new UIntPtr(0xF170),new IntPtr(on?-1:2),2,2000,out result)==IntPtr.Zero)
            throw new System.ComponentModel.Win32Exception(Marshal.GetLastWin32Error(),"Windows tidak menerima perintah sinyal display");
        if(on) {
            if(SetThreadExecutionState(2)==0)throw new System.ComponentModel.Win32Exception(Marshal.GetLastWin32Error(),"Wake display Windows gagal");
            if(!WaitDisplay(true,1500)) {
                // Wake the interactive desktop without a click or keystroke.
                // Opposite relative moves leave the pointer at its original position.
                var inputs=new Input[]{new Input {mouse=new MouseInput {dx=1,flags=1}},new Input {mouse=new MouseInput {dx=-1,flags=1}}};
                if(SendInput(2,inputs,Marshal.SizeOf(typeof(Input)))!=2)
                    throw new System.ComponentModel.Win32Exception(Marshal.GetLastWin32Error(),"Windows tidak dapat dibangunkan pada sesi ini");
            }
        }
        if(!WaitDisplay(on,3000))throw new Exception("Status display Windows belum "+(on?"ON":"OFF")+" (state="+displayState+"). Sinyal Mac dipertahankan.");
        if(on)System.Threading.Thread.Sleep(750); // Let DP video resume before Mac is released.
    }
}
'@
function Send-Json($Route, $Body) {
    Invoke-RestMethod -Uri ($Config.server + $Route) -Method Post -Headers $Headers `
        -ContentType 'application/json' -Body ($Body | ConvertTo-Json -Compress) -TimeoutSec 5
}
function Test-ControlMyMonitorRunning {
    $ExpectedPath = [IO.Path]::GetFullPath($Config.exe)
    $SessionId = [Diagnostics.Process]::GetCurrentProcess().SessionId
    $Name = [IO.Path]::GetFileNameWithoutExtension($ExpectedPath)
    foreach ($Candidate in @(Get-Process -Name $Name -ErrorAction SilentlyContinue)) {
        try {
            if ($Candidate.SessionId -eq $SessionId -and -not $Candidate.HasExited -and
                [string]::Equals($Candidate.Path, $ExpectedPath, [StringComparison]::OrdinalIgnoreCase)) {
                return $true
            }
        } catch {
            # A process from another account or session might not expose its executable path.
        } finally {
            $Candidate.Dispose()
        }
    }
    return $false
}
function Start-ControlMyMonitorWindow {
    # Keep a normal GUI instance initialized, matching the user's working setup.
    $StartInfo = New-Object System.Diagnostics.ProcessStartInfo
    $StartInfo.FileName = $Config.exe
    $StartInfo.WorkingDirectory = Split-Path -Parent $Config.exe
    $StartInfo.UseShellExecute = $true
    $StartInfo.WindowStyle = [Diagnostics.ProcessWindowStyle]::Minimized
    $Process = [Diagnostics.Process]::Start($StartInfo)
    try {
        if (-not $Process.WaitForInputIdle(5000)) {
            throw 'ControlMyMonitor belum siap setelah 5 detik.'
        }
    } finally {
        $Process.Dispose() # Releases this handle; leaves the GUI process running.
    }
}
function Ensure-ControlMyMonitorRunning {
    if (Test-ControlMyMonitorRunning) { return $false }
    Start-ControlMyMonitorWindow
    if (-not (Test-ControlMyMonitorRunning)) {
        throw 'ControlMyMonitor tidak bertahan setelah dibuka otomatis.'
    }
    return $true
}
function Invoke-ControlMyMonitor($Arguments) {
    $StartInfo = New-Object System.Diagnostics.ProcessStartInfo
    $StartInfo.FileName = $Config.exe
    $StartInfo.Arguments = $Arguments
    $StartInfo.WorkingDirectory = Split-Path -Parent $Config.exe
    $StartInfo.UseShellExecute = $false
    $StartInfo.CreateNoWindow = $true
    $Process = [System.Diagnostics.Process]::Start($StartInfo)
    try {
        if (-not $Process.WaitForExit(5000)) {
            $Process.Kill()
            throw 'ControlMyMonitor timeout.'
        }
        return $Process.ExitCode
    } finally {
        $Process.Dispose()
    }
}
try {
    try {
        if ($Config.signal_control) { [GameDeskForeground]::InitializeDisplayState() }
        if (Ensure-ControlMyMonitorRunning) {
            Add-Content -Path $Log -Value ("{0} ControlMyMonitor dibuka otomatis (minimized)." -f (Get-Date -Format s))
        }
    } catch {
        # Stay online so the next request can retry opening the application and report its error.
        Add-Content -Path $Log -Value ("{0} Startup ControlMyMonitor: {1}" -f (Get-Date -Format s), $_.Exception.Message)
    }
    while ($true) {
        try {
            $PollTimer = [Diagnostics.Stopwatch]::StartNew()
            $Game = Get-Process -Name eFootball -ErrorAction SilentlyContinue |
                Where-Object { $_.SessionId -eq [Diagnostics.Process]::GetCurrentProcess().SessionId } |
                Select-Object -First 1
            $GameId = $null
            $GameReady = $false
            $GameForeground = $false
            if ($Game) {
                $GameId = $Game.Id
                $GameReady = ($Game.MainWindowHandle -ne 0)
                $GameForeground = ([GameDeskForeground]::ProcessId() -eq $GameId)
                $Game.Dispose()
            }
            $Response = Send-Json '/agent/poll' @{
                computer = $env:COMPUTERNAME; monitor = $Config.monitor; mac_input = $Config.mac_input
                server = $Config.server
                agent_version = '10'
                signal_control = ($Config.signal_control -eq $true)
                signal_state_feedback = [GameDeskForeground]::PowerFeedback
                display_power_state = [GameDeskForeground]::DisplayState
                ddc_monitor_present = [GameDeskForeground]::MonitorPresent($Config.monitor)
                game_pid = $GameId; game_ready = $GameReady; game_foreground = $GameForeground
            }
            if ($null -ne $Response.job -and $Response.job.id -ne $LastJob) {
                $Job = $Response.job
                $LastJob = $Job.id # Do not replay a command if acknowledgement fails.
                $Ok = $false
                $Detail = ''
                try {
                    if ($Job.action -notin @('mac','lenovo') -or
                        ($Job.action -eq 'lenovo' -and -not $Config.signal_control)) { throw 'Perintah tidak dikenal.' }
                    if ([int]$Job.remaining_ms -le $PollTimer.ElapsedMilliseconds) {
                        throw 'Permintaan kedaluwarsa sebelum dijalankan.'
                    }
                    if ($Job.action -eq 'lenovo') {
                        [GameDeskForeground]::ScreenPower($true)
                        $Ok = $true
                        $Detail = "Display Windows terkonfirmasi ON (state=$([GameDeskForeground]::DisplayState))."
                    } else {
                        # A missing optional Xiaomi must not block switching the Arzopa.
                        $UseDDC = (-not $Config.signal_control) -or [GameDeskForeground]::MonitorPresent($Config.monitor)
                        if ($UseDDC) {
                            if (Ensure-ControlMyMonitorRunning) {
                                Add-Content -Path $Log -Value ("{0} ControlMyMonitor dibuka ulang sebelum perintah." -f (Get-Date -Format s))
                            }
                            if ([int]$Job.remaining_ms -le $PollTimer.ElapsedMilliseconds) {
                                throw 'Permintaan kedaluwarsa saat menyiapkan ControlMyMonitor.'
                            }
                            # No commands or executable paths are accepted from the network.
                            # /GetValue returns the VCP value as the process exit code.
                            # A successful /SetValue exit alone does not prove this ID matched a display.
                            $CurrentInput = Invoke-ControlMyMonitor ('/GetValue "{0}" 60' -f $Config.monitor)
                            # Display topology and DDC can take a moment to settle after switching input.
                            for ($Retry = 0; $CurrentInput -eq 0 -and $Retry -lt 2; $Retry++) {
                                if ([int]$Job.remaining_ms -le ($PollTimer.ElapsedMilliseconds + 5500)) { break }
                                Start-Sleep -Milliseconds 500
                                $CurrentInput = Invoke-ControlMyMonitor ('/GetValue "{0}" 60' -f $Config.monitor)
                            }
                            if ($CurrentInput -notin @(16, 18, 27)) {
                                throw "Input tidak terbaca untuk monitor '$($Config.monitor)' (hasil $CurrentInput). Cocokkan identifier lewat Ctrl+M pada Xiaomi di ControlMyMonitor."
                            }
                            $Arguments = '/SetValue "{0}" 60 {1}' -f $Config.monitor, [int]$Config.mac_input
                            if ([int]$Job.remaining_ms -le $PollTimer.ElapsedMilliseconds) {
                                throw 'Permintaan kedaluwarsa setelah pemeriksaan monitor.'
                            }
                            $ExitCode = Invoke-ControlMyMonitor $Arguments
                            if ($ExitCode -ne 0) { throw "ControlMyMonitor exit code $ExitCode." }
                            $Ok = $true
                            $Detail = "Perintah input Mac ($($Config.mac_input)) dikirim ke '$($Config.monitor)' lewat ControlMyMonitor; input sebelum perintah $CurrentInput."
                        } else {
                            $Ok = $true
                            $Detail = 'Xiaomi tidak terdeteksi pada Lenovo; kontrol DDC dilewati.'
                        }
                        if ($Config.signal_control) {
                            if ([int]$Job.remaining_ms -le ($PollTimer.ElapsedMilliseconds + 2000)) {
                                throw 'Permintaan kedaluwarsa sebelum perubahan sinyal Windows.'
                            }
                            [GameDeskForeground]::ScreenPower($false)
                            $Detail += ' Display Windows masuk standby agar Arzopa mencari sinyal Mac.'
                        }
                    }
                } catch {
                    $Ok = $false
                    $Detail = $_.Exception.Message
                }
                Add-Content -Path $Log -Value ("{0} {1}" -f (Get-Date -Format s), $Detail)
                $null = Send-Json '/agent/ack' @{ id = $Job.id; ok = $Ok; detail = $Detail }
            }
        } catch {
            # Reconnect after network interruption. No offline command queue is kept here.
            # Keep a bounded log instead of writing a connection failure every second.
            if (-not $LastConnectionError -or ((Get-Date) - $LastConnectionError).TotalSeconds -ge 60) {
                if ((Test-Path $Log) -and (Get-Item $Log).Length -gt 1MB) { Clear-Content $Log }
                Add-Content -Path $Log -Value ("{0} {1}" -f (Get-Date -Format s), $_.Exception.Message)
                $LastConnectionError = Get-Date
            }
            Start-Sleep -Seconds 3
        }
        Start-Sleep -Seconds 1
    }
} finally {
    [GameDeskForeground]::CloseDisplayState()
    $Mutex.ReleaseMutex()
    $Mutex.Dispose()
}
