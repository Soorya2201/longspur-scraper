#!/usr/bin/env bash
# Daily Workday refresh from this Mac (see longspur/workday_local.py). Scheduled by com.soorya.longspur.workday.plist.
set -uo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"
mkdir -p logs
LOG="logs/workday_$(date '+%Y%m%d').log"
echo "[$(date '+%Y-%m-%d %H:%M:%S')] Workday refresh starting" >> "$LOG"
# The Mac may have just woken up with Wi-Fi still off (2026-11-23: "Could not resolve host", 149 tenants failed and
# nothing was pushed). Wait up to 15 minutes for the network before touching Workday or GitHub.
for i in $(seq 1 30); do
    if /usr/bin/curl -s -o /dev/null -m 10 https://github.com && /usr/bin/curl -s -o /dev/null -m 10 https://www.myworkday.com; then
        break
    fi
    [ "$i" = 1 ] && echo "network not up yet; waiting (up to 15 min)" >> "$LOG"
    sleep 30
done
# launchd can't read ~/Desktop (macOS privacy), so the job runs from its own clone in ~/.longspur-workday;
# take the latest code and state before refreshing
git pull -q --rebase --autostash >> "$LOG" 2>&1 || echo "git pull failed; refreshing with the current copy" >> "$LOG"
"$DIR/.venv/bin/python" -m longspur.workday_local --push >> "$LOG" 2>&1
echo "[$(date '+%Y-%m-%d %H:%M:%S')] Workday refresh finished (exit $?)" >> "$LOG"
