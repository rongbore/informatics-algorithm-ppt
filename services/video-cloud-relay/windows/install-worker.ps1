$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$Config = Join-Path $Root "worker.env"
$Example = Join-Path $Root "worker.env.example"
$Venv = Join-Path $Root ".venv-worker"
$TaskName = "InteractiveLessonVideoWorker"
$RunScript = Join-Path $PSScriptRoot "run-worker.ps1"

if (-not (Get-Command py.exe -ErrorAction SilentlyContinue)) {
    throw "Python Launcher (py.exe) is required. Install Python 3.10+ and rerun this installer."
}
$VersionText = & py.exe -3 -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')"
$Version = [version]$VersionText.Trim()
if ($Version -lt [version]"3.10") { throw "Python 3.10 or newer is required; found $Version." }

if (-not (Test-Path $Config)) {
    Copy-Item $Example $Config
    Write-Host "Created worker.env from the example."
    Write-Host "Edit worker.env and replace every placeholder before running this installer again."
    exit 2
}
$Settings = @{}
Get-Content $Config | ForEach-Object {
    $line = $_.Trim()
    if ($line -and -not $line.StartsWith("#")) {
        $pair = $line -split "=", 2
        if ($pair.Count -eq 2) { $Settings[$pair[0].Trim()] = $pair[1].Trim().Trim('"').Trim("'") }
    }
}
foreach ($key in @("RELAY_URL", "RELAY_WORKER_TOKEN", "VIDEO_LOCAL_BRIDGE_URL", "VIDEO_LOCAL_BRIDGE_TOKEN")) {
    if (-not $Settings[$key] -or $Settings[$key] -match 'replace-with|YOUR-HTTPS|your-local') {
        throw "Configure $key in worker.env before installing the scheduled task."
    }
}
if ($Settings["RELAY_URL"] -notmatch '^https://') { throw "RELAY_URL must use HTTPS." }
if ($Settings["RELAY_WORKER_TOKEN"].Length -lt 32 -or $Settings["VIDEO_LOCAL_BRIDGE_TOKEN"].Length -lt 32) {
    throw "Worker and local bridge tokens must each contain at least 32 characters."
}

$Account = "$env:USERDOMAIN\$env:USERNAME"
& icacls.exe $Config /inheritance:r /grant:r "${Account}:(F)" "SYSTEM:(F)" | Out-Null
if ($LASTEXITCODE -ne 0) { throw "Could not restrict worker.env permissions." }

if (-not (Test-Path $Venv)) { & py.exe -3 -m venv $Venv }
$Python = Join-Path $Venv "Scripts\python.exe"
& $Python --version
if ($LASTEXITCODE -ne 0) { throw "Could not create worker Python environment." }

$TaskArgument = '-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "' + $RunScript + '"'
$Action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument $TaskArgument -WorkingDirectory $Root
$Trigger = New-ScheduledTaskTrigger -AtLogOn -User $Account
$Principal = New-ScheduledTaskPrincipal -UserId $Account -LogonType Interactive -RunLevel Limited
$SettingsTask = New-ScheduledTaskSettingsSet -StartWhenAvailable -RestartCount 5 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $Trigger -Principal $Principal -Settings $SettingsTask -Description "Runs the outbound AI lesson video worker for the local video bridge." -Force | Out-Null
Write-Host "Installed scheduled task: $TaskName"
Write-Host "It starts at your next Windows sign-in. Start it now with:"
Write-Host "Start-ScheduledTask -TaskName '$TaskName'"
