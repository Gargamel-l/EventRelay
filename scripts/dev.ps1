param(
    [ValidateRange(1, 65535)][int]$Port = 8000,
    [switch]$SkipInstall,
    [switch]$NoDemo
)

$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $projectRoot
if (-not $env:UV_CACHE_DIR) { $env:UV_CACHE_DIR = Join-Path $projectRoot '.cache\uv' }

function Invoke-Checked {
    # Explicit array binding also preserves arguments on Windows PowerShell 5.1.
    param(
        [Parameter(Mandatory = $true)][string]$Executable,
        [Parameter(Mandatory = $true)][string[]]$ArgumentList
    )
    & $Executable @ArgumentList
    if ($LASTEXITCODE -ne 0) { throw "Command failed: $Executable $($ArgumentList -join ' ')" }
}

$venvPython = Join-Path $projectRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $venvPython)) {
    $uv = Get-Command uv -ErrorAction SilentlyContinue
    $localUv = Join-Path $env:USERPROFILE '.local\bin\uv.exe'
    if ($uv) {
        Invoke-Checked -Executable $uv.Source -ArgumentList @('venv', '--python', '>=3.11', '.venv')
    } elseif (Test-Path -LiteralPath $localUv) {
        Invoke-Checked -Executable $localUv -ArgumentList @('venv', '--python', '>=3.11', '.venv')
    } else {
        $python = Get-Command python -ErrorAction SilentlyContinue
        if ($python) {
            Invoke-Checked -Executable $python.Source -ArgumentList @('-m', 'venv', '.venv')
        } else {
            $py = Get-Command py -ErrorAction SilentlyContinue
            if (-not $py) { throw 'Install Python 3.11+ or uv first: https://docs.astral.sh/uv/getting-started/installation/' }
            & $py.Source -3.11 -c 'import sys; assert sys.version_info >= (3, 11)' 2>$null
            if ($LASTEXITCODE -eq 0) {
                Invoke-Checked -Executable $py.Source -ArgumentList @('-3.11', '-m', 'venv', '.venv')
            } else {
                Invoke-Checked -Executable $py.Source -ArgumentList @('-3', '-m', 'venv', '.venv')
            }
        }
    }
}

if (-not $SkipInstall) {
    $uv = Get-Command uv -ErrorAction SilentlyContinue
    $localUv = Join-Path $env:USERPROFILE '.local\bin\uv.exe'
    if ($uv) {
        Invoke-Checked -Executable $uv.Source -ArgumentList @('pip', 'install', '--python', $venvPython, '-e', 'backend[dev]')
    } elseif (Test-Path -LiteralPath $localUv) {
        Invoke-Checked -Executable $localUv -ArgumentList @('pip', 'install', '--python', $venvPython, '-e', 'backend[dev]')
    } else {
        Invoke-Checked -Executable $venvPython -ArgumentList @('-m', 'pip', 'install', '-e', 'backend[dev]')
    }
    if (-not (Get-Command npm -ErrorAction SilentlyContinue)) { throw 'Node.js 22+ with npm is required to build the dashboard.' }
    Push-Location -LiteralPath (Join-Path $projectRoot 'frontend')
    try {
        if (Test-Path -LiteralPath 'package-lock.json') {
            Invoke-Checked -Executable 'npm.cmd' -ArgumentList @('ci')
        } else {
            Invoke-Checked -Executable 'npm.cmd' -ArgumentList @('install')
        }
        Invoke-Checked -Executable 'npm.cmd' -ArgumentList @('run', 'build')
    } finally { Pop-Location }
}

if (-not (Test-Path -LiteralPath (Join-Path $projectRoot 'frontend\dist\index.html'))) {
    throw 'Dashboard build missing. Run the script without -SkipInstall first.'
}

New-Item -ItemType Directory -Force -Path (Join-Path $projectRoot '.eventrelay') | Out-Null
$env:EVENTRELAY_DATABASE_URL = 'sqlite+aiosqlite:///./.eventrelay/local.db'
$env:EVENTRELAY_RABBITMQ_URL = ''
$env:EVENTRELAY_EMBEDDED_WORKER = 'true'
$env:EVENTRELAY_DEMO_MODE = if ($NoDemo) { 'false' } else { 'true' }
$env:EVENTRELAY_ALLOW_PRIVATE_URLS = if ($NoDemo) { 'false' } else { 'true' }
$env:EVENTRELAY_DEMO_RECEIVER_URL = "http://127.0.0.1:$Port/demo/receiver"
$env:EVENTRELAY_FRONTEND_DIST = Join-Path $projectRoot 'frontend\dist'
$backendPath = Join-Path $projectRoot 'backend'
$env:PYTHONPATH = if ($env:PYTHONPATH) { "$backendPath$([IO.Path]::PathSeparator)$env:PYTHONPATH" } else { $backendPath }
if (-not $env:EVENTRELAY_ADMIN_TOKEN) {
    $env:EVENTRELAY_ADMIN_TOKEN = & $venvPython -c 'import secrets; print(secrets.token_urlsafe(32))'
    if ($LASTEXITCODE -ne 0) { throw 'Could not generate an admin token.' }
}

Write-Host ''
Write-Host "EventRelay: http://127.0.0.1:$Port" -ForegroundColor Cyan
Write-Host "Admin token: $env:EVENTRELAY_ADMIN_TOKEN" -ForegroundColor Yellow
Write-Host 'Paste this token into the dashboard. Ctrl+C stops the local server.'
Write-Host 'Local mode uses SQLite and an embedded worker. Docker Compose uses PostgreSQL + RabbitMQ.'
Write-Host ''
Invoke-Checked -Executable $venvPython -ArgumentList @('-m', 'uvicorn', 'eventrelay.main:app', '--host', '127.0.0.1', '--port', "$Port")
