[CmdletBinding()]
param([string]$OutputPath = ".\cosyvoice_runtime_report.json")
$ErrorActionPreference = "Continue"

function Invoke-Check([string]$File, [string[]]$Arguments) {
    $cmd = Get-Command $File -ErrorAction SilentlyContinue
    if (-not $cmd) { return [pscustomobject]@{ available=$false; output=@() } }
    try {
        $out = & $File @Arguments 2>&1
        return [pscustomobject]@{ available=$true; path=$cmd.Source; output=@($out | ForEach-Object { "$_" }) }
    } catch {
        return [pscustomobject]@{ available=$true; path=$cmd.Source; error=$_.Exception.Message; output=@() }
    }
}

$python = Invoke-Check "py" @("-0p")
$conda = Invoke-Check "conda" @("env","list")
$wslStatus = Invoke-Check "wsl" @("--status")
$wslList = Invoke-Check "wsl" @("--list","--quiet")
$git = Invoke-Check "git" @("--version")
$ram = Get-CimInstance Win32_ComputerSystem -ErrorAction SilentlyContinue
$os = Get-CimInstance Win32_OperatingSystem -ErrorAction SilentlyContinue
$drive = Get-CimInstance Win32_LogicalDisk -Filter "DeviceID='D:'" -ErrorAction SilentlyContinue | Select-Object -First 1
$python310 = @($python.output | Where-Object { $_ -match '3\.10' })
$wslInstalled = $false
if ($wslList.available) {
    $wslInstalled = @($wslList.output | Where-Object { $_.Trim() -and $_ -notmatch 'Windows Subsystem|No installed distributions' }).Count -gt 0
}
$report = [ordered]@{
    generated_at=(Get-Date).ToString("o")
    os=$os.Caption
    ram_gib=if($ram.TotalPhysicalMemory){[math]::Round($ram.TotalPhysicalMemory/1GB,2)}else{$null}
    d_drive_free_gib=if($drive.FreeSpace){[math]::Round($drive.FreeSpace/1GB,2)}else{$null}
    python_launcher=$python
    python310_detected=($python310.Count -gt 0)
    python310_entries=$python310
    conda=$conda
    wsl_status=$wslStatus
    wsl_distributions=$wslList
    wsl_distribution_detected=$wslInstalled
    git=$git
    actions_taken=@("read_only_runtime_inventory","no_installation","no_model_download","no_cloud_api_calls")
    recommendation="Do not install CosyVoice yet. Review Python 3.10 / WSL / Conda availability first."
}
$full=[IO.Path]::GetFullPath($OutputPath)
$parent=Split-Path $full -Parent
if($parent -and !(Test-Path $parent)){New-Item -ItemType Directory -Force -Path $parent|Out-Null}
$report|ConvertTo-Json -Depth 8|Set-Content -Encoding UTF8 $full
Write-Host "CosyVoice runtime probe completed." -ForegroundColor Green
Write-Host "Report: $full" -ForegroundColor Cyan
Write-Host "Python 3.10 detected: $($report.python310_detected)"
Write-Host "WSL distribution detected: $($report.wsl_distribution_detected)"
Write-Host "Conda available: $($report.conda.available)"
Write-Host "No packages installed; no models downloaded; no cloud calls made."
