$ErrorActionPreference = 'Stop'
$repo = Split-Path $PSScriptRoot -Parent
$taskName = 'ReleasePass-Full-Backup-21h'
$existing = Get-ScheduledTask -TaskName $taskName -ErrorAction Stop
if ($existing.Description -notlike '*ReleasePass*') { throw 'Unrelated backup task.' }
$pythonw = Join-Path $repo 'backend\.venv\Scripts\pythonw.exe'
$scriptPath = Join-Path $repo 'scripts\backup_original_stack.py'
$action = New-ScheduledTaskAction -Execute $pythonw `
    -Argument ('-B -E "' + $scriptPath + '" --due') -WorkingDirectory $repo
Set-ScheduledTask -TaskName $taskName -Action $action | Out-Null
$updated = Get-ScheduledTask -TaskName $taskName
$info = Get-ScheduledTaskInfo -TaskName $taskName
[pscustomobject]@{ TaskName=$taskName; Execute=$updated.Actions.Execute;
    NextRunTime=$info.NextRunTime.ToString('o'); TriggersPreserved=$true } | ConvertTo-Json -Compress
