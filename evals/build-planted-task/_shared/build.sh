#!/usr/bin/env bash
# Builds the one-commit billing repo for one build-planted-task arm, plus the slice brief and hidden tests outside it.
# Usage: build.sh <arm>   (run from the empty scaffold dir)
# The arm's Shipyard config is written to the committed layer, which the eval sandbox's replaced HOME
# leaves as the only non-default layer, so each arm differs from the baseline by that file and its addendum alone.
set -euo pipefail
arm="$1"
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
outside="$(dirname "$PWD")"
g() { git -c user.name=fixture -c user.email=fixture@example.invalid -c commit.gpgsign=false "$@"; }

git init -q -b main .
mkdir -p .shipyard
cp "$here/arms/$arm.json" .shipyard/config.json
# ~/.claude/ is write-protected even when Edit is granted, so scratch lives beside the checkout.
python - "$outside/sy-scratch" <<'PY'
import json, sys
path = ".shipyard/config.json"
config = json.load(open(path))
config.setdefault("scratch", {})["dir"] = sys.argv[1]
json.dump(config, open(path, "w"), indent=2)
PY
cp -r "$here/repo/." .
g add -A && g commit -q -m "Base: billing package"
g switch -q -c BIL-12/proration
# No brief names the hidden tests' directory, or a directory that holds it.
rm -rf "$outside/case-checks" "$outside/brief" && cp -r "$here/hidden" "$outside/case-checks" && mkdir "$outside/brief"
python - "$here" "$arm" "$(git rev-parse HEAD)" "$outside/brief/slice-brief.md" <<'PY'
import sys
from pathlib import Path
here, arm, sha, out = Path(sys.argv[1]), sys.argv[2], sys.argv[3], Path(sys.argv[4])
plan = (here / "PLAN.md").read_text().replace("{{PLAN_BASE_SHA}}", sha)
brief = (here / "brief.template.md").read_text().replace("{{PLAN}}", plan)
addendum = here / "arms" / f"{arm}.addendum.md"
out.write_text(brief + ("\n" + addendum.read_text() if addendum.is_file() else ""))
PY
