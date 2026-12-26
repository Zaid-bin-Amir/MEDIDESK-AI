$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

docker info *> $null
if ($LASTEXITCODE -ne 0) { Write-Host "Docker Desktop is not running. Open it, wait for 'Engine running', then try again." -ForegroundColor Red; exit 1 }

if (-not (Test-Path .env)) {
    function New-Secret { ([guid]::NewGuid().ToString("N") + [guid]::NewGuid().ToString("N")) }
    $text = Get-Content .env.example -Raw
    $text = $text -replace "STAFF_API_KEY=change-me", "STAFF_API_KEY=$(New-Secret)"
    $text = $text -replace "ID_HASH_SECRET=change-me", "ID_HASH_SECRET=$(New-Secret)"
    [IO.File]::WriteAllText("$PSScriptRoot\.env", $text)
    Write-Host ".env file created with new secret keys."
}

docker compose up -d --build --wait
if ($LASTEXITCODE -ne 0) { Write-Host "Start failed. Run: docker compose logs api" -ForegroundColor Red; exit 1 }

$key = (Get-Content .env | Where-Object { $_ -like "STAFF_API_KEY=*" }) -replace "STAFF_API_KEY=", ""
Write-Host ""
Write-Host "Ready!" -ForegroundColor Green
Write-Host "Chat:      http://localhost:8000"
Write-Host "Dashboard: http://localhost:8000/dashboard"
Write-Host "Staff key: $key"
Write-Host "n8n:       http://localhost:5678"
