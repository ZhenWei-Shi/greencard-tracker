#!/usr/bin/env bash
# scripts/run_scraper.sh
# cron: 0 * * * * /usr/bin/bash /absolute/path/to/scripts/run_scraper.sh
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

mkdir -p logs
exec >>logs/scraper.log 2>&1

exec 9>logs/scraper.lock
if ! flock -n 9; then
    echo "[$(date -u +%Y-%m-%dT%H:%M:%SZ)] another run holds the lock; skipping"
    exit 0
fi

if [ -f .env ]; then
    set -a
    # shellcheck disable=SC1091
    . ./.env
    set +a
fi

echo "[$(date -u +%Y-%m-%dT%H:%M:%SZ)] scraper start"
rc=0
venv/bin/python -u scraper/scraper.py --history 3 "$@" 9>&- || rc=$?
echo "[$(date -u +%Y-%m-%dT%H:%M:%SZ)] scraper end, exit code ${rc}"
exit "$rc"
