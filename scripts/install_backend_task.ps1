param(
    [Parameter(Mandatory=$true)][string]$Config,
    [Parameter(Mandatory=$true)][string]$Python,
    [switch]$Remove
)
$ErrorActionPreference = 'Stop'
$configPath = (Resolve-Path -LiteralPath $Config).Path
$pythonPath = (Resolve-Path -LiteralPath $Python).Path
if ($configPath.Contains('"') -or $pythonPath.Contains('"')) { throw 'Invalid path' }
$hash = [System.Security.Cryptography.SHA256]::Create()
$id = [System.BitConverter]::ToString($hash.ComputeHash([Text.Encoding]::UTF8.GetBytes($configPath))).Replace('-', '').Substring(0,12)
$taskName = "JimengBackendReview-$id"
if ($Remove) {
    Unregister-ScheduledTask -TaskName $taskName -Confirm:$false
    Write-Output "Removed $taskName"
    exit
}
$cfg = Get-Content -LiteralPath $configPath -Raw | ConvertFrom-Json
if ($cfg.inference_enabled -ne $true -or $cfg.review_enabled -ne $true) { throw 'Authorize inference and review first' }
$scriptPath = Join-Path $PSScriptRoot 'backend_review.py'
$action = New-ScheduledTaskAction -Execute $pythonPath -Argument "-X utf8 `"$scriptPath`" --config `"$configPath`""
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 10)
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 15)
$principal = New-ScheduledTaskPrincipal -UserId ([System.Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Description 'AI sampled visual review of explicitly bound cases, with call and estimated cost limits' -Force | Out-Null
Write-Output "Installed $taskName (every 10 minutes while logged in)"
