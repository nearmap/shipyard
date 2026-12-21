#!/usr/bin/env bash
# Token-free waiter for one worker-account attempt, run in the background by the session that called
# `worker_launch`; `worker_result` reads the outcome, so the exit code only says why the wait ended.
#
#   worker_wait.sh <run dir> <attempt> <pid> <timeout seconds>
#   worker_wait.sh self-test
#
# Exit codes: 0 = exit.<attempt> exists; 1 = the pid is gone or a zombie; 2 = timed out; 64 = usage error.
set -euo pipefail

INTERVAL=2

main() {
    case "${1:-}" in
        self-test) self_test ;;
        *) (( $# == 4 )) || { usage >&2; return 64; }; wait_for "$@" ;;
    esac
}

usage() {
    echo "usage: worker_wait.sh <run dir> <attempt> <pid> <timeout seconds> | self-test"
}

wait_for() {
    local run="$1" attempt="$2" pid="$3" timeout="$4" started=$SECONDS state
    [[ "$attempt" =~ ^[0-9]+$ && "$pid" =~ ^[0-9]+$ && "$timeout" =~ ^[0-9]+$ ]] || { usage >&2; return 64; }
    while true; do
        [[ -e "$run/exit.$attempt" ]] && return 0
        state="$(ps -p "$pid" -o stat= 2>/dev/null)" || state=""
        if [[ -z "$state" || "$state" == *Z* ]]; then
            # The wrapper writes the exit file just before it exits, so look once more.
            [[ -e "$run/exit.$attempt" ]] && return 0
            return 1
        fi
        (( SECONDS - started >= timeout )) && return 2
        sleep "$INTERVAL"
    done
}

self_test() {
    local tmp gone rc
    tmp="$(mktemp -d)"
    touch "$tmp/exit.1"
    rc=0; wait_for "$tmp" 1 $$ 60 || rc=$?
    _assert "exit file present" "$rc" 0
    bash -c 'exit 0' & gone=$!; wait "$gone"
    rc=0; wait_for "$tmp" 2 "$gone" 60 || rc=$?
    _assert "process gone" "$rc" 1
    rc=0; wait_for "$tmp" 2 $$ 0 || rc=$?
    _assert "timeout" "$rc" 2
    (sleep 1; touch "$tmp/exit.3") &
    rc=0; wait_for "$tmp" 3 $$ 60 || rc=$?
    _assert "exit file appears" "$rc" 0
    rc=0; main 1 2 2>/dev/null || rc=$?
    _assert "usage error" "$rc" 64
    rm -rf "$tmp"
}

_assert() {
    [[ "$2" == "$3" ]] || { echo "worker_wait.sh self-test: $1: got $2, want $3" >&2; exit 1; }
}

main "$@"
