$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$directory = Join-Path $env:LOCALAPPDATA 'GameDesk'
$exe = Join-Path $directory 'deskflow-switcher.exe'
$stopFile = Join-Path $directory 'deskflow-switcher.stop'
$stateFile = Join-Path $directory 'deskflow-switcher-state.json'
$taskName = 'GameDesk-Restart-Shortcuts-' + [Guid]::NewGuid().ToString('N')
$registered = $false
$lock = $null
$requestedStop = $false

function Get-Switcher {
    Get-Process -Name 'deskflow-switcher' -ErrorAction SilentlyContinue |
        Where-Object { $_.Path -eq $exe -and $_.SessionId -gt 0 }
}

try {
    if (-not (Test-Path -LiteralPath $exe -PathType Leaf)) {
        throw 'Helper Deskflow belum terpasang di Lenovo.'
    }
    $user = [Security.Principal.WindowsIdentity]::GetCurrent().Name
    if ((Get-CimInstance Win32_ComputerSystem).UserName -ne $user) {
        throw 'Login ke desktop Lenovo dengan akun SSH GameDesk, lalu coba lagi.'
    }
    try {
        $lock = [IO.File]::Open((Join-Path $directory 'deskflow-switcher-restart.lock'),
            'OpenOrCreate', 'ReadWrite', 'None')
    } catch [IO.IOException] {
        throw 'File lock restart shortcut tidak bisa dibuka. Coba lagi sebentar.'
    }

    # SSH runs in session 0. Start the installed helper on the user's desktop.
    $action = New-ScheduledTaskAction -Execute $exe -WorkingDirectory $directory
    $principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
        -ExecutionTimeLimit ([TimeSpan]::Zero)
    Register-ScheduledTask -TaskName $taskName -Action $action -Principal $principal -Settings $settings | Out-Null
    $registered = $true

    $previous = @(Get-Switcher)
    if ($previous.Count) {
        Set-Content -LiteralPath $stopFile -Value 'stop'
        $requestedStop = $true
        foreach ($process in $previous) {
            if (-not $process.WaitForExit(5000)) {
                try { $process.Kill() } catch { if (-not $process.HasExited) { throw } }
                if (-not $process.WaitForExit(3000)) {
                    throw 'Helper Deskflow lama belum berhenti.'
                }
            }
        }
    }
    if (Test-Path -LiteralPath $stopFile) { Remove-Item -LiteralPath $stopFile }
    $requestedStop = $false
    $started = [DateTime]::UtcNow
    Start-ScheduledTask -TaskName $taskName
    $deadline = $started.AddSeconds(12)
    do {
        $status = Get-Item -LiteralPath $stateFile -ErrorAction SilentlyContinue
        if ($status -and $status.LastWriteTimeUtc -ge $started) {
            $state = Get-Content -LiteralPath $stateFile -Raw -ErrorAction SilentlyContinue |
                ConvertFrom-Json -ErrorAction SilentlyContinue
            $process = Get-Switcher | Where-Object { $_.Id -eq $state.pid }
            if ($state.running -and $process) {
                Write-Output ('Shortcut Deskflow di Lenovo aktif (PID {0}).' -f $state.pid)
                exit 0
            }
            if ($state.error) { throw ('Helper Deskflow gagal mulai. ' + $state.error) }
        }
        Start-Sleep -Milliseconds 250
    } while ([DateTime]::UtcNow -lt $deadline)
    $result = (Get-ScheduledTaskInfo -TaskName $taskName).LastTaskResult
    throw "Helper Deskflow belum aktif di desktop Lenovo (Task Scheduler $result)."
} catch {
    [Console]::Error.WriteLine($_.Exception.Message)
    exit 1
} finally {
    if ($requestedStop) { Remove-Item -LiteralPath $stopFile -ErrorAction SilentlyContinue }
    if ($registered) { Unregister-ScheduledTask -TaskName $taskName -Confirm:$false -ErrorAction SilentlyContinue }
    if ($lock) { $lock.Dispose() }
}
