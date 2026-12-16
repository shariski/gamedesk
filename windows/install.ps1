# Install for the current user; no Administrator privileges or inbound Windows port required.
$ErrorActionPreference = 'Stop'
$Directory = $PSScriptRoot
$Config = Get-Content -Raw (Join-Path $Directory 'config.json') | ConvertFrom-Json
if ([string]::IsNullOrWhiteSpace($Config.exe)) {
    Add-Type -AssemblyName System.Windows.Forms
    $Picker = New-Object System.Windows.Forms.OpenFileDialog
    $Picker.Title = 'Pilih ControlMyMonitor.exe yang sudah terpasang'
    $Picker.Filter = 'ControlMyMonitor.exe|ControlMyMonitor.exe'
    if ($Picker.ShowDialog() -ne [System.Windows.Forms.DialogResult]::OK) {
        throw 'Setup dibatalkan: ControlMyMonitor.exe belum dipilih.'
    }
    $Config.exe = $Picker.FileName
    $Picker.Dispose()
}
if (-not (Test-Path -LiteralPath $Config.exe -PathType Leaf)) {
    throw "ControlMyMonitor tidak ditemukan: $($Config.exe). Perbaiki konfigurasi di Mac lalu ulangi setup."
}
$InputValue = Read-Host "Angka input untuk Mac yang berhasil di ControlMyMonitor [$($Config.mac_input)]"
if (-not [string]::IsNullOrWhiteSpace($InputValue)) { $Config.mac_input = [int]$InputValue }
if ([int]$Config.mac_input -lt 1 -or [int]$Config.mac_input -gt 255) { throw 'Input harus 1-255.' }
$MonitorValue = Read-Host "Monitor identifier dari Ctrl+M di ControlMyMonitor [$($Config.monitor)]"
if (-not [string]::IsNullOrWhiteSpace($MonitorValue)) { $Config.monitor = $MonitorValue }
if ([string]::IsNullOrWhiteSpace($Config.monitor) -or $Config.monitor.Contains('"')) {
    throw 'Monitor identifier tidak valid.'
}
$Config | ConvertTo-Json | Set-Content -Encoding UTF8 (Join-Path $Directory 'config.json')
$Agent = Join-Path $Directory 'agent.ps1'
$Launcher = Join-Path $Directory 'start-agent.vbs'
$PowerShell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
$Command = '"{0}" -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "{1}"' -f $PowerShell, $Agent
$VbsCommand = $Command.Replace('"', '""')
$Vbs = 'CreateObject("WScript.Shell").Run "{0}", 0, False' -f $VbsCommand
Set-Content -Path $Launcher -Value $Vbs -Encoding Unicode
$Startup = [Environment]::GetFolderPath('Startup')
$Shell = New-Object -ComObject WScript.Shell
$Shortcut = $Shell.CreateShortcut((Join-Path $Startup 'GameDesk.lnk'))
$Shortcut.TargetPath = Join-Path $env:SystemRoot 'System32\wscript.exe'
$Shortcut.Arguments = '"{0}"' -f $Launcher
$Shortcut.WorkingDirectory = $Directory
$Shortcut.Save()
# Replace an older instance owned by this account, then launch the updated config.
Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" | Where-Object {
    $_.CommandLine -and $_.CommandLine.Contains($Agent) -and $_.ProcessId -ne $PID
} | ForEach-Object { Stop-Process -Id $_.ProcessId -ErrorAction SilentlyContinue }
# Allow the previous instance to release its mutex before starting the replacement.
Start-Sleep -Seconds 1
Start-Process -FilePath $Shortcut.TargetPath -ArgumentList $Shortcut.Arguments
Write-Host 'Agent GameDesk aktif dan akan otomatis berjalan saat login Windows.'
Write-Host 'Agent membuka ControlMyMonitor otomatis dalam keadaan minimized, dan membuka ulang jika ditutup.'
Write-Host 'Di Mac: gamedesk status, lalu gamedesk mac / gamedesk lenovo.'
