# Local quality gate. No package installation, network calls, Git push or cloud model calls.
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
Push-Location $root
try {
    $python = Join-Path $root '.venv\Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $python)) { $python = 'python' }
    & $python -m compileall -q src tests
    if ($LASTEXITCODE -ne 0) { throw 'Compile failed' }
    & $python -m pytest -q
    if ($LASTEXITCODE -ne 0) { throw 'Python tests failed' }
    & node --check web/src/main.js
    if ($LASTEXITCODE -ne 0) { throw 'JavaScript syntax failed' }
    & node --test web/tests/events.test.mjs
    if ($LASTEXITCODE -ne 0) { throw 'JavaScript tests failed' }
    & node web/build.mjs
    if ($LASTEXITCODE -ne 0) { throw 'Web build failed' }
    & git diff --check
    if ($LASTEXITCODE -ne 0) { throw 'Whitespace check failed' }
} finally { Pop-Location }
