#!/usr/bin/env bash
# Run one eval suite's cases on a machine whose Bash sandbox works.
# Usage: [EVAL_SETTINGS=<settings.json>] run_eval.sh <suite dir under evals/> <tag>...
# Exits with `claude plugin eval`'s own status, after writing the summary.
set -euo pipefail
[[ $# -gt 1 ]] || { echo "usage: $0 <suite> <tag>..." >&2; exit 2; }
root=$(cd "$(dirname "$0")/../.." && pwd)
cd "$root"
suite=evals/$1; shift
[[ -f $suite/_shared/gen_cases.py ]] || { echo "ABORT: $suite has no _shared/gen_cases.py" >&2; exit 2; }
python "$suite/_shared/gen_cases.py"
OUT=${EVAL_RESULTS:-$root/evals/results}/$(basename "$suite")-$(git rev-parse --short HEAD)-$(date -u +%Y%m%dT%H%M%SZ)
mkdir -p "$OUT/traces"

if [[ -n ${EVAL_SETTINGS:-} ]]; then
  # The claude alias's --settings does not reach this script, so the provider env (e.g. Bedrock) is exported here.
  exports=$(python - "$EVAL_SETTINGS" <<'PY'
import json, shlex, sys
for k, v in json.load(open(sys.argv[1]))["env"].items():
    print(f"export {k}={shlex.quote(str(v))}")
PY
)
  eval "$exports"
fi
# Under /tmp the eval's own denyWrite "//tmp" covers its sandbox dirs and every Bash call exits 1 on the cwd marker.
# The case sandbox denies reads under $HOME except PATH dirs and ignores user allowRead, so pixi's envs must be on PATH.
export PATH="$HOME/.pixi/envs:$PATH"
export TMPDIR="${CLAUDE_EVAL_TMP:-$HOME/.cache/claude-eval-tmp}"
mkdir -p "$TMPDIR"
# The launcher pins the first HOME it sees; a case's throwaway HOME pinned there fails the sy server in every later run.
mkdir -p .pixi && touch .pixi/config.toml
others=$(grep -vE "^[[:space:]]*[\"']?detached-environments[\"']?[[:space:]]*=" .pixi/config.toml || true)
cache=$HOME/.cache
[[ ${XDG_CACHE_HOME:-} != /* ]] || cache=$XDG_CACHE_HOME
printf 'detached-environments = "%s"\n%s\n' "$cache/shipyard/pixi-envs" "$others" > .pixi/config.toml
scripts/plugin_pixi.sh install --locked
{
  echo "== preflight"; claude --version; command -v pixi bwrap socat
  bwrap --ro-bind / / --dev /dev --unshare-pid --proc /proc true && echo "bwrap: ok" || echo "bwrap: FAILED"
} > "$OUT/preflight.txt" 2>&1
cat "$OUT/preflight.txt"
grep -q '^bwrap: ok$' "$OUT/preflight.txt" || { echo "ABORT: bwrap as Claude Code runs it fails; Bash would fail in every run" >&2; exit 1; }

flags=(--scaffold --ablation none --no-publish --trust-plugin --allow-real-servers --allow-tools 'mcp__plugin_sy_sy__*' Bash Grep Glob Write "Edit(/$TMPDIR/**)" --keep-temp)
claude plugin eval --eval-dir evals-preflight --tag preflight --runs 1 --model sonnet --threshold 0 --max-cost-usd 1 "${flags[@]}" \
  --json "$OUT/preflight.json" --output-dir "$OUT/preflight" . > "$OUT/preflight-eval.log" 2>&1 || true
python - "$OUT/preflight.json" <<'PY' || { echo "ABORT: preflight failed (reason above); see $OUT/preflight-eval.log" >&2; exit 1; }
import json, sys
run = json.load(open(sys.argv[1]))["cases"][0]["arms"]["with"][0]
if run["error"]:
    sys.exit(f"preflight run did not complete (auth, provider or harness, not the sandbox): {run['error'][:300]}")
results, servers = [], {}
for line in open(run["tracePath"]):
    row = json.loads(line)
    if row.get("subtype") == "init":
        servers = {s["name"]: s["status"] for s in row.get("mcp_servers", [])}
    for b in (row.get("message") or {}).get("content") or []:
        if isinstance(b, dict) and b.get("type") == "tool_result":
            results.append(b)
text = json.dumps(results)
if not results or any(b.get("is_error") for b in results) or "tmp-ok" not in text or "Python 3" not in text:
    sys.exit(f"sandboxed Bash cannot run python or write its temp dir: {text[:500]}")
if servers.get("plugin:sy:sy") != "connected":
    sys.exit(f"the sy MCP server did not connect: {servers}")
print("sandboxed bash and sy server: ok")
PY

# The eval loads only the plugin under test, so each _shared/skills/<name>.md ships inside it as sy:<name>.
staged=()
trap 'for d in "${staged[@]}"; do rm -rf "$root/$d"; done' EXIT
for f in "$suite"/_shared/skills/*.md; do
  [[ -e $f ]] || continue
  d=skills/$(basename "$f" .md)
  [[ ! -e $d ]] || { echo "ABORT: $d already exists" >&2; exit 1; }
  staged+=("$d") && mkdir -p "$d" && cp "$f" "$d/SKILL.md"
done

rc=0
claude plugin eval --tag "$@" --runs "${EVAL_RUNS:-1}" -j 4 --max-cost-usd "${EVAL_MAX_COST:-45}" --judge-model "${EVAL_JUDGE_MODEL:-sonnet}" "${flags[@]}" \
  --json "$OUT/result.json" --output-dir "$OUT/run" . > "$OUT/eval.log" 2>&1 || rc=$?
echo "exit=$rc" | tee -a "$OUT/eval.log"
PYTHONPATH="$root" python evals/_harness/collect.py "$OUT"
python evals/_harness/summarize.py "$OUT"
echo "Results: $OUT"
exit "$rc"
