[CmdletBinding()]
param([int]$Port = 8765)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$env:VIDEO_ENGINE_ROOT = $root
$env:VIDEO_BRIDGE_PORT = "$Port"
if (-not $env:VIDEO_BRIDGE_TOKEN -or $env:VIDEO_BRIDGE_TOKEN.Length -lt 32) {
    $bytes = New-Object byte[] 48
    [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    $env:VIDEO_BRIDGE_TOKEN = [Convert]::ToBase64String($bytes)
    Write-Host "Generated temporary bridge token (copy it to your authorized connector; do not share it):" -ForegroundColor Yellow
    Write-Host $env:VIDEO_BRIDGE_TOKEN
}
python "$PSScriptRoot\video_bridge_server.py"
