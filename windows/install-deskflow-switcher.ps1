param([switch]$Uninstall)
$ErrorActionPreference='Stop'
$exe=Join-Path $PSScriptRoot 'deskflow-switcher.exe'
$stop=Join-Path $PSScriptRoot 'deskflow-switcher.stop'
$shortcutPath=Join-Path ([Environment]::GetFolderPath('Startup')) 'GameDesk Deskflow Switcher.lnk'
if(Test-Path $exe) {
    Set-Content $stop 'stop'
    $deadline=(Get-Date).AddSeconds(6)
    do {
        $running=@(Get-Process -Name 'deskflow-switcher' -ErrorAction SilentlyContinue | Where-Object {$_.Path -eq $exe})
        if(-not $running.Count){break}
        if((Get-Date) -ge $deadline){throw 'Switcher lama belum berhenti; instalasi dibatalkan.'}
        Start-Sleep -Milliseconds 100
    } while($true)
}
if($Uninstall) {
    Remove-Item $shortcutPath -ErrorAction SilentlyContinue
    Unregister-ScheduledTask -TaskName 'GameDesk-Deskflow-Switcher-Start' -Confirm:$false -ErrorAction SilentlyContinue
    Write-Output 'Deskflow app-switch mapping stopped and removed from Startup.'
    exit 0
}
$compiler=Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
$temporary=Join-Path $PSScriptRoot 'deskflow-switcher.new.exe'
& $compiler /nologo /optimize+ /platform:x64 /target:winexe /r:System.Windows.Forms.dll /r:System.Drawing.dll "/out:$temporary" (Join-Path $PSScriptRoot 'deskflow-switcher.cs') (Join-Path $PSScriptRoot 'clipboard-image-repair.cs')
if($LASTEXITCODE -ne 0){throw 'Build Deskflow switcher gagal.'}
Move-Item $temporary $exe -Force
Remove-Item $stop -ErrorAction SilentlyContinue
$launcher=Join-Path $PSScriptRoot 'start-deskflow-switcher.vbs'
Set-Content $launcher ('CreateObject("WScript.Shell").Run """{0}""", 0, False' -f $exe) -Encoding Unicode
$shell=New-Object -ComObject WScript.Shell
$shortcut=$shell.CreateShortcut($shortcutPath)
$shortcut.TargetPath=Join-Path $env:WINDIR 'System32\wscript.exe'
$shortcut.Arguments='"'+$launcher+'"'
$shortcut.WorkingDirectory=$PSScriptRoot
$shortcut.Save()
if([Diagnostics.Process]::GetCurrentProcess().SessionId -eq 0) {
    $action=New-ScheduledTaskAction -Execute $shortcut.TargetPath -Argument $shortcut.Arguments
    $principal=New-ScheduledTaskPrincipal -UserId ([Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive -RunLevel Limited
    Register-ScheduledTask -TaskName 'GameDesk-Deskflow-Switcher-Start' -Action $action -Principal $principal -Force | Out-Null
    Start-ScheduledTask 'GameDesk-Deskflow-Switcher-Start'
} else {
    Start-Process -FilePath $shortcut.TargetPath -ArgumentList $shortcut.Arguments
}
Write-Output 'Deskflow switcher installed for this user and started in the desktop session.'
