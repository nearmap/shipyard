"""Measure the context a fresh headless session starts with when this checkout is the loaded Shipyard plugin.

Each probe runs `claude -p` once in `--repo` and records the first assistant message's input plus cache-read
plus cache-creation tokens. The checkout is loaded with `--plugin-dir` and the installed `sy` disabled;
`--compare-installed` also runs each probe against the installed plugin, for information only. The count
depends on the repo's own CLAUDE.md and memory, so the baseline names the repo it was taken in and is only
compared in that repo. Exits 1 when a probe exceeds `scripts/context_baseline.json` by more than 5%;
`--update` rewrites the baseline from this run instead.
"""

import argparse
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent
BASELINE = ROOT / "scripts" / "context_baseline.json"
TOLERANCE = 0.05
PROBES = {"reply_ok": "reply ok", "ship_probe": "/sy:ship PROBE-0"}
NO_INSTALLED_SY = '{"enabledPlugins":{"sy@shipyard":false}}'


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--repo", type=Path, default=ROOT, help="git checkout to run the sessions in")
    parser.add_argument("--compare-installed", action="store_true", help="also measure the installed plugin")
    parser.add_argument("--update", action="store_true", help="rewrite the baseline from this run")
    args = parser.parse_args()
    repo = _repo_name(args.repo)
    branch = {name: first_context(args.repo, prompt, ROOT) for name, prompt in PROBES.items()}
    installed = (
        {name: first_context(args.repo, prompt) for name, prompt in PROBES.items()} if args.compare_installed else {}
    )
    if args.update:
        BASELINE.write_text(json.dumps({"repo": repo, "probes": branch}, indent=2) + "\n", encoding="utf-8")
    base = json.loads(BASELINE.read_text(encoding="utf-8"))
    if base["repo"] != repo:
        sys.exit(f"baseline was taken in repo {base['repo']!r}, not {repo!r}; rerun there or pass --update")
    failed = False
    print(f"{'probe':12} {'branch':>8} {'baseline':>9} {'change':>8}" + (f" {'installed':>10}" if installed else ""))
    for name, tokens in branch.items():
        was = base["probes"][name]
        change = tokens / was - 1
        failed |= change > TOLERANCE
        extra = f" {installed[name]:10d}" if installed else ""
        print(f"{name:12} {tokens:8d} {was:9d} {change:+8.1%}{extra}")
    if failed:
        print(f"first-turn context grew more than {TOLERANCE:.0%} past {BASELINE.relative_to(ROOT)}", file=sys.stderr)
    return int(failed)


def first_context(repo: Path, prompt: str, plugin_dir: Path | None = None) -> int:
    """Tokens in the first assistant turn of one headless session; with `plugin_dir`, that checkout replaces sy."""
    cmd = ["claude", "-p", prompt, "--output-format", "stream-json", "--verbose", "--max-turns", "1"]
    cmd += ["--allowedTools", "Read"]
    if plugin_dir is not None:
        cmd += ["--settings", NO_INSTALLED_SY, "--plugin-dir", str(plugin_dir)]
    run = subprocess.run(cmd, cwd=repo, capture_output=True, text=True)
    events = [json.loads(line) for line in run.stdout.splitlines() if line.strip()]
    # A one-turn cap ends a session that wanted a tool call with exit 1; the first turn is still measured.
    result = next((e for e in events if e.get("type") == "result"), None)
    assert result and result["subtype"] in ("success", "error_max_turns"), f"{prompt!r} failed: {run.stderr[-500:]}"
    init = next(e for e in events if e.get("type") == "system" and e.get("subtype") == "init")
    sy = [p for p in init.get("plugins", []) if p.get("name") == "sy"]
    assert len(sy) == 1, f"expected one sy plugin loaded, got {sy}"
    if plugin_dir is not None:
        assert Path(sy[0]["path"]).resolve() == plugin_dir.resolve(), (
            f"sy loaded from {sy[0]['path']}, not {plugin_dir}"
        )
    usage = next(e["message"]["usage"] for e in events if e.get("type") == "assistant")
    return usage["input_tokens"] + usage["cache_read_input_tokens"] + usage["cache_creation_input_tokens"]


def _repo_name(repo: Path) -> str:
    url = subprocess.run(
        ["git", "remote", "get-url", "origin"], cwd=repo, capture_output=True, text=True, check=True
    ).stdout.strip()
    return url.rstrip("/").removesuffix(".git").rsplit("/", 1)[-1].rsplit(":", 1)[-1]


if __name__ == "__main__":
    sys.exit(main())
