# Current-user-only recurring guard. No stored password, SYSTEM identity or business changes.
param(
    [Parameter(Mandatory = $true)][string]$Binary,
    [switch]$ConfirmBrainHubOnly,
    [switch]$Remove
)
$ErrorActionPreference = 'Stop'
if (-not $ConfirmBrainHubOnly) { throw 'Explicit BrainHub-only confirmation required' }
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$python = Join-Path $root '.venv\Scripts\python.exe'
$pythonw = Join-Path $root '.venv\Scripts\pythonw.exe'
$guard = Join-Path $root 'scripts\guard_native_minio.py'
$binaryPath = (Resolve-Path -LiteralPath $Binary).Path
foreach ($path in @($python, $pythonw, $guard, $binaryPath)) {
    if ($path.Contains('"') -or -not (Test-Path -LiteralPath $path -PathType Leaf)) {
        throw 'Invalid local executable or script'
    }
}
$arguments = '"' + $guard + '" --binary "' + $binaryPath + '" --confirm-brainhub-only --recover'
$name = 'BrainHub-NativeMinIO-Guard'
$description = 'BrainHub native MinIO guard; current-user-only; no business API changes.'
$sid = [System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value
$existing = Get-ScheduledTask -TaskName $name -TaskPath '\' -ErrorAction SilentlyContinue
if ($existing) {
    $taskUser = $existing.Principal.UserId
    if ($taskUser -notmatch '^S-1-') {
        $taskUser = ([System.Security.Principal.NTAccount]$taskUser).Translate([System.Security.Principal.SecurityIdentifier]).Value
    }
    if ($existing.Actions.Count -ne 1 -or $existing.Actions[0].Execute -ne $pythonw -or
        $existing.Actions[0].Arguments -ne $arguments -or $existing.Description -ne $description -or
        $taskUser -ne $sid -or $existing.Principal.RunLevel -ne 'Limited' -or
        $existing.Principal.LogonType -ne 'Interactive') {
        throw 'Existing task identity mismatch; refusing to replace or remove'
    }
    if ($Remove) {
        Unregister-ScheduledTask -TaskName $name -TaskPath '\' -Confirm:$false
        Write-Output 'BrainHub current-user guard task removed; MinIO/data unchanged.'
    } else {
        Write-Output 'BrainHub current-user guard task already registered; unchanged.'
    }
    exit 0
}
if ($Remove) { Write-Output 'BrainHub guard task is absent; unchanged.'; exit 0 }
# No recovery while installing: the existing instance must pass identity/readiness first.
$preflight = & $python $guard --binary $binaryPath --confirm-brainhub-only
if ($LASTEXITCODE -ne 0) { throw 'Guard preflight failed; task was not installed' }
if (($preflight | ConvertFrom-Json).status -ne 'healthy') {
    throw 'Guard instance is not healthy; task was not installed'
}
$action = New-ScheduledTaskAction -Execute $pythonw -Argument $arguments -WorkingDirectory $root
$principal = New-ScheduledTaskPrincipal -UserId $sid -LogonType Interactive -RunLevel Limited
$logon = New-ScheduledTaskTrigger -AtLogOn -User $sid
$recurring = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 1) -RepetitionDuration (New-TimeSpan -Days 3650)
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 3) -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -Hidden
Register-ScheduledTask -TaskName $name -TaskPath '\' -Action $action -Principal $principal -Trigger @($logon, $recurring) -Settings $settings -Description $description | Out-Null
Write-Output 'BrainHub guard registered: every minute and at logon; current user must be logged in.'
