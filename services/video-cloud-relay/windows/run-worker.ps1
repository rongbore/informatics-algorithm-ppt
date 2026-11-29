$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$Config = Join-Path $Root "worker.env"
$Python = Join-Path $Root ".venv-worker\Scripts\python.exe"
$Worker = Join-Path $Root "windows_worker.py"
$LogDir = Join-Path $Root "logs"
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
Start-Transcript -Path (Join-Path $LogDir "worker-transcript.log") -Append | Out-Null
try {
    if (-not (Test-Path $Config)) { throw "Missing worker.env. Run install-worker.ps1 first." }
    if (-not (Test-Path $Python)) { throw "Worker Python environment is missing. Run install-worker.ps1." }
    Get-Content $Config | ForEach-Object {
        $line = $_.Trim()
        if ($line -and -not $line.StartsWith("#")) {
            $pair = $line -split "=", 2
            if ($pair.Count -eq 2) {
                $name = $pair[0].Trim()
                $value = $pair[1].Trim().Trim('"').Trim("'")
                if ($name -match '^[A-Z_][A-Z0-9_]*
    }
    foreach ($name in @("RELAY_URL", "RELAY_WORKER_TOKEN", "VIDEO_LOCAL_BRIDGE_URL", "VIDEO_LOCAL_BRIDGE_TOKEN")) {
        if (-not [Environment]::GetEnvironmentVariable($name, "Process")) { throw "Required setting $name is missing from worker.env." }
    }
    if ($env:RELAY_URL -notmatch '^https://') { throw "RELAY_URL must use HTTPS." }
    & $Python $Worker
    if ($LASTEXITCODE -ne 0) { throw "Worker exited with code $LASTEXITCODE." }
}
catch {
    Write-Error $_
    exit 1
}
finally {
    Stop-Transcript | Out-Null
}
) { [Environment]::SetEnvironmentVariable($name, $value, "Process") }
            }
        }
    }
    foreach ($name in @("RELAY_URL", "RELAY_WORKER_TOKEN", "VIDEO_LOCAL_BRIDGE_URL", "VIDEO_LOCAL_BRIDGE_TOKEN")) {
        if (-not [Environment]::GetEnvironmentVariable($name, "Process")) { throw "Required setting $name is missing from worker.env." }
    }
    if ($env:RELAY_URL -notmatch '^https://') { throw "RELAY_URL must use HTTPS." }
    & $Python $Worker
    if ($LASTEXITCODE -ne 0) { throw "Worker exited with code $LASTEXITCODE." }
}
catch {
    Write-Error $_
    exit 1
}
finally {
    Stop-Transcript | Out-Null
}
