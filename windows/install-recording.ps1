$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$Root = $PSScriptRoot
if (-not (Test-Path (Join-Path $Root 'ffmpeg.exe'))) { throw 'FFmpeg belum dipasang.' }
foreach ($Name in @('record-bridge', 'record-capture', 'match-frames')) {
    foreach ($Process in @(Get-Process -Name $Name -ErrorAction SilentlyContinue)) {
        if ($Process.Path -eq (Join-Path $Root ($Name + '.exe'))) { throw 'Hentikan rekaman sebelum memperbarui capture.' }
    }
}
foreach ($Name in @('record-capture.exe', 'record-bridge.exe', 'match-frames.exe')) {
    Remove-Item -LiteralPath (Join-Path $Root $Name) -Force -ErrorAction SilentlyContinue
}
Add-Type -Path @((Join-Path $Root 'loopback-audio.cs'), (Join-Path $Root 'record-capture.cs')) `
    -ReferencedAssemblies @('System.dll', 'System.Core.dll', 'System.Web.Extensions.dll') `
    -OutputAssembly (Join-Path $Root 'record-capture.exe') -OutputType WindowsApplication
Add-Type -Path (Join-Path $Root 'record-bridge.cs') `
    -OutputAssembly (Join-Path $Root 'record-bridge.exe') -OutputType ConsoleApplication
Add-Type -Path (Join-Path $Root 'match-frames.cs') `
    -ReferencedAssemblies @('System.dll','System.Core.dll','System.Drawing.dll','System.Web.Extensions.dll') `
    -OutputAssembly (Join-Path $Root 'match-frames.exe') -OutputType WindowsApplication
Write-Output 'GameDesk native capture dan SSH bridge siap.'
