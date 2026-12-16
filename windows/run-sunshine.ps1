# On-demand host; no login trigger, driver installation, or recording on Windows.
$ErrorActionPreference = 'Stop'
$Root = $PSScriptRoot
$Rule = 'GameDesk-Sunshine-MacOnly'
$Settings = Get-Content (Join-Path $Root 'gamedesk-host.json') -Raw | ConvertFrom-Json
try {
    Get-NetFirewallRule -Name $Rule -ErrorAction SilentlyContinue | Remove-NetFirewallRule
    New-NetFirewallRule -Name $Rule -DisplayName 'GameDesk Sunshine (Mac only)' -Direction Inbound -Action Allow `
        -Program (Join-Path $Root 'sunshine.exe') -RemoteAddress $Settings.mac_addresses -Profile Any | Out-Null
    $HostProcess = Start-Process -FilePath (Join-Path $Root 'sunshine-host.exe') -ArgumentList 'serve' -PassThru
    $HostProcess.WaitForExit()
} catch {
    [IO.File]::WriteAllText((Join-Path $Root 'host-wrapper-error.txt'), $_.ToString())
} finally {
    Get-NetFirewallRule -Name $Rule -ErrorAction SilentlyContinue | Remove-NetFirewallRule
}
