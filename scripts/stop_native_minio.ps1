# Stops only the exact BrainHub process recorded by start_native_minio.py.
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$state = Join-Path $root '.local\services\minio-process.json'
if (-not (Test-Path -LiteralPath $state)) { throw 'No BrainHub process handle' }
$lockPath = Join-Path $root '.local\services\minio-lifecycle.lock'
$maintenance = Join-Path $root '.local\services\minio-maintenance'
$lock = [IO.File]::Open($lockPath, [IO.FileMode]::OpenOrCreate, [IO.FileAccess]::ReadWrite, [IO.FileShare]::None)
try {
$record = Get-Content -LiteralPath $state -Raw | ConvertFrom-Json
$expectedData = Join-Path $root '.local\services\minio-data'
if ([IO.Path]::GetFullPath($record.data) -ne [IO.Path]::GetFullPath($expectedData)) { throw 'Data handle mismatch' }
$process = Get-CimInstance Win32_Process -Filter "ProcessId=$([int]$record.pid)"
if (-not $process) {
    [IO.File]::WriteAllText($maintenance, 'Manual stop; automatic recovery suppressed.')
    Write-Output 'Recorded process is no longer running; maintenance enabled; handle preserved.'
    exit 0
}
$created = ([DateTimeOffset]$process.CreationDate).ToUnixTimeSeconds()
if ($process.ExecutablePath -ne $record.binary -or
    -not $process.CommandLine.Contains($expectedData) -or
    -not $process.CommandLine.Contains('127.0.0.1:19000') -or
    [Math]::Abs($created - $record.started_at_epoch) -gt 10 -or
    (Get-FileHash -LiteralPath $record.binary -Algorithm SHA256).Hash.ToLower() -ne $record.binary_sha256) {
    throw 'Process identity mismatch; refusing to stop anything'
}
[IO.File]::WriteAllText($maintenance, 'Manual stop; automatic recovery suppressed.')
Stop-Process -Id ([int]$record.pid) -ErrorAction Stop
Write-Output 'BrainHub native MinIO stopped; data/secrets/handle preserved.'
} finally {
    $lock.Dispose()
}
