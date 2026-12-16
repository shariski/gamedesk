$ErrorActionPreference='Stop'
$ProgressPreference='SilentlyContinue'
$Root=$PSScriptRoot
if(Get-Process -Name match-observer -ErrorAction SilentlyContinue){throw 'Hentikan kalibrasi sebelum memperbarui observer.'}
$References=@('System.dll','System.Core.dll','System.Drawing.dll','System.Web.Extensions.dll',
    (Join-Path $Root 'Microsoft.Diagnostics.Tracing.TraceEvent.dll'),
    (Join-Path $Root 'Microsoft.Diagnostics.FastSerialization.dll'),
    (Join-Path $Root 'System.Runtime.CompilerServices.Unsafe.dll'))
foreach($Name in @('match-observer.exe','match-control.exe')){Remove-Item (Join-Path $Root $Name) -Force -ErrorAction SilentlyContinue}
Add-Type -Path (Join-Path $Root 'match-observer.cs') -ReferencedAssemblies $References `
    -OutputAssembly (Join-Path $Root 'match-observer.exe') -OutputType WindowsApplication
Add-Type -Path (Join-Path $Root 'match-observer.cs') -ReferencedAssemblies $References `
    -OutputAssembly (Join-Path $Root 'match-control.exe') -OutputType ConsoleApplication
'GameDesk match calibration observer siap.'
