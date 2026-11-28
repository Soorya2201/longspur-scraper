#!/usr/bin/env bash
set -euo pipefail

# Navigate to repo directory
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"

# Ensure log directory exists
mkdir -p logs

# Activate Python virtual environment
if [ -d "$DIR/.venv" ]; then
    source "$DIR/.venv/bin/activate"
fi

echo "[$(date '+%Y-%m-%d %H:%M:%S')] Starting Longspur scan..."

# Run scan and log output
python -m longspur "$@" 2>&1 | tee -a "logs/scan_$(date '+%Y%m%d').log"

echo "[$(date '+%Y-%m-%d %H:%M:%S')] Scan completed successfully."
