#!/usr/bin/env bash
# Start (or restart) the three confirmation-run services in the background.
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p logs
for role in board lingo web; do
  pkill -f "servers.py $role" 2>/dev/null || true
  nohup ../.venv/bin/python servers.py "$role" > "logs/$role.log" 2>&1 &
done
sleep 5
for port in 8101 8102 8103; do
  curl -s -o /dev/null -w "127.0.0.1:$port -> %{http_code}\n" "http://127.0.0.1:$port/" || echo "127.0.0.1:$port -> down"
done
