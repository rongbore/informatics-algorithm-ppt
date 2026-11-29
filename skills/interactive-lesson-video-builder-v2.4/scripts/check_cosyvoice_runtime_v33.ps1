[CmdletBinding()]
param([string]$OutputPath = ".\cosyvoice_runtime_report.json")
$ErrorActionPreference = "Continue"
function Invoke-Check([string]$File, [string[]]$Arguments) {
    $cmd = Get-Command $File -ErrorAction SilentlyContinue
    if (-not $cmd) { return [pscustomobject]@{ available=$false; output=@(); exit_code=$null } }
    try {
        $out = & $File @Arguments 2>&1
        $code = $LASTEXITCODE
        $lines = @($out | ForEach-Object { (("$($_)" -replace [char]0,"").Trim()) } | Where-Object { $_ })
        return [pscustomobject]@{ available=$true; path=$cmd.Source; exit_code=$code; output=$lines }
    } catch {
        return [pscustomobject]@{ available=$true; path=$cmd.Source; error=$_.Exception.Message; exit_code=$LASTEXITCODE; output=@() }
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
$wslText = (($wslList.output -join [Environment]::NewLine) -replace [char]0,"").Trim()
$looksLikeHelp = $wslText -match '(?i)(--install|--distribution|--list|--help|usage:|用法|安装选项)'
$looksLikeNoDistro = $wslText -match '(?i)(no installed distributions|没有已安装的分发版|未安装分发版)'
$wslDistroNames = @()
if ($wslList.available -and $wslList.exit_code -eq 0 -and -not $looksLikeHelp -and -not $looksLikeNoDistro) {
    $wslDistroNames = @($wslList.output | ForEach-Object { (($_ -replace [char]0,"").Trim() -replace '^\*','').Trim() } |
        Where-Object { $_ -and $_ -notmatch '^(Windows Subsystem for Linux|Linux 用于 Windows|NAME)$' })
}
$wslDistroStatus = if ($wslDistroNames.Count -gt 0) { "confirmed" } elseif ($looksLikeNoDistro) { "none" } else { "unknown" }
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
    wsl_distribution_status=$wslDistroStatus
    wsl_distribution_names=$wslDistroNames
    wsl_distribution_detected=($wslDistroStatus -eq "confirmed")
    git=$git
    actions_taken=@("read_only_runtime_inventory","no_installation","no_model_download","no_cloud_api_calls")
    recommendation="If WSL distribution status is unknown, run wsl --list --verbose manually. Do not install or enable WSL automatically."
}
$full=[IO.Path]::GetFullPath($OutputPath)
$parent=Split-Path $full -Parent
if($parent -and !(Test-Path $parent)){New-Item -ItemType Directory -Force -Path $parent|Out-Null}
$report|ConvertTo-Json -Depth 8|Set-Content -Encoding UTF8 $full
Write-Host "CosyVoice runtime probe completed." -ForegroundColor Green
Write-Host "Report: $full" -ForegroundColor Cyan
Write-Host "Python 3.10 detected: $($report.python310_detected)"
Write-Host "WSL distribution status: $wslDistroStatus"
Write-Host "Conda available: $($report.conda.available)"
Write-Host "No packages installed; no models downloaded; no cloud calls made."
