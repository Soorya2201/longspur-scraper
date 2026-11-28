#!/bin/bash
# Backup for the hourly GitHub schedule, which GitHub delays or skips at busy times (and on new repos).
# Run hourly by launchd (com.soorya.longspur.scanwatchdog): if no scan started in the last 75 minutes and none
# is queued or running, start one. It only asks GitHub to run the workflow; the scan itself runs on GitHub.
set -uo pipefail
export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
REPO="Soorya2201/longspur-scraper"
LOG="$HOME/Library/Logs/longspur-scan-watchdog.log"
now() { date '+%Y-%m-%d %H:%M:%S'; }

latest=$(gh run list -R "$REPO" --workflow scan.yml -L 1 --json createdAt,status -q '.[0] | "\(.createdAt) \(.status)"' 2>>"$LOG") \
    || { echo "[$(now)] could not reach GitHub; trying next hour" >> "$LOG"; exit 0; }
created=${latest%% *}; status=${latest##* }
age_min=$(( ( $(date -u +%s) - $(date -ju -f '%Y-%m-%dT%H:%M:%SZ' "$created" +%s) ) / 60 ))
if [ "$status" != "completed" ] || [ "$age_min" -lt 75 ]; then
    echo "[$(now)] last scan $age_min min ago ($status); nothing to do" >> "$LOG"
    exit 0
fi
gh workflow run scan.yml -R "$REPO" >> "$LOG" 2>&1 \
    && echo "[$(now)] last scan was $age_min min ago; started one" >> "$LOG" \
    || echo "[$(now)] starting a scan failed" >> "$LOG"
