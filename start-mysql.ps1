$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$envFile = Join-Path $projectRoot ".env"
$hostName = "localhost"
$port = 3306

if (Test-Path -LiteralPath $envFile) {
    foreach ($line in Get-Content -LiteralPath $envFile) {
        if ($line -match '^MYSQL_HOST=(.*)$') {
            $hostName = $Matches[1].Trim().Trim('"').Trim("'")
        }
        if ($line -match '^MYSQL_PORT=(.*)$') {
            $port = [int]$Matches[1].Trim().Trim('"').Trim("'")
        }
    }
}
$isDefaultLocalMysql = ($hostName -in @("localhost", "127.0.0.1", ".") -and $port -eq 3306)

$tcp = [System.Net.Sockets.TcpClient]::new()
try {
    $tcp.Connect($hostName, $port)
    Write-Host "MySQL is already listening on ${hostName}:$port."
    exit 0
}
catch { }
finally { $tcp.Dispose() }

$mysqlService = Get-Service -Name "MySQL80" -ErrorAction SilentlyContinue
if (-not $isDefaultLocalMysql -or -not $mysqlService) {
    throw "MySQL is not listening on ${hostName}:$port. Start the configured local MySQL server, then retry."
}
if ($mysqlService.Status -ne "Running") {
    Write-Host "Starting MySQL80..."
    try { Start-Service -Name "MySQL80" }
    catch { throw "Could not start MySQL80. Start it in Windows Services and retry." }
}

$ready = $false
for ($attempt = 0; $attempt -lt 40; $attempt++) {
    Start-Sleep -Milliseconds 500
    $tcp = [System.Net.Sockets.TcpClient]::new()
    try { $tcp.Connect($hostName, $port); $ready = $true; break }
    catch { }
    finally { $tcp.Dispose() }
}
if (-not $ready) { throw "MySQL80 did not start listening on ${hostName}:$port." }
Write-Host "MySQL80 is ready on ${hostName}:$port."
