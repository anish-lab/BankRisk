param([switch]$Provision)

$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
$api = 'http://127.0.0.1:8000/api/v1'
$runtime = Join-Path $repo 'data/runtime'
$credentialPath = Join-Path $runtime 'local-demo.clixml'

Push-Location $repo
try {
    $environment = rtk uv run --locked python -c 'from backend.app.core.config import Settings; print(Settings().environment.strip().lower())'
    if ($LASTEXITCODE -ne 0 -or $environment -ne 'development' -or $env:NODE_ENV -eq 'production') {
        throw 'The BankRisk demo launcher requires the local development environment.'
    }
    if (-not (Test-Path -LiteralPath $credentialPath)) {
        if (-not $Provision) { throw 'Run this script once with -Provision to create the local demo viewer.' }
        # Validate an existing provisioned administrator so registration cannot bootstrap an admin.
        $admin = Import-Clixml -LiteralPath (Join-Path $runtime 'local-admin.clixml')
        $adminBody = @{ email = $admin.UserName; password = $admin.GetNetworkCredential().Password } | ConvertTo-Json -Compress
        try {
            $identity = Invoke-RestMethod "$api/auth/login" -Method Post -ContentType 'application/json' -Body $adminBody
        } finally { Remove-Variable adminBody }
        if ($identity.role -ne 'admin') { throw 'An existing local administrator is required to provision the demo.' }

        $bytes = [byte[]]::new(32)
        $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
        try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
        $password = [Convert]::ToBase64String($bytes)
        $email = "bankrisk-demo-$([Guid]::NewGuid().ToString('N').Substring(0, 12))@example.test"
        $credential = [PSCredential]::new($email, (ConvertTo-SecureString $password -AsPlainText -Force))
        $body = @{ email = $email; password = $password } | ConvertTo-Json -Compress
        try {
            $viewer = Invoke-RestMethod "$api/auth/register" -Method Post -ContentType 'application/json' -Body $body
            if ($viewer.role -ne 'viewer' -or -not $viewer.is_active) { throw 'Demo provisioning did not return an active viewer.' }
            $credential | Export-Clixml -LiteralPath $credentialPath
        } finally { Remove-Variable body, password }
    }

    $demo = Import-Clixml -LiteralPath $credentialPath
    $previous = @{}
    $demoEnv = @{
        BANKRISK_DEMO_ENABLED = '1'
        BANKRISK_DEMO_EMAIL = $demo.UserName
        BANKRISK_DEMO_PASSWORD = $demo.GetNetworkCredential().Password
    }
    try {
        foreach ($name in $demoEnv.Keys) {
            $previous[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
            [Environment]::SetEnvironmentVariable($name, $demoEnv[$name], 'Process')
        }
        rtk proxy npm --prefix frontend run dev
        if ($LASTEXITCODE -ne 0) { throw 'Demo frontend exited unsuccessfully.' }
    } finally {
        foreach ($name in $previous.Keys) {
            [Environment]::SetEnvironmentVariable($name, $previous[$name], 'Process')
        }
    }
} finally {
    Pop-Location
}
