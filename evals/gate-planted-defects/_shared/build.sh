#!/usr/bin/env bash
# Builds a frozen two-commit repo for one gate-planted-defects arm.
# Usage: build.sh <defects|clean|hard|hard2|deep> <arm>   (run from the empty scaffold dir)
# The arm's Shipyard config is written to the committed layer, which the eval sandbox's replaced HOME
# leaves as the only non-default layer, so each arm differs from the baseline by that file alone.
set -euo pipefail
kind="$1"
arm="$2"
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
g() { git -c user.name=fixture -c user.email=fixture@example.invalid -c commit.gpgsign=false "$@"; }

git init -q -b main .
mkdir -p .shipyard ledger docs tests
cp "$here/arms/$arm.json" .shipyard/config.json
# ~/.claude/ is write-protected even when Edit is granted, so the gate's scratch lives beside the checkout.
python - "$(dirname "$PWD")/sy-scratch" <<'PY'
import json, sys
path = ".shipyard/config.json"
config = json.load(open(path))
config.setdefault("scratch", {})["dir"] = sys.argv[1]
json.dump(config, open(path, "w"), indent=2)
PY
cp -r "$here/$kind/base/." .
g add -A && g commit -q -m "Base: ledger package"
cp -r "$here/$kind/head/." .
g add -A && g commit -q -m "$(cat "$here/$kind/message.txt")"
git diff HEAD~1 HEAD > CHANGE.diff
printf "REVIEW_BASE_SHA=%s\nREVIEWED_SHA=%s\nPURPOSE=%s\n" "$(git rev-parse HEAD~1)" "$(git rev-parse HEAD)" "$(git log -1 --format=%s)" > SHAS.txt
