$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$python = Join-Path $projectRoot ".venv\Scripts\python.exe"
$migration = Join-Path $projectRoot "migrate_to_local_mysql.py"

if (-not (Test-Path -LiteralPath $python)) {
    throw "Project Python environment is missing. Run: python -m venv .venv; .\.venv\Scripts\python.exe -m pip install -r requirements.txt"
}
if (-not (Test-Path -LiteralPath $migration)) {
    throw "Migration script was not found: $migration"
}

Write-Host "This backs up the current database, then merges its rows into localhost:3306/railway_booking."
Write-Host "Enter the local MySQL root password at the hidden prompt."
Push-Location $projectRoot
try { & $python $migration }
finally { Pop-Location }
if ($LASTEXITCODE -ne 0) { throw "Database migration did not complete. Review the migration report and terminal output." }
