[CmdletBinding()]
param(
    [string]$OutputPath = ".\cosyvoice_hardware_report.json",
    [string]$ModelRoot = "D:\AIModels\Fun-CosyVoice3-0.5B"
)

$ErrorActionPreference = "Continue"

function Get-PythonInfo {
    $candidates = @()
    foreach ($cmdName in @("python", "py")) {
        $cmd = Get-Command $cmdName -ErrorAction SilentlyContinue
        if ($cmd) {
            try {
                if ($cmdName -eq "py") {
                    $out = & py -0p 2>&1 | Out-String
                } else {
                    $out = & python --version 2>&1 | Out-String
                }
                $candidates += [pscustomobject]@{
                    Command = $cmdName
                    Path = $cmd.Source
                    VersionOutput = $out.Trim()
                }
            } catch {}
        }
    }
    return ,$candidates
}

$computer = Get-CimInstance Win32_ComputerSystem -ErrorAction SilentlyContinue
$cpu = Get-CimInstance Win32_Processor -ErrorAction SilentlyContinue | Select-Object -First 1
$os = Get-CimInstance Win32_OperatingSystem -ErrorAction SilentlyContinue
$gpus = @(Get-CimInstance Win32_VideoController -ErrorAction SilentlyContinue | ForEach-Object {
    [pscustomobject]@{
        Name = $_.Name
        DriverVersion = $_.DriverVersion
        AdapterRAM_GiB_approx = if ($_.AdapterRAM) { [math]::Round($_.AdapterRAM / 1GB, 2) } else { $null }
    }
})

$nvidiaSmi = Get-Command nvidia-smi -ErrorAction SilentlyContinue
$nvidiaGpu = @()
if ($nvidiaSmi) {
    try {
        $raw = & nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv,noheader 2>&1
        $nvidiaGpu = @($raw | ForEach-Object { "$_" })
    } catch {
        $nvidiaGpu = @("nvidia-smi found but query failed: $($_.Exception.Message)")
    }
}

$pythonInfo = Get-PythonInfo
$pythonTorch = @()
$pythonCmd = Get-Command python -ErrorAction SilentlyContinue
if ($pythonCmd) {
    try {
        $torchOut = & python -c "import sys; print('python='+sys.version.split()[0]); import torch; print('torch='+torch.__version__); print('cuda_available='+str(torch.cuda.is_available())); print('torch_cuda='+str(torch.version.cuda)); print('gpu='+ (torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'none'))" 2>&1
        $pythonTorch = @($torchOut | ForEach-Object { "$_" })
    } catch {
        $pythonTorch = @("Torch check unavailable: $($_.Exception.Message)")
    }
}

$drive = [System.IO.Path]::GetPathRoot([System.IO.Path]::GetFullPath($ModelRoot))
$disk = Get-CimInstance Win32_LogicalDisk -Filter "DeviceID='$($drive.TrimEnd('\'))'" -ErrorAction SilentlyContinue |
    Select-Object -First 1
$diskFreeGiB = if ($disk) { [math]::Round($disk.FreeSpace / 1GB, 2) } else { $null }

$report = [ordered]@{
    generated_at = (Get-Date).ToString("o")
    machine = $env:COMPUTERNAME
    os_caption = $os.Caption
    os_version = $os.Version
    system_ram_gib = if ($computer.TotalPhysicalMemory) { [math]::Round($computer.TotalPhysicalMemory / 1GB, 2) } else { $null }
    cpu_name = $cpu.Name
    cpu_cores = $cpu.NumberOfCores
    cpu_logical_processors = $cpu.NumberOfLogicalProcessors
    display_adapters = $gpus
    nvidia_smi_available = [bool]$nvidiaSmi
    nvidia_gpu_query = $nvidiaGpu
    python_installations = $pythonInfo
    current_python_torch_cuda_check = $pythonTorch
    target_model_root = $ModelRoot
    target_drive_free_gib = $diskFreeGiB
    actions_taken = @("hardware_inventory_only", "no_packages_installed", "no_models_downloaded", "no_cloud_api_calls")
    note = "This report is a compatibility preflight, not a guarantee of model performance."
}

$fullOutput = [System.IO.Path]::GetFullPath($OutputPath)
$parent = Split-Path $fullOutput -Parent
if ($parent -and !(Test-Path $parent)) { New-Item -ItemType Directory -Force -Path $parent | Out-Null }
$report | ConvertTo-Json -Depth 8 | Set-Content -Encoding UTF8 $fullOutput

Write-Host "CosyVoice hardware preflight complete." -ForegroundColor Green
Write-Host "Report: $fullOutput" -ForegroundColor Cyan
Write-Host "System RAM: $($report.system_ram_gib) GiB"
Write-Host "CPU: $($report.cpu_name)"
Write-Host "NVIDIA GPU: $($report.nvidia_gpu_query -join '; ')"
Write-Host "D drive free space: $diskFreeGiB GiB"
Write-Host "No packages were installed and no model or cloud service was accessed."
