param(
    [ValidateSet('Stream', 'Audio', 'Stop', 'Probe')][string]$Action = 'Probe',
    [ValidatePattern('^[a-f0-9]{32}$')][string]$SessionId,
    [switch]$AllowDesktop
)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$Root = $PSScriptRoot
if ($Action -eq 'Probe') {
    $os = Get-CimInstance Win32_OperatingSystem
    $game = @(Get-Process -Name eFootball -ErrorAction SilentlyContinue)
    [pscustomobject]@{
        installed = ((Test-Path (Join-Path $Root 'ffmpeg.exe')) -and
            (Test-Path (Join-Path $Root 'record-capture.exe')) -and
            (Test-Path (Join-Path $Root 'record-bridge.exe')))
        game_running = ($game.Count -gt 0)
        game_pid = $(if ($game.Count) { $game[0].Id } else { $null })
        free_ram_mb = [math]::Round($os.FreePhysicalMemory / 1024)
        lan_ip = (Get-NetIPAddress -AddressFamily IPv4 -InterfaceAlias Ethernet -ErrorAction SilentlyContinue |
            Where-Object { $_.IPAddress -notlike '169.254.*' } | Select-Object -First 1 -ExpandProperty IPAddress)
    } | ConvertTo-Json -Compress
    exit 0
}
if (-not $SessionId) { throw 'SessionId required.' }
$Directory = Join-Path $Root ('sessions\' + $SessionId)
if ($Action -eq 'Audio') {
    $AudioPipe = New-Object IO.Pipes.NamedPipeClientStream('.', ('gamedesk-audio-' + $SessionId),
        [IO.Pipes.PipeDirection]::In, [IO.Pipes.PipeOptions]::Asynchronous)
    try {
        $AudioPipe.Connect(25000)
        $AudioPipe.CopyTo([Console]::OpenStandardOutput(), 65536)
    } finally { $AudioPipe.Dispose() }
    exit 0
}
if ($Action -eq 'Stop') {
    if (Test-Path $Directory) { [IO.File]::WriteAllText((Join-Path $Directory 'stop'), 'stop') }
    exit 0
}
if (-not $AllowDesktop -and -not (Get-Process -Name eFootball -ErrorAction SilentlyContinue)) {
    throw 'Buka eFootball dahulu. Rekaman biasa hanya dimulai saat game berjalan.'
}
$TaskName = 'GameDesk-Record-' + $SessionId
$PipeName = 'gamedesk-video-' + $SessionId
$Pipe = $null
$Registered = $false
try {
    New-Item -ItemType Directory -Path $Directory -ErrorAction Stop | Out-Null
    @{ session_id = $SessionId; allow_desktop = [bool]$AllowDesktop } |
        ConvertTo-Json | Set-Content -Encoding UTF8 (Join-Path $Directory 'session.json')
    # SSH and the interactive desktop use different tokens for the same user.
    # Grant that user's SID explicitly rather than inheriting the SSH token's ACL.
    $Security = New-Object IO.Pipes.PipeSecurity
    $Security.SetAccessRuleProtection($true, $false)
    $Identity = [Security.Principal.WindowsIdentity]::GetCurrent().User
    $Rule = New-Object IO.Pipes.PipeAccessRule($Identity, [IO.Pipes.PipeAccessRights]::FullControl,
        [Security.AccessControl.AccessControlType]::Allow)
    $Security.AddAccessRule($Rule)
    $Pipe = New-Object IO.Pipes.NamedPipeServerStream($PipeName, [IO.Pipes.PipeDirection]::In,
        1, [IO.Pipes.PipeTransmissionMode]::Byte, [IO.Pipes.PipeOptions]::Asynchronous, 1048576, 0, $Security)
    $Worker = Join-Path $Root 'record-capture.exe'
    $TaskAction = New-ScheduledTaskAction -Execute $Worker -Argument $SessionId
    $Principal = New-ScheduledTaskPrincipal -UserId ($env:COMPUTERNAME + '\' + $env:USERNAME) `
        -LogonType Interactive -RunLevel Limited
    $Settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) `
        -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
    Register-ScheduledTask -TaskName $TaskName -Action $TaskAction -Principal $Principal -Settings $Settings | Out-Null
    $Registered = $true
    Start-ScheduledTask -TaskName $TaskName
    $Pending = $Pipe.BeginWaitForConnection($null, $null)
    if (-not $Pending.AsyncWaitHandle.WaitOne(25000)) {
        $ErrorFile = Join-Path $Directory 'error.txt'
        if (Test-Path $ErrorFile) { throw (Get-Content -Raw $ErrorFile) }
        throw 'Capture Windows belum mengirim video setelah 25 detik.'
    }
    $Pipe.EndWaitForConnection($Pending)
    $Pipe.CopyTo([Console]::OpenStandardOutput(), 1048576)
    $ErrorFile = Join-Path $Directory 'error.txt'
    if (Test-Path $ErrorFile) { throw (Get-Content -Raw $ErrorFile) }
} catch {
    [Console]::Error.WriteLine($_.Exception.Message)
    exit 1
} finally {
    if ($Pipe) { $Pipe.Dispose() }
    if (Test-Path $Directory) { [IO.File]::WriteAllText((Join-Path $Directory 'stop'), 'stop') }
    if ($Registered) {
        # Let the interactive worker close FFmpeg before releasing its scheduled task.
        for ($i = 0; $i -lt 40; $i++) {
            if (Test-Path (Join-Path $Directory 'done')) { break }
            Start-Sleep -Milliseconds 100
        }
        Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
    }
}
