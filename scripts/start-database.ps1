# Starts Docker Desktop if it is not running, then the MarineScope database.
# Usage (from the repo root):
#   powershell -ExecutionPolicy Bypass -File scripts/start-database.ps1
#
# Why this exists: on this project's development machine Docker Desktop sometimes
# refuses to start with "remove ...\dockerInference: The file cannot be accessed
# by the system". It leaves socket files behind that Windows will not delete, and
# then trips over them. Renaming the folders that hold them lets Docker create
# fresh ones. Nothing is deleted; the renamed folders are named *.stale-<time>.
$root = Split-Path -Parent $PSScriptRoot
$dockerDesktop = "C:\Program Files\Docker\Docker\Docker Desktop.exe"

function Test-Engine {
    docker info --format '{{.ServerVersion}}' 2>$null | Out-Null
    return ($LASTEXITCODE -eq 0)
}

function Test-HasLeftoverSocket($folder) {
    if (-not (Test-Path $folder)) { return $false }
    $sockets = Get-ChildItem $folder -Force -File -ErrorAction SilentlyContinue |
        Where-Object { $_.Attributes -band [IO.FileAttributes]::ReparsePoint }
    return [bool]$sockets
}

if (Test-Engine) {
    Write-Host "Docker engine is already running."
} else {
    if (-not (Test-Path $dockerDesktop)) {
        Write-Host "Docker Desktop was not found at $dockerDesktop. Start Docker yourself, then run this again."
        exit 1
    }
    # A start can clear one leftover socket and then trip over another, so try a few times.
    $ready = $false
    foreach ($try in 1..3) {
        # Close any half-started Docker Desktop (for example one showing the error dialog).
        Get-Process | Where-Object { $_.ProcessName -match '^(Docker Desktop|com\.docker\..*|docker-ai)$' } |
            Stop-Process -Force -ErrorAction SilentlyContinue
        Start-Sleep -Seconds 3

        $stamp = Get-Date -Format "yyyyMMdd-HHmmss"
        $folders = @{
            "$env:LOCALAPPDATA\Docker\run"            = "run.stale-$stamp"
            "$env:LOCALAPPDATA\docker-secrets-engine" = "docker-secrets-engine.stale-$stamp"
        }
        foreach ($folder in $folders.Keys) {
            if (Test-HasLeftoverSocket $folder) {
                try {
                    Rename-Item $folder $folders[$folder] -ErrorAction Stop
                    Write-Host "Moved leftover socket folder aside: $folder -> $($folders[$folder])"
                } catch {
                    Write-Host "Could not move $folder aside: $($_.Exception.Message)"
                }
            }
        }

        Write-Host "Starting Docker Desktop, attempt $try of 3 (this can take a minute or two)..."
        Start-Process $dockerDesktop
        foreach ($attempt in 1..20) {
            Start-Sleep -Seconds 5
            if (Test-Engine) { $ready = $true; break }
        }
        if ($ready) { break }
        Write-Host "Docker engine did not come up within 100 seconds."
    }
    if (-not $ready) {
        Write-Host "Docker engine did not start. Check Docker Desktop for an error message."
        exit 1
    }
    Write-Host "Docker engine is running."
}

Push-Location $root
docker compose up -d --wait
$compose = $LASTEXITCODE
if ($compose -eq 0) {
    # "healthy" can be reported a moment early the first time a database is created,
    # so wait until a real query succeeds.
    $answered = $false
    foreach ($attempt in 1..20) {
        docker compose exec -T db psql -U marinescope -d marinescope -tAc "select 1" 2>$null | Out-Null
        if ($LASTEXITCODE -eq 0) { $answered = $true; break }
        Start-Sleep -Seconds 2
    }
}
Pop-Location

if ($compose -ne 0 -or -not $answered) {
    Write-Host "The database did not start. Run 'docker compose logs db' to see why."
    exit 1
}
Write-Host "Database is ready on port $(if ($env:MARINESCOPE_DB_PORT) { $env:MARINESCOPE_DB_PORT } else { '5432' })."
