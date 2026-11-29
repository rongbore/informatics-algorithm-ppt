$ErrorActionPreference = "Stop"
$TaskName = "InteractiveLessonVideoWorker"
$Task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
if ($Task) {
    Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    Write-Host "Removed scheduled task $TaskName."
} else {
    Write-Host "Scheduled task not found."
}
Write-Host "worker.env, logs, worker-data and .venv-worker were retained. Remove them manually if no longer needed."
