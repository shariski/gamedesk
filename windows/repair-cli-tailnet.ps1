# Called over SSH by tools/repair-cli-tailnet.py in the current Windows account.
# Variables $Phase, $MacIP, $Port and $OldIP are prepended by the caller.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
trap { [Console]::Error.WriteLine($_.Exception.Message); exit 1 }

$identity = [Security.Principal.WindowsIdentity]::GetCurrent().Name
$directory = Join-Path $env:LOCALAPPDATA 'GameDesk'
$agentConfigPath = Join-Path $directory 'config.json'
$agentPath = Join-Path $directory 'agent.ps1'
$agentLauncher = Join-Path $directory 'start-agent.vbs'
foreach ($path in @($agentConfigPath, $agentPath, $agentLauncher)) {
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { throw "Tidak ditemukan: $path" }
}
$agentConfig = Get-Content -LiteralPath $agentConfigPath -Raw | ConvertFrom-Json
$newServer = 'http://{0}:{1}' -f $MacIP, $Port
$oldNames = @($OldIP, 'falahudins-mac-mini-1.taila3964c.ts.net', 'falahudins-mac-mini-1')
$agentHost = ([uri]$agentConfig.server).Host
if ($agentHost -ne $MacIP -and $agentHost -notin $oldNames) {
    throw "Endpoint agent berbeda dari yang diharapkan: $($agentConfig.server)"
}
$desktopSession = $null
foreach ($explorer in @(Get-CimInstance Win32_Process -Filter "Name='explorer.exe'")) {
    $owner = Invoke-CimMethod -InputObject $explorer -MethodName GetOwner
    if (($owner.Domain + '\' + $owner.User) -ieq $identity) { $desktopSession = $explorer.SessionId; break }
}
if ($null -eq $desktopSession) { throw "Login ke desktop Windows sebagai $identity terlebih dahulu." }

$deskProcesses = @(Get-CimInstance Win32_Process -Filter "Name='deskflow.exe' OR Name='deskflow-core.exe' OR Name='deskflow-client.exe'")
$gui = @($deskProcesses | Where-Object { $_.Name -ieq 'deskflow.exe' -and $_.SessionId -eq $desktopSession }) | Select-Object -First 1
$deskExe = if ($gui -and $gui.ExecutablePath) { $gui.ExecutablePath } else { Join-Path $env:ProgramFiles 'Deskflow\deskflow.exe' }
if (-not (Test-Path -LiteralPath $deskExe -PathType Leaf)) { throw "Deskflow executable tidak ditemukan: $deskExe" }
$deskArguments = if ($gui) { $gui.CommandLine -replace '^\s*(?:"[^"]+"|\S+)\s*', '' } else { '' }
$candidates = @(
    (Join-Path $env:APPDATA 'Deskflow\Deskflow.conf'),
    (Join-Path $env:LOCALAPPDATA 'Deskflow\Deskflow.conf'),
    (Join-Path $env:ProgramData 'Deskflow\Deskflow.conf'),
    (Join-Path (Split-Path -Parent $deskExe) 'settings\Deskflow.conf')
)
foreach ($process in $deskProcesses) {
    if ($process.CommandLine -match '(?:--settings|-s)(?:=|\s+)(?:"([^"]+)"|(\S+))') {
        $candidates += $(if ($Matches[1]) { $Matches[1] } else { $Matches[2] })
    }
}
$files = @($candidates | Select-Object -Unique | Where-Object { Test-Path -LiteralPath $_ -PathType Leaf })
$registry = 'HKCU:\Software\Deskflow\Deskflow\client'
$registryHost = if (Test-Path $registry) { (Get-ItemProperty $registry -ErrorAction Stop).remoteHost } else { $null }
$clientFiles = @($files | Where-Object { (Get-Content -LiteralPath $_ -Raw) -match '(?m)^remoteHost\s*=' })
if (-not $clientFiles.Count -and -not $registryHost) { throw 'Konfigurasi remoteHost Deskflow tidak ditemukan; belum ada perubahan.' }

if ($Phase -eq 'Preflight') {
    $result = @{ computer=$env:COMPUTERNAME; user=$identity; desktopSession=$desktopSession; agentServer=$agentConfig.server; deskflowFiles=$files }
} elseif ($Phase -eq 'Apply') {
    # Schedule this before stopping apps so Task Scheduler permission is checked first.
    $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
    $backup = Join-Path $directory ('tailnet-backup-' + $stamp)
    New-Item -ItemType Directory -Path $backup | Out-Null
    $launchPath = Join-Path $backup 'restart-apps.ps1'
    $quote = { param($value) "'" + $value.Replace("'", "''") + "'" }
    $launchCode = "`$ErrorActionPreference='Stop'`r`n"
    $launchCode += 'Start-Process -FilePath ' + (& $quote $deskExe)
    if ($deskArguments) { $launchCode += ' -ArgumentList ' + (& $quote $deskArguments) }
    $launchCode += "`r`nStart-Process -FilePath " + (& $quote (Join-Path $env:WINDIR 'System32\wscript.exe'))
    $launchCode += ' -ArgumentList ' + (& $quote ('"' + $agentLauncher + '"')) + "`r`n"
    [IO.File]::WriteAllText($launchPath, $launchCode, (New-Object Text.UTF8Encoding($true)))
    $taskName = 'GameDesk-Tailnet-Repair-' + $stamp
    $action = New-ScheduledTaskAction -Execute (Join-Path $env:WINDIR 'System32\WindowsPowerShell\v1.0\powershell.exe') -Argument ('-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "' + $launchPath + '"')
    $principal = New-ScheduledTaskPrincipal -UserId $identity -LogonType Interactive -RunLevel Limited
    Register-ScheduledTask -TaskName $taskName -Action $action -Principal $principal | Out-Null
    try {
        # Stop the GUI before editing its preferences, to prevent a later settings overwrite.
        if ($gui) { Stop-Process -Id $gui.ProcessId -Force -Confirm:$false -ErrorAction Stop }
        Start-Sleep -Milliseconds 700
        $index = 0
        foreach ($file in $files) {
            $text = Get-Content -LiteralPath $file -Raw
            $updated = $text
            foreach ($old in $oldNames) { $updated = $updated.Replace($old, $MacIP) }
            if ($updated -ne $text) {
                Copy-Item -LiteralPath $file -Destination (Join-Path $backup ('Deskflow-' + $index + '.conf'))
                [IO.File]::WriteAllText($file, $updated, (New-Object Text.UTF8Encoding($false)))
                $index++
            }
        }
        if ($registryHost) {
            $updatedHost = [string]$registryHost
            foreach ($old in $oldNames) { $updatedHost = $updatedHost.Replace($old, $MacIP) }
            if ($updatedHost -ne $registryHost) {
                [IO.File]::WriteAllText((Join-Path $backup 'registry-remoteHost.txt'), [string]$registryHost)
                Set-ItemProperty -Path $registry -Name remoteHost -Value $updatedHost
            }
        }
        Copy-Item -LiteralPath $agentConfigPath -Destination (Join-Path $backup 'agent-config.json')
        $agentConfig.server = $newServer
        $agentConfig | ConvertTo-Json -Depth 20 | Set-Content -LiteralPath $agentConfigPath -Encoding UTF8
        # The service may keep a core alive after the GUI exits. Restart only this
        # desktop's core so it reads the updated file, leaving its daemon installed.
        foreach ($process in $deskProcesses) {
            if ($process.Name -ine 'deskflow.exe' -and $process.SessionId -eq $desktopSession -and
                (Get-Process -Id $process.ProcessId -ErrorAction SilentlyContinue)) {
                # Service-launched cores may belong to SYSTEM even in this desktop.
                # Force suppresses Stop-Process's ownership confirmation over SSH.
                Stop-Process -Id $process.ProcessId -Force -Confirm:$false -ErrorAction Stop
            }
        }
        Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" | Where-Object {
            $_.ProcessId -ne $PID -and $_.SessionId -eq $desktopSession -and $_.CommandLine -and
            $_.CommandLine.Contains($agentPath)
        } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -Confirm:$false -ErrorAction Stop }
        Start-Sleep -Seconds 1
    } finally {
        # Also restore the desktop apps if a file write failed partway through.
        Start-ScheduledTask -TaskName $taskName
    }
    Start-Sleep -Seconds 3
    $taskInfo = Get-ScheduledTaskInfo -TaskName $taskName
    $taskState = (Get-ScheduledTask -TaskName $taskName).State
    if ($taskState -ne 'Running' -and $taskInfo.LastTaskResult -ne 0) {
        throw "Restart aplikasi gagal (Task Scheduler $($taskInfo.LastTaskResult)). Cadangan: $backup"
    }
    if ($taskState -ne 'Running') { Unregister-ScheduledTask -TaskName $taskName -Confirm:$false }
    $result = @{ agentServer=$newServer; backup=$backup; desktopSession=$desktopSession; restartTask=$taskName }
} elseif ($Phase -eq 'Verify') {
    $connected = @(Get-NetTCPConnection -RemoteAddress $MacIP -RemotePort 24800 -State Established -ErrorAction SilentlyContinue)
    $agent = @(Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" | Where-Object {
        $_.SessionId -eq $desktopSession -and $_.CommandLine -and $_.CommandLine.Contains($agentPath)
    })
    $result = @{ agentServer=$agentConfig.server; deskflowEstablished=($connected.Count -gt 0); agentDesktopProcess=($agent.Count -gt 0) }
} else { throw "Phase tidak dikenal: $Phase" }
[Console]::WriteLine('GAMEDESK_REPAIR_JSON:' + ($result | ConvertTo-Json -Depth 8 -Compress))
