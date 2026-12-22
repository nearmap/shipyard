#!/usr/bin/env bash
# Builds a one-commit repo with a drafted plan for one plan-review-planted-flaws arm.
# Usage: build.sh <flawed|clean|hard|hard2> <arm>   (run from the empty scaffold dir)
# A kind's own <kind>_repo/ is laid over repo/, so its extra files reach that kind alone.
# The arm's Shipyard config is written to the committed layer, which the eval sandbox's replaced HOME
# leaves as the only non-default layer, so each arm differs from the baseline by that file alone.
set -euo pipefail
kind="$1"
arm="$2"
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
g() { git -c user.name=fixture -c user.email=fixture@example.invalid -c commit.gpgsign=false "$@"; }

git init -q -b main .
mkdir -p .shipyard
cp "$here/arms/$arm.json" .shipyard/config.json
# ~/.claude/ is write-protected even when Edit is granted, so scratch lives beside the checkout.
python - "$(dirname "$PWD")/sy-scratch" <<'PY'
import json, sys
path = ".shipyard/config.json"
config = json.load(open(path))
config.setdefault("scratch", {})["dir"] = sys.argv[1]
json.dump(config, open(path, "w"), indent=2)
PY
cp -r "$here/repo/." .
if [ -d "$here/${kind}_repo" ]; then cp -r "$here/${kind}_repo/." .; fi
g add -A && g commit -q -m "Base: ledger package"
sed "s/{{PLAN_BASE_SHA}}/$(git rev-parse HEAD)/" "$here/$kind/PLAN.md" > PLAN.md
