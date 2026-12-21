# Idea Council - start backend (127.0.0.1:8001) and frontend (127.0.0.1:5173) on Windows.
# Run:  powershell -ExecutionPolicy Bypass -File .\start.ps1    (or double-click start.bat)
# Ctrl+C stops both. Add -NoBrowser to skip opening the browser.

param([switch]$NoBrowser)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

$uv = (Get-Command uv -ErrorAction SilentlyContinue).Source
if (-not $uv) {
    $candidate = Join-Path $env:USERPROFILE '.local\bin\uv.exe'
    if (Test-Path $candidate) { $uv = $candidate }
}
if (-not $uv) {
    Write-Host 'uv was not found. Install it: https://docs.astral.sh/uv/getting-started/installation/' -ForegroundColor Red
    exit 1
}
if (-not (Get-Command npm -ErrorAction SilentlyContinue)) {
    Write-Host 'npm was not found. Install Node.js 20+ from https://nodejs.org/' -ForegroundColor Red
    exit 1
}
if (-not (Test-Path (Join-Path $root '.env'))) {
    Write-Host 'Note: no .env file. Real runs need OPENROUTER_API_KEY=... in .env (demo mode works without it).' -ForegroundColor Yellow
}
if (-not (Test-Path (Join-Path $root 'frontend\node_modules'))) {
    Write-Host 'Installing frontend packages (first run)...'
    Push-Location (Join-Path $root 'frontend'); npm install; Pop-Location
}

Write-Host 'Starting Idea Council...'
$backend = Start-Process -FilePath $uv -ArgumentList 'run', 'python', '-m', 'backend.main' -WorkingDirectory $root -NoNewWindow -PassThru
$frontend = Start-Process -FilePath 'npm.cmd' -ArgumentList 'run', 'dev' -WorkingDirectory (Join-Path $root 'frontend') -NoNewWindow -PassThru

try {
    $ok = $false
    foreach ($i in 1..40) {
        Start-Sleep -Milliseconds 500
        try { Invoke-RestMethod 'http://127.0.0.1:8001/api/health' -TimeoutSec 2 | Out-Null; $ok = $true; break } catch {}
        if ($backend.HasExited) { break }
    }
    if (-not $ok) { Write-Host 'The backend did not start; see the messages above.' -ForegroundColor Red }
    else {
        Write-Host ''
        Write-Host 'Idea Council is running:  http://127.0.0.1:5173' -ForegroundColor Green
        Write-Host '  API: http://127.0.0.1:8001   (local only)   Ctrl+C stops both.'
        if (-not $NoBrowser) { Start-Process 'http://127.0.0.1:5173' }
    }
    while (-not $backend.HasExited -and -not $frontend.HasExited) { Start-Sleep -Seconds 1 }
}
finally {
    foreach ($p in @($backend, $frontend)) {
        if ($p -and -not $p.HasExited) { taskkill /PID $p.Id /T /F | Out-Null }
    }
    Write-Host 'Stopped.'
}
