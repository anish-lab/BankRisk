# Start the migrated local BankRisk stack. Run from any directory.
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
Push-Location $repo
try {
    rtk uv run --locked python -c 'from backend.app.core.config import Settings; Settings()'
    if ($LASTEXITCODE -ne 0) { throw 'Check local configuration. For a new installation run scripts/init_local.ps1.' }
    rtk proxy docker compose up -d --wait postgres
    if ($LASTEXITCODE -ne 0) { throw 'PostgreSQL startup failed.' }

    rtk uv run --locked python -c 'from backend.app.db.session import make_engine; make_engine().connect().close()'
    if ($LASTEXITCODE -ne 0) { throw 'Database authentication failed. Check the configured role and initialized volume.' }

    $runtime = Join-Path $repo 'data/runtime'
    New-Item -ItemType Directory -Force $runtime | Out-Null
    $uv = (Get-Command uv -ErrorAction Stop).Source

    function Start-BankRiskProcess($name, $module, $arguments) {
        $pidFile = Join-Path $runtime "$name.pid"
        if (Test-Path -LiteralPath $pidFile) {
            $existingId = [int](Get-Content -LiteralPath $pidFile -Raw)
            $existing = Get-CimInstance Win32_Process -Filter "ProcessId=$existingId"
            if ($existing -and $existing.CommandLine -like "*$module*") {
                return $existingId
            }
        }
        $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
        $process = Start-Process -FilePath $uv -ArgumentList $arguments -WorkingDirectory $repo `
            -RedirectStandardOutput (Join-Path $runtime "$name-$stamp.log") `
            -RedirectStandardError (Join-Path $runtime "$name-$stamp-error.log") `
            -WindowStyle Hidden -PassThru
        Set-Content -LiteralPath $pidFile -Value $process.Id
        return $process.Id
    }

    $apiId = Start-BankRiskProcess 'api' 'backend.app.main:create_app' @(
        'run', '--locked', 'uvicorn', 'backend.app.main:create_app', '--factory', '--host', '127.0.0.1', '--port', '8000'
    )
    $healthUrl = 'http://127.0.0.1:8000/api/v1/health'
    $healthy = $false
    for ($attempt = 0; $attempt -lt 30; $attempt++) {
        try {
            $health = Invoke-RestMethod -Uri $healthUrl -TimeoutSec 2
            if ($health.status -eq 'ok' -and $health.database -eq 'connected') {
                $healthy = $true
                break
            }
        } catch { }
        Start-Sleep -Seconds 1
    }
    if (-not $healthy -or -not (Get-Process -Id $apiId -ErrorAction SilentlyContinue)) {
        throw "BankRisk API failed to start. Check $runtime and port 8000."
    }

    $workerId = Start-BankRiskProcess 'worker' 'backend.app.worker' @('run', '--locked', 'python', '-m', 'backend.app.worker')
    Start-Sleep -Seconds 2
    if (-not (Get-Process -Id $workerId -ErrorAction SilentlyContinue)) {
        throw "BankRisk worker failed to start. Check $runtime."
    }
    Write-Output "API: http://localhost:8000/docs (PID $apiId); worker PID $workerId; logs: $runtime"
} finally {
    Pop-Location
}
