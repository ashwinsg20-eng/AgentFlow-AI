# Installs a standalone Qdrant binary for AgentFlow AI (no dependency on any other project).
# Usage: .\scripts\install_qdrant.ps1 [-Version 1.20.4] [-Dest <folder>]
# The backend reads the binary path from AGENTFLOW_QDRANT_BIN (default: backend\vendor\qdrant\qdrant.exe).
param(
  [string]$Version = "1.20.4",
  [string]$Dest = (Join-Path $PSScriptRoot "..\backend\vendor\qdrant")
)
$ErrorActionPreference = "Stop"
$Dest = [IO.Path]::GetFullPath($Dest)
$exe = Join-Path $Dest "qdrant.exe"
if (Test-Path $exe) {
  $have = (& $exe --version) -replace '^qdrant\s+', ''
  if ($have -eq $Version) { Write-Host "Qdrant $Version already installed at $exe"; exit 0 }
}
$freeGB = (Get-PSDrive ([IO.Path]::GetPathRoot($Dest).Substring(0,1))).Free / 1GB
if ($freeGB -lt 1) { throw "Not enough disk space ($([math]::Round($freeGB,1)) GB free)" }

$url = "https://github.com/qdrant/qdrant/releases/download/v$Version/qdrant-x86_64-pc-windows-msvc.zip"
$tmp = Join-Path ([IO.Path]::GetTempPath()) ("qdrant-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Force $tmp | Out-Null
try {
  $zip = Join-Path $tmp "qdrant.zip"
  Write-Host "Downloading $url"
  [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
  Invoke-WebRequest -UseBasicParsing $url -OutFile $zip
  Write-Host ("SHA256 " + (Get-FileHash $zip -Algorithm SHA256).Hash)
  Expand-Archive $zip -DestinationPath (Join-Path $tmp "x") -Force
  $found = Get-ChildItem (Join-Path $tmp "x") -Recurse -Filter qdrant.exe | Select-Object -First 1
  if (-not $found) { throw "qdrant.exe not found in archive" }
  New-Item -ItemType Directory -Force $Dest | Out-Null
  Copy-Item $found.FullName $exe -Force
  Write-Host ("Installed: " + (& $exe --version) + " -> $exe")
} finally {
  Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
}
