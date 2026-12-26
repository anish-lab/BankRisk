# Initialize a new local installation. Never overwrite an existing configuration.
$ErrorActionPreference = 'Stop'
$path = Join-Path (Split-Path -Parent $PSScriptRoot) '.env'
if (Test-Path -LiteralPath $path) { throw 'Existing .env preserved. Follow the rotation guide for an initialized database.' }
if ($env:DATABASE_URL -or $env:POSTGRES_PASSWORD) { throw 'Clear database environment overrides before local initialization.' }
New-Item -Path $path -ItemType File | Out-Null
$sid = [System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value
icacls.exe $path /inheritance:r /grant:r "*${sid}:F" | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'Unable to protect .env. No credentials written.' }
$generator = [System.Security.Cryptography.RandomNumberGenerator]::Create()
function New-BankRiskSecret {
    $bytes = New-Object byte[] 32
    $generator.GetBytes($bytes)
    return [BitConverter]::ToString($bytes).Replace('-', '').ToLowerInvariant()
}
try {
    $password = New-BankRiskSecret
    $jwt = New-BankRiskSecret
    $settings = @(
        "POSTGRES_PASSWORD=$password"
        "DATABASE_URL=postgresql+psycopg://bankrisk:${password}@127.0.0.1:5433/bankrisk"
        "JWT_SECRET_KEY=$jwt"
    )
    [IO.File]::WriteAllLines($path, $settings, [Text.UTF8Encoding]::new($false))
} finally {
    $generator.Dispose()
    Remove-Variable password, jwt, settings -ErrorAction SilentlyContinue
}
Write-Output 'Protected local configuration initialized. Existing PostgreSQL roles require separate rotation.'
