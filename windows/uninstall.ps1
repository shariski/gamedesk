$ErrorActionPreference = 'Stop'
$SwitcherUninstall = Join-Path $PSScriptRoot 'install-deskflow-switcher.ps1'
if (Test-Path $SwitcherUninstall) { & $SwitcherUninstall -Uninstall }
$Agent = Join-Path $PSScriptRoot 'agent.ps1'
Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" | Where-Object {
    $_.CommandLine -and $_.CommandLine.Contains($Agent) -and $_.ProcessId -ne $PID
} | ForEach-Object { Stop-Process -Id $_.ProcessId -ErrorAction SilentlyContinue }
$Shortcut = Join-Path ([Environment]::GetFolderPath('Startup')) 'GameDesk.lnk'
if (Test-Path $Shortcut) { Remove-Item $Shortcut }
Write-Host 'Agent dihentikan dan startup dihapus. Folder GameDesk dapat dihapus setelah ini.'
