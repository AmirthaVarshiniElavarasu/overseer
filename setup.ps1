# Overseer — Windows setup script (PowerShell)
# Run once: .\setup.ps1
# Requires: Python 3.10+, Git, Ollama installed from https://ollama.com/download/windows

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

Write-Host "=== Overseer Setup (Windows) ===" -ForegroundColor Cyan

# 1. Check Ollama
if (-not (Get-Command ollama -ErrorAction SilentlyContinue)) {
    Write-Host ""
    Write-Host "Ollama is not installed." -ForegroundColor Yellow
    Write-Host "Download and run the installer from: https://ollama.com/download/windows"
    Write-Host "Then re-run this script."
    exit 1
} else {
    Write-Host "ollama found: $(ollama --version)"
}

# 2. Pull models
Write-Host "Pulling planner model: qwen2.5:14b (this takes ~10 mins first time)..."
ollama pull qwen2.5:14b

Write-Host "Pulling specialist model: gemma4:e4b..."
ollama pull gemma4:e4b

Write-Host "Pulling embedding model: nomic-embed-text..."
ollama pull nomic-embed-text

# 3. Install Python deps
Write-Host "Creating virtual environment..."
python -m venv .venv

Write-Host "Installing Python dependencies..."
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\pip.exe install -r requirements.txt

# 4. Init database
Write-Host "Initialising overseer.db..."
.\.venv\Scripts\python.exe -m overseer.db

# 5. Quick tests
Write-Host "Running tests (includes the kill-resume gate)..."
.\.venv\Scripts\pytest.exe -v
.\.venv\Scripts\python.exe -m overseer.check_ollama

Write-Host ""
Write-Host "=== Setup complete ===" -ForegroundColor Green
Write-Host "Activate the env:  .\.venv\Scripts\Activate.ps1"
Write-Host "Run demo:          `$env:OVERSEER_DEMO='1'; python -m overseer.main --seed 42"
