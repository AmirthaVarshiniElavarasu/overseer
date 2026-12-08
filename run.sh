#!/bin/bash
# Overseer — single-command launcher
# Usage: bash run.sh [--port 7788] [--live]

set -e
cd "$(dirname "$0")"

# ── 1. Load .env if present ──────────────────────────────────────────────────
if [ -f .env ]; then
    set -a
    # shellcheck disable=SC1091
    source .env
    set +a
fi

PORT="${OVERSEER_PORT:-7788}"

# Parse CLI overrides (--port and --live pass through to webapp)
EXTRA_ARGS=()
while [[ $# -gt 0 ]]; do
    case "$1" in
        --port) PORT="$2"; shift 2 ;;
        --live) EXTRA_ARGS+=("--live"); shift ;;
        *) echo "Unknown argument: $1"; exit 1 ;;
    esac
done

# ── 2. Activate virtualenv ───────────────────────────────────────────────────
if [ -f .venv/bin/activate ]; then
    # shellcheck disable=SC1091
    source .venv/bin/activate
else
    echo "ERROR: .venv not found — run bash setup.sh first"
    exit 1
fi

# ── 3. Start Ollama if not already running ───────────────────────────────────
if ! curl -sf http://127.0.0.1:11434/api/tags >/dev/null 2>&1; then
    echo "Starting Ollama..."
    ollama serve &>/tmp/ollama.log &
    OLLAMA_PID=$!
    # Wait up to 15 s for Ollama to become ready
    for i in $(seq 1 15); do
        sleep 1
        if curl -sf http://127.0.0.1:11434/api/tags >/dev/null 2>&1; then
            echo "Ollama ready."
            break
        fi
        if [ "$i" -eq 15 ]; then
            echo "WARNING: Ollama did not start in 15 s — LLM calls may fail."
        fi
    done
else
    echo "Ollama already running."
fi

# ── 4. Init database (idempotent) ─────────────────────────────────────────────
python -m overseer.db

# ── 5. Report SMTP status ────────────────────────────────────────────────────
if [ -n "$OVERSEER_SMTP_HOST" ] && [ -n "$OVERSEER_SMTP_USER" ] && [ -n "$OVERSEER_SMTP_PASS" ]; then
    echo "Mail    → ${OVERSEER_SMTP_HOST}:${OVERSEER_SMTP_PORT:-587} as ${OVERSEER_SMTP_USER}"
else
    echo "Mail    → simulated inbox only (set OVERSEER_SMTP_* in .env to send real email)"
fi

# ── 6. Launch web app ────────────────────────────────────────────────────────
echo "Open      http://127.0.0.1:${PORT}"
echo "Accounts  admin/admin123  manager/manager123  junior/junior123"
echo ""
exec python -m overseer.webapp --port "$PORT" "${EXTRA_ARGS[@]}"
