"""Problem reports from unattended runs: one JSONL line per report, grouped by what broke, read by `/sy:retro`."""

from __future__ import annotations

from datetime import UTC, date, datetime
import hashlib
import json
from pathlib import Path
from typing import Any

from . import config
from .atomic import atomic_write, read_jsonl
from .secrets import redactable_vars, scrub_text
from .state_lock import locked

ACK = "Recorded. Nobody reads this during the run: carry on with what you can do, and do not wait for an answer."
LOG_NAME = "problems.jsonl"
MAX_FIELD = 600
MAX_LINES = 2000


def record(what: str, where: str, run: str, *, once: bool = False) -> dict[str, Any]:
    """Append one scrubbed report, keyed so repeats of the same problem group together, and return the ack.

    `run` is the Claude Code session id the problem happened in, or empty when it is not known. With `once`, a
    report this run already made is not appended again, so that a frequent one cannot push others out of the log.
    """
    assert what.strip(), "say what is broken"
    redactable = redactable_vars(extra_words=config.extra_secret_words())
    what_s = scrub_text(what.strip(), redactable)[0][:MAX_FIELD]
    where_s = scrub_text(where.strip(), redactable)[0][:MAX_FIELD]
    key = hashlib.sha256(f"{what_s.lower()}|{where_s.lower()}".encode()).hexdigest()[:12]
    line = {
        "ts": datetime.now(UTC).isoformat(timespec="seconds"),
        "key": key,
        "what": what_s,
        "where": where_s,
        "run": scrub_text(run.strip(), redactable)[0][:80],
    }
    path = log_path()
    with locked(path):
        if once and any(r["key"] == key and r["run"] == line["run"] for r in read_jsonl(path)[0]):
            return {"ack": ACK, "key": key}
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(line) + "\n")
        lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
        if len(lines) > MAX_LINES:
            atomic_write(path, "".join(lines[-(MAX_LINES // 2) :]))
    return {"ack": ACK, "key": key}


def grouped(first: date, last: date) -> list[dict[str, Any]]:
    """Reports dated `first`..`last` (UTC), one entry per key, most reported first.

    Lines of the log that cannot be read, whatever their date, are one more entry with their count.
    """
    groups: dict[str, dict[str, Any]] = {}
    rows, torn = read_jsonl(log_path())
    if torn:
        groups[""] = {"what": f"unreadable lines in {LOG_NAME}", "where": "report_problem", "count": torn, "runs": []}
    for r in rows:
        if not first <= date.fromisoformat(r["ts"][:10]) <= last:
            continue
        g = groups.setdefault(r["key"], {"what": r["what"], "where": r["where"], "count": 0, "runs": []})
        g["count"] += 1
        if r["run"] not in g["runs"]:
            g["runs"].append(r["run"])
    return sorted(groups.values(), key=lambda g: -g["count"])


def log_path() -> Path:
    """The one problem log, under the resolved scratch root."""
    return config.scratch_dir("problems") / LOG_NAME
