# Overseer — single-command launcher (Windows PowerShell)
# Usage: .\run.ps1 [-Port 7788] [-Live]
#
# Requires: Python 3.10+, Ollama installed from https://ollama.com/download/windows
# First time: run .\setup.ps1 once, then use .\run.ps1 every day.

param(
    [int]$Port = 0,       # 0 = use .env value or default 7788
    [switch]$Live         # pass --live to use real LLM calls instead of demo cache
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $ScriptDir

# ── 1. Load .env if present ──────────────────────────────────────────────────
$EnvFile = Join-Path $ScriptDir ".env"
$EnvPort = 7788
if (Test-Path $EnvFile) {
    Get-Content $EnvFile | ForEach-Object {
        $line = $_.Trim()
        if ($line -and -not $line.StartsWith("#")) {
            $parts = $line -split "=", 2
            if ($parts.Count -eq 2) {
                $key   = $parts[0].Trim()
                $value = $parts[1].Trim().Trim('"').Trim("'")
                [System.Environment]::SetEnvironmentVariable($key, $value, "Process")
                if ($key -eq "OVERSEER_PORT") { $EnvPort = [int]$value }
            }
        }
    }
    Write-Host "Loaded .env" -ForegroundColor DarkGray
} else {
    Write-Host "No .env found — using defaults. Copy .env.example to .env to configure." -ForegroundColor Yellow
}

# CLI --port overrides .env which overrides default
if ($Port -eq 0) { $Port = $EnvPort }

# ── 2. Check virtualenv ───────────────────────────────────────────────────────
$Activate = Join-Path $ScriptDir ".venv\Scripts\Activate.ps1"
if (-not (Test-Path $Activate)) {
    Write-Host "ERROR: .venv not found — run .\setup.ps1 first" -ForegroundColor Red
    exit 1
}
& $Activate

# ── 3. Start Ollama if not already running ────────────────────────────────────
$ollamaUp = $false
try {
    $resp = Invoke-WebRequest -Uri "http://127.0.0.1:11434/api/tags" -UseBasicParsing -TimeoutSec 2 -ErrorAction Stop
    $ollamaUp = ($resp.StatusCode -eq 200)
} catch {}

if ($ollamaUp) {
    Write-Host "Ollama already running." -ForegroundColor Green
} else {
    Write-Host "Starting Ollama..." -ForegroundColor Cyan
    Start-Process -FilePath "ollama" -ArgumentList "serve" -WindowStyle Hidden
    $ready = $false
    for ($i = 1; $i -le 20; $i++) {
        Start-Sleep -Seconds 1
        try {
            $r = Invoke-WebRequest -Uri "http://127.0.0.1:11434/api/tags" -UseBasicParsing -TimeoutSec 2 -ErrorAction Stop
            if ($r.StatusCode -eq 200) { $ready = $true; break }
        } catch {}
    }
    if ($ready) {
        Write-Host "Ollama ready." -ForegroundColor Green
    } else {
        Write-Host "WARNING: Ollama did not start in 20 s — LLM calls may fail." -ForegroundColor Yellow
    }
}

# ── 4. Init database (idempotent) ─────────────────────────────────────────────
python -m overseer.db

# ── 5. Report SMTP status ─────────────────────────────────────────────────────
$smtpHost = [System.Environment]::GetEnvironmentVariable("OVERSEER_SMTP_HOST")
$smtpUser = [System.Environment]::GetEnvironmentVariable("OVERSEER_SMTP_USER")
$smtpPass = [System.Environment]::GetEnvironmentVariable("OVERSEER_SMTP_PASS")
$smtpPort = [System.Environment]::GetEnvironmentVariable("OVERSEER_SMTP_PORT")
if (-not $smtpPort) { $smtpPort = "587" }

if ($smtpHost -and $smtpUser -and $smtpPass) {
    Write-Host "Mail    -> ${smtpHost}:${smtpPort} as ${smtpUser}" -ForegroundColor Cyan
} else {
    Write-Host "Mail    -> simulated inbox only (set OVERSEER_SMTP_* in .env to send real email)" -ForegroundColor DarkGray
}

# ── 6. Launch web app ─────────────────────────────────────────────────────────
Write-Host ""
Write-Host "Open      http://127.0.0.1:$Port" -ForegroundColor Green
Write-Host "Accounts  admin/admin123  manager/manager123  junior/junior123" -ForegroundColor DarkGray
Write-Host ""

$args_list = @("--port", "$Port")
if ($Live) { $args_list += "--live" }

python -m overseer.webapp @args_list
