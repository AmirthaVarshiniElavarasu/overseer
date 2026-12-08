#!/bin/bash
# Restore the demo's starting state and (re)start the demo server.
#   bash demo/overseer-tour/reset.sh [snapshot]     # default snapshot: base
#   DEMO_PORT=7791 bash demo/overseer-tour/reset.sh  # a second server, own state
#   bash demo/overseer-tour/reset.sh --stop          # stop the server and its jobs
set -e
cd "$(dirname "$0")/../.."
D=demo/overseer-tour
PORT="${DEMO_PORT:-7790}"
STATE="$D/state-$PORT"

# the server and the jobs it starts share one process group
PGID="$(cat "$STATE/server.pgid" 2>/dev/null || true)"
if [ -n "$PGID" ] && ps -p "$PGID" -o args= 2>/dev/null | grep -q "overseer.webapp --port $PORT"; then
    kill -- "-$PGID" 2>/dev/null || true
    sleep 1
fi
[ "$1" = "--stop" ] && exit 0

rm -rf "$STATE"
if [ -d "$D/fixtures/${1:-base}" ]; then
    cp -r "$D/fixtures/${1:-base}" "$STATE"
    rm -f "$STATE/server.pgid" "$STATE/server.log" "$STATE"/*.lock
else
    mkdir -p "$STATE"
fi

export OVERSEER_DB="$PWD/$STATE/overseer.db"
export OVERSEER_MAILBOX="$PWD/$STATE/mailbox.db"
export OVERSEER_CHROMA="$PWD/$STATE/chroma"
export OVERSEER_APP_PASSWORD="unused-in-user-mode"
# the demo only ever writes to the simulated inbox
unset OVERSEER_SMTP_HOST OVERSEER_SMTP_USER OVERSEER_SMTP_PASS

setsid nohup .venv/bin/python -m overseer.webapp --port "$PORT" > "$STATE/server.log" 2>&1 &
echo $! > "$STATE/server.pgid"
for _ in $(seq 1 60); do
    curl -s -o /dev/null "http://127.0.0.1:$PORT/" && exit 0
    sleep 0.5
done
echo "demo server did not start; see $STATE/server.log" >&2
exit 1
