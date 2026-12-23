#!/usr/bin/env bash
# Token-free stall watch for a long background job: launch it with run_in_background beside the job, and it
# exits when the job's progress file stops changing, so a stuck job wakes the session instead of idling to
# its own end. It never stops the job: deciding what to do with a stall is the caller's.
#
# Usage: stall_watch.sh <progress-file> <stall-seconds> <job-pid>
# Exit codes: 0 = the job ended (its own notification carries the result); 3 = stalled: the progress file
# did not change for <stall-seconds> while the job ran; 64 = usage error.
set -euo pipefail

if [[ $# -ne 3 || ! "$2" =~ ^[1-9][0-9]*$ || ! "$3" =~ ^[1-9][0-9]*$ ]]; then
    echo "usage: stall_watch.sh <progress-file> <stall-seconds> <job-pid>" >&2
    exit 64
fi
progress=$1 stall=$2 pid=$3
step=$(( stall / 4 > 60 ? 60 : (stall / 4 < 1 ? 1 : stall / 4) ))
last_change=$(date +%s)
last_seen=""

fingerprint() {
    stat -c %Y:%s "$progress" 2>/dev/null || stat -f %m:%z "$progress" 2>/dev/null || echo missing
}

# `ps` first: `kill -0` also fails on another user's live job, and still answers for a zombie.
running() {
    local state
    state=$(ps -p "$pid" -o stat= 2>/dev/null) || state=""
    [[ "$state" != *Z* ]] && { [[ -n "$state" ]] || kill -0 "$pid" 2>/dev/null; }
}

while running; do
    seen=$(fingerprint)
    now=$(date +%s)
    if [[ "$seen" != "$last_seen" ]]; then
        last_seen=$seen last_change=$now
    elif (( now - last_change >= stall )); then
        echo "stalled: $progress unchanged for $(( now - last_change ))s while pid $pid runs"
        [[ -f "$progress" ]] && echo "last progress: $(tail -c 400 "$progress")"
        exit 3
    fi
    sleep "$step"
done
echo "job $pid ended"
