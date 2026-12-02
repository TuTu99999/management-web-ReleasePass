<#
.SYNOPSIS
  Run a private PostgreSQL instance for ReleasePass dev/test without Docker or admin rights.

.DESCRIPTION
  Uses PostgreSQL binaries that already exist on the machine (or -PgBin / $env:PG_BIN),
  keeps data in the current user's profile, listens only on 127.0.0.1 and a separate
  port (default 5433) so it never touches a system PostgreSQL service.

  Commands:
    init    create the data folder, role 'releasepass', databases releasepass + releasepass_test
    start   start the instance
    stop    stop the instance
    status  show whether it is running
    url     print DATABASE_URL / TEST_DATABASE_URL for backend/.env

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts/dev-db.ps1 init
  powershell -ExecutionPolicy Bypass -File scripts/dev-db.ps1 start
#>
param(
    [Parameter(Position = 0)]
    [ValidateSet('init', 'start', 'stop', 'status', 'url')]
    [string]$Command = 'status',
    [int]$Port = 5433,
    [string]$PgBin = $env:PG_BIN,
    [string]$DataDir = (Join-Path $env:LOCALAPPDATA 'ReleasePass\pgdata')
)

$ErrorActionPreference = 'Stop'

# Dev-only credentials, same as backend/.env.example (instance is loopback-only).
$DbUser = 'releasepass'
$DbPassword = 'releasepass_local'

function Find-PgBin {
    if ($PgBin -and (Test-Path (Join-Path $PgBin 'pg_ctl.exe'))) { return $PgBin }
    $candidates = @()
    foreach ($root in @("$env:ProgramFiles\PostgreSQL", "$env:LOCALAPPDATA\Programs\PostgreSQL", "$env:USERPROFILE\pgsql")) {
        if (Test-Path $root) {
            $candidates += Get-ChildItem -Path $root -Directory -ErrorAction SilentlyContinue |
                ForEach-Object { Join-Path $_.FullName 'bin' } |
                Where-Object { Test-Path (Join-Path $_ 'pg_ctl.exe') }
            if (Test-Path (Join-Path $root 'bin\pg_ctl.exe')) { $candidates += (Join-Path $root 'bin') }
        }
    }
    if (-not $candidates) {
        throw "PostgreSQL binaries not found. Pass -PgBin <folder containing pg_ctl.exe> or set PG_BIN."
    }
    # Highest major version first
    $ranked = $candidates | Sort-Object -Descending -Property {
        $leaf = Split-Path (Split-Path $_ -Parent) -Leaf
        $n = 0
        if ([int]::TryParse($leaf, [ref]$n)) { $n } else { 0 }
    }
    return @($ranked)[0]
}

$bin = Find-PgBin
$pgCtl = Join-Path $bin 'pg_ctl.exe'
$initdb = Join-Path $bin 'initdb.exe'
$psql = Join-Path $bin 'psql.exe'
$logFile = Join-Path (Split-Path $DataDir -Parent) 'postgres.log'

function Invoke-Psql([string]$Database, [string]$Sql) {
    $env:PGPASSWORD = $DbPassword
    try {
        & $psql -h 127.0.0.1 -p $Port -U $DbUser -d $Database -v ON_ERROR_STOP=1 -tAc $Sql
        if ($LASTEXITCODE -ne 0) { throw "psql failed: $Sql" }
    } finally {
        Remove-Item Env:PGPASSWORD -ErrorAction SilentlyContinue
    }
}

function Test-Running {
    & $pgCtl status -D $DataDir *> $null
    return ($LASTEXITCODE -eq 0)
}

function Start-Db {
    if (-not (Test-Path (Join-Path $DataDir 'PG_VERSION'))) { throw "Not initialized. Run: dev-db.ps1 init" }
    if (Test-Running) { Write-Host "Already running on 127.0.0.1:$Port"; return }
    & $pgCtl start -D $DataDir -l $logFile -w -o "-p $Port -c listen_addresses=127.0.0.1"
    if ($LASTEXITCODE -ne 0) { throw "pg_ctl start failed; see $logFile" }
    Write-Host "Started on 127.0.0.1:$Port (data: $DataDir)"
}

switch ($Command) {
    'init' {
        if (Test-Path (Join-Path $DataDir 'PG_VERSION')) {
            Write-Host "Data folder already exists: $DataDir"
        } else {
            New-Item -ItemType Directory -Force -Path $DataDir | Out-Null
            $pwFile = [System.IO.Path]::GetTempFileName()
            try {
                Set-Content -Path $pwFile -Value $DbPassword -NoNewline -Encoding ascii
                & $initdb -D $DataDir -U $DbUser --pwfile=$pwFile --auth=scram-sha-256 -E UTF8 --locale=C
                if ($LASTEXITCODE -ne 0) { throw "initdb failed" }
            } finally {
                Remove-Item $pwFile -Force -ErrorAction SilentlyContinue
            }
            # Allow only loopback connections.
            @(
                'host all all 127.0.0.1/32 scram-sha-256',
                'host all all ::1/128 scram-sha-256'
            ) | Set-Content -Path (Join-Path $DataDir 'pg_hba.conf') -Encoding ascii
        }
        Start-Db
        foreach ($db in @('releasepass', 'releasepass_test')) {
            $exists = Invoke-Psql 'postgres' "SELECT 1 FROM pg_database WHERE datname = '$db'"
            if (-not $exists) { Invoke-Psql 'postgres' "CREATE DATABASE $db" | Out-Null; Write-Host "Created database $db" }
        }
        & $PSCommandPath url -Port $Port -PgBin $bin -DataDir $DataDir
    }
    'start' { Start-Db }
    'stop' {
        if (Test-Running) { & $pgCtl stop -D $DataDir -m fast -w; Write-Host 'Stopped.' } else { Write-Host 'Not running.' }
    }
    'status' {
        if (Test-Running) { Write-Host "Running on 127.0.0.1:$Port (data: $DataDir, bin: $bin)" } else { Write-Host "Not running (data: $DataDir)" }
    }
    'url' {
        Write-Host "DATABASE_URL=postgresql+psycopg://${DbUser}:${DbPassword}@127.0.0.1:$Port/releasepass"
        Write-Host "TEST_DATABASE_URL=postgresql+psycopg://${DbUser}:${DbPassword}@127.0.0.1:$Port/releasepass_test"
    }
}
