param(
    [Parameter(Mandatory=$true)][string]$Config,
    [Parameter(Mandatory=$true)][string]$Python,
    [switch]$Remove
)
$ErrorActionPreference = 'Stop'
$configPath = (Resolve-Path -LiteralPath $Config).Path
$pythonPath = (Resolve-Path -LiteralPath $Python).Path
$cfg = Get-Content -LiteralPath $configPath -Raw | ConvertFrom-Json
if ($cfg.enabled -ne $true -or -not $cfg.consent) { throw 'Explicit intake consent required' }
$hash = [System.Security.Cryptography.SHA256]::Create()
$id = [System.BitConverter]::ToString($hash.ComputeHash([Text.Encoding]::UTF8.GetBytes($configPath))).Replace('-', '').Substring(0,12)
$taskName = "JimengDemandIntake-$id"
if ($Remove) {
    Unregister-ScheduledTask -TaskName $taskName -Confirm:$false
    Write-Output "Removed $taskName"
    exit
}
$scriptPath = Join-Path $PSScriptRoot 'base_intake.py'
if ($configPath.Contains('"') -or $pythonPath.Contains('"')) { throw 'Invalid path' }
$arguments = "-X utf8 `"$scriptPath`" --config `"$configPath`" --refresh"
if ($cfg.download_media -eq $true) { $arguments += ' --download' }
if ($cfg.tasks_root) { $arguments += ' --link-tasks' }
$action = New-ScheduledTaskAction -Execute $pythonPath -Argument $arguments -WorkingDirectory $cfg.root
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(30) -RepetitionInterval (New-TimeSpan -Minutes 30)
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 4)
$principal = New-ScheduledTaskPrincipal -UserId ([System.Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Description 'Archive authorized Feishu demand snapshots and media locally' -Force | Out-Null
Write-Output "Installed $taskName (every 30 minutes while logged in)"
