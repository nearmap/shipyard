"""Print the context a fresh headless session starts with when this checkout is the loaded Shipyard plugin.

Each probe runs `claude -p` once in `--repo` and prints the first assistant message's input plus cache-read
plus cache-creation tokens. The checkout is loaded with `--plugin-dir` and the installed `sy` disabled;
`--compare-installed` also prints each probe against the installed plugin. The count includes the caller's
CLAUDE.md files, memory, other enabled plugins and MCP servers, so compare only runs from one machine and setup.
It prints and never compares or fails.
"""

import argparse
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent
PROBES = {"reply_ok": "reply ok", "ship_probe": "/sy:ship PROBE-0"}
NO_INSTALLED_SY = '{"enabledPlugins":{"sy@shipyard":false}}'


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--repo", type=Path, default=ROOT, help="git checkout to run the sessions in")
    parser.add_argument("--compare-installed", action="store_true", help="also measure the installed plugin")
    args = parser.parse_args()
    branch = {name: first_context(args.repo, prompt, ROOT) for name, prompt in PROBES.items()}
    installed = (
        {name: first_context(args.repo, prompt) for name, prompt in PROBES.items()} if args.compare_installed else {}
    )
    print(f"{'probe':12} {'branch':>8}" + (f" {'installed':>10}" if installed else ""))
    for name, tokens in branch.items():
        extra = f" {installed[name]:10d}" if installed else ""
        print(f"{name:12} {tokens:8d}{extra}")
    return 0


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
    assert result and (
        result["subtype"] == "error_max_turns" or (result["subtype"] == "success" and not result["is_error"])
    ), f"{prompt!r} failed: {run.stderr[-500:]}"
    init = next(e for e in events if e.get("type") == "system" and e.get("subtype") == "init")
    sy = [p for p in init.get("plugins", []) if p.get("name") == "sy"]
    assert len(sy) == 1, f"expected one sy plugin loaded, got {sy}"
    if plugin_dir is not None:
        assert Path(sy[0]["path"]).resolve() == plugin_dir.resolve(), (
            f"sy loaded from {sy[0]['path']}, not {plugin_dir}"
        )
    usage = next(e["message"]["usage"] for e in events if e.get("type") == "assistant")
    return usage["input_tokens"] + usage["cache_read_input_tokens"] + usage["cache_creation_input_tokens"]


if __name__ == "__main__":
    sys.exit(main())
