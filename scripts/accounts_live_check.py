"""Live check of the configured `accounts.workers`: print each account's login state, and with `launch`, run one agent.

Usage, from the consuming repository: `python <plugin>/scripts/accounts_live_check.py [launch]`. The launch spends
a small amount of the first ready worker account's usage.
"""

import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # the plugin root, so `sy_tools` imports

from sy_tools import accounts

PROMPT = "Run `git rev-parse --short HEAD` and reply with one line: head=<value>."
WAIT_SECONDS = 60


def main() -> int:
    report = accounts.report()
    for row in [report["primary"], *report["workers"]]:
        print(json.dumps({k: v for k, v in row.items() if k not in ("email", "org_id")}))
    print("ready:", report["ready"])
    print("action:", report["action"] or "none")
    if "launch" not in sys.argv[1:]:
        return 0
    started = accounts.launch("sy:sweep", PROMPT, str(Path.cwd()))
    if started["status"] == "no_account":
        print(started["reason"])
        return 1
    print(json.dumps(started))
    outcome = accounts.result(started["run_id"], wait_seconds=WAIT_SECONDS)
    while outcome["status"] == "running":
        outcome = accounts.result(started["run_id"], wait_seconds=WAIT_SECONDS)
    print(json.dumps(outcome, indent=1))
    return 0 if outcome["status"] == "done" and not outcome["is_error"] else 1


if __name__ == "__main__":
    sys.exit(main())
