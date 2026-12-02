param(
    [string]$CardRoot = 'D:\JavaCard',
    [string]$PgBin = 'D:\DevTools\PostgreSQL17\pgsql\bin'
)
$ErrorActionPreference = 'Stop'
$repo = Split-Path $PSScriptRoot -Parent
$runtime = Join-Path $repo '.runtime'
$python = Join-Path $repo 'backend\.venv\Scripts\python.exe'
$pythonw = Join-Path $repo 'backend\.venv\Scripts\pythonw.exe'
$statePath = Join-Path $runtime 'stack.json'
$originalMode = Test-Path -LiteralPath (Join-Path $runtime 'cutover.json')
if (-not (Test-Path -LiteralPath $python)) { throw 'Prepare backend dependencies first.' }
if (-not (Test-Path -LiteralPath (Join-Path $runtime 'integration.json'))) {
    throw 'Missing local configuration; follow docs/ORACLE_INTEGRATION.md.'
}
$owned = @{}
if (Test-Path -LiteralPath $statePath) {
    $saved = Get-Content -LiteralPath $statePath -Raw | ConvertFrom-Json
    foreach ($property in $saved.PSObject.Properties) { $owned[$property.Name] = $property.Value }
}
function Start-Owned([string]$Name, [string]$Executable, [string[]]$Arguments, [string]$WorkingDir) {
    if ($owned.ContainsKey($Name)) {
        $processInfo = Get-CimInstance Win32_Process -Filter "ProcessId = $($owned[$Name])"
        if ($processInfo -and $processInfo.ExecutablePath -eq $Executable) { return }
    }
    $taskProcess = Start-Process -FilePath $Executable -ArgumentList $Arguments -WorkingDirectory $WorkingDir `
        -WindowStyle Hidden -RedirectStandardOutput (Join-Path $runtime "$Name.stdout.log") `
        -RedirectStandardError (Join-Path $runtime "$Name.stderr.log") -PassThru
    $owned[$Name] = $taskProcess.Id
    $owned | ConvertTo-Json | Set-Content -LiteralPath $statePath -Encoding utf8
}
function Wait-Health([string]$Url) {
    $deadline = [DateTime]::UtcNow.AddSeconds(45)
    do {
        try { Invoke-RestMethod -Uri $Url -TimeoutSec 2 | Out-Null; return } catch { }
        Start-Sleep -Milliseconds 300
    } while ([DateTime]::UtcNow -lt $deadline)
    throw "Service did not start: $Url. See .runtime logs."
}
& (Join-Path $PSScriptRoot 'dev-db.ps1') start -Port 55433 -PgBin $PgBin `
    -DataDir (Join-Path $runtime 'postgres\pgdata')
if ($LASTEXITCODE -ne 0) { throw 'Private PostgreSQL failed.' }
Push-Location (Join-Path $repo 'backend')
try {
    & $python -B -E -m alembic upgrade head
    if ($LASTEXITCODE -ne 0) { throw 'Migration failed.' }
    if (-not $originalMode) {
        & $python -B -E -m app.cli seed-dev
        if ($LASTEXITCODE -ne 0) { throw 'Seed failed.' }
    }
} finally { Pop-Location }
Start-Owned 'backend' $pythonw @('-m','uvicorn','app.main:app','--host','127.0.0.1','--port','8001') `
    (Join-Path $repo 'backend')
Wait-Health 'http://127.0.0.1:8001/health'
if ($originalMode) {
    Push-Location $CardRoot
    try {
        & (Join-Path $CardRoot '.venv\Scripts\python.exe') -B -E -m releasepass.oracle_runtime start
        if ($LASTEXITCODE -ne 0) { throw 'Original Oracle runtime failed.' }
    } finally { Pop-Location }
    Start-Owned 'bridge' $pythonw @('-B','-E',(Join-Path $repo 'tools\oracle_bridge'),'--card-root',$CardRoot,'--transport','pcsc') $repo
} else {
    Start-Owned 'bridge' $pythonw @('-B','-E',(Join-Path $repo 'tools\oracle_bridge'),'--card-root',$CardRoot,'--create') $repo
}
Wait-Health 'http://127.0.0.1:8766/health'
if (-not $originalMode) {
    & $python -B -E (Join-Path $PSScriptRoot 'bootstrap_oracle_demo.py')
    if ($LASTEXITCODE -ne 0) { throw 'Card bootstrap failed.' }
}
$nodePath = (Get-Command node.exe -ErrorAction Stop).Source
Start-Owned 'web' $nodePath @((Join-Path $repo 'web\node_modules\vite\bin\vite.js'),'--port','5173','--strictPort') `
    (Join-Path $repo 'web')
Wait-Health 'http://127.0.0.1:5173'
Write-Output 'Web: http://127.0.0.1:5173'
Write-Output 'Backend: http://127.0.0.1:8001; Oracle bridge: http://127.0.0.1:8766'
Write-Output 'APDU monitor: http://127.0.0.1:8766/apdu-monitor (Admin login)'
Write-Output 'Local credentials and PIN: .runtime\DEMO_ACCESS.txt'
