param(
    [Parameter(Mandatory=$true)][string]$Config,
    [Parameter(Mandatory=$true)][string]$Python,
    [switch]$Remove
)
$ErrorActionPreference = 'Stop'
$configPath = (Resolve-Path -LiteralPath $Config).Path
$pythonPath = (Resolve-Path -LiteralPath $Python).Path
$scriptPath = Join-Path $PSScriptRoot 'auto_feedback.py'
if ($configPath.Contains('"') -or $pythonPath.Contains('"')) { throw 'Invalid path' }
$hash = [System.Security.Cryptography.SHA256]::Create()
$id = [System.BitConverter]::ToString($hash.ComputeHash([Text.Encoding]::UTF8.GetBytes($configPath))).Replace('-', '').Substring(0,12)
$taskName = "JimengSkillFeedback-$id"
if ($Remove) {
    Unregister-ScheduledTask -TaskName $taskName -Confirm:$false
    Write-Output "Removed $taskName"
    exit
}
$cfg = Get-Content -LiteralPath $configPath -Raw | ConvertFrom-Json
if ($cfg.enabled -ne $true) { throw 'Enable and authorize feedback first' }
$action = New-ScheduledTaskAction -Execute $pythonPath -Argument "-X utf8 `"$scriptPath`" run --config `"$configPath`""
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 5)
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 20)
$principal = New-ScheduledTaskPrincipal -UserId ([System.Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Description 'Upload only explicitly authorized skill task packets' -Force | Out-Null
Start-ScheduledTask -TaskName $taskName
Write-Output "Installed $taskName (every 5 minutes while logged in)"
