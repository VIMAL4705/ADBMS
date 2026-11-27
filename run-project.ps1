param([int]$WebPort = 8000)

$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$envFile = Join-Path $projectRoot ".env"
$python = Join-Path $projectRoot ".venv\Scripts\python.exe"

if (-not (Test-Path -LiteralPath $envFile)) {
    throw "Run .\setup-mysql.ps1 first; it backs up and migrates the existing database, then configures the local MySQL connection."
}
if (-not (Test-Path -LiteralPath $python)) {
    throw "Project Python environment is missing. Run: python -m venv .venv; .\.venv\Scripts\python.exe -m pip install -r requirements.txt"
}

$envLines = Get-Content -LiteralPath $envFile
$requiredValues = @{
    "MYSQL_HOST" = "localhost"
    "MYSQL_PORT" = "3306"
    "MYSQL_USER" = "root"
    "MYSQL_DATABASE" = "railway_booking"
}
foreach ($key in $requiredValues.Keys) {
    if ($envLines -notcontains ("$key=" + $requiredValues[$key])) {
        throw "The .env file does not target localhost:3306 / railway_booking as required. Run .\setup-mysql.ps1 to back up and migrate the existing database."
    }
}

& (Join-Path $projectRoot "start-mysql.ps1")
Write-Host "Starting the railway booking website..."
# Ensure an old VS Code terminal variable (for example MYSQL_PORT=3308) cannot
# override the migrated project .env when Python loads it.
foreach ($name in @("MYSQL_HOST", "MYSQL_PORT", "MYSQL_USER", "MYSQL_PASSWORD", "MYSQL_DATABASE")) {
    Remove-Item -LiteralPath "Env:$name" -ErrorAction SilentlyContinue
}
Push-Location $projectRoot
try { & $python app.py --port $WebPort }
finally { Pop-Location }
