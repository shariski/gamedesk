# Regression tests for the actual agent's GUI lifecycle helpers; no display control is executed.
$ErrorActionPreference = 'Stop'
$AgentPath = Join-Path (Split-Path -Parent $PSScriptRoot) 'windows/agent.ps1'
$Tokens = $null
$Errors = $null
$Ast = [Management.Automation.Language.Parser]::ParseFile($AgentPath, [ref]$Tokens, [ref]$Errors)
if ($Errors.Count -gt 0) { throw ($Errors | Out-String) }
$Helper = $Ast.Find({ param($Node)
    $Node -is [Management.Automation.Language.FunctionDefinitionAst] -and
    $Node.Name -eq 'Ensure-ControlMyMonitorRunning'
}, $true)
if (-not $Helper) { throw 'GUI lifecycle helper missing.' }
Invoke-Expression $Helper.Extent.Text
# Fake only platform process discovery/launch, keeping the actual lifecycle decision logic.
$script:GuiRunning = $false
$script:LaunchCount = 0
$script:LaunchFails = $false
function Test-ControlMyMonitorRunning { return $script:GuiRunning }
function Start-ControlMyMonitorWindow {
    $script:LaunchCount++
    if ($script:LaunchFails) { throw 'simulated launch failure' }
    $script:GuiRunning = $true
}
if (-not (Ensure-ControlMyMonitorRunning)) { throw 'Cold startup did not open the GUI.' }
if (Ensure-ControlMyMonitorRunning) { throw 'Existing instance opened again.' }
if ($script:LaunchCount -ne 1) { throw 'Duplicate GUI startup.' }
$script:GuiRunning = $false
if (-not (Ensure-ControlMyMonitorRunning)) { throw 'Manually closed GUI was not reopened.' }
if ($script:LaunchCount -ne 2) { throw 'Reopen count incorrect.' }
$script:GuiRunning = $false
$script:LaunchFails = $true
$Failed = $false
try { Ensure-ControlMyMonitorRunning } catch { $Failed = $true }
if (-not $Failed) { throw 'Failed launch incorrectly reported as success.' }
foreach ($File in @('install.ps1', 'uninstall.ps1')) {
    $ParseErrors = $null
    $null = [Management.Automation.Language.Parser]::ParseFile(
        (Join-Path (Split-Path -Parent $PSScriptRoot) "windows/$File"), [ref]$Tokens, [ref]$ParseErrors)
    if ($ParseErrors.Count -gt 0) { throw ($ParseErrors | Out-String) }
}
Write-Output 'PASS: cold startup, existing instance, reopen, launch failure, PowerShell script parsing.'
