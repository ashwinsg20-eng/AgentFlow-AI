# Starts AgentFlow AI: backend (FastAPI, :8788) and frontend (Vite preview, :5176).
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot

$os = Get-CimInstance Win32_OperatingSystem
$freeMb = [int]($os.FreePhysicalMemory / 1KB)
Write-Host "Free RAM: $freeMb MB"
if ($freeMb -lt 1500) { Write-Warning "Low free RAM ($freeMb MB). Local model runs may be slow or refused (< 1000 MB)." }

try { Invoke-RestMethod http://127.0.0.1:11434/api/version | Out-Null; Write-Host "Ollama: online" }
catch { Write-Warning "Ollama is not reachable on :11434. Start Ollama before running tasks." }

foreach ($port in 8788, 5176) {
  if (Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue) {
    Write-Warning "Port $port is already in use."
  }
}

Start-Process -WindowStyle Minimized -WorkingDirectory "$root\backend" "$root\backend\.venv\Scripts\python.exe" `
  -ArgumentList '-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', '8788'
Push-Location "$root\frontend"
npm run build | Out-Null   # ~1 s; keeps dist in step with the source
Pop-Location
Start-Process -WindowStyle Minimized -WorkingDirectory "$root\frontend" "npm.cmd" -ArgumentList 'run', 'preview'
Write-Host "AgentFlow AI: http://127.0.0.1:5176"
