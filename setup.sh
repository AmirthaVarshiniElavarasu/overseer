#!/bin/bash
# Overseer — Day 1 setup script
# Run once: bash setup.sh

set -e

echo "=== Overseer Setup ==="

# 1. Install ollama
if ! command -v ollama &> /dev/null; then
    echo "Installing ollama..."
    curl -fsSL https://ollama.com/install.sh | sh
else
    echo "ollama already installed"
fi

# 2. Pull models
echo "Pulling planner model: qwen2.5:14b (this takes ~10 mins first time)..."
ollama pull qwen2.5:14b

echo "Pulling specialist model: gemma4:e4b..."
ollama pull gemma4:e4b

echo "Pulling embedding model: nomic-embed-text..."
ollama pull nomic-embed-text

# 3. Install Python deps
echo "Installing Python dependencies..."
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# 4. Init database
echo "Initialising overseer.db..."
python -m overseer.db

# 5. Quick tests
echo "Running tests (includes the kill-resume gate)..."
pytest -v
python -m overseer.check_ollama

echo ""
echo "=== Setup complete ==="
echo "Activate the env:  source .venv/bin/activate"
echo "Run demo:          OVERSEER_DEMO=1 python -m overseer.main --seed 42"
