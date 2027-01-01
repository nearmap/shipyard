"""Where a branch stands on origin now, and the pull request that goes with it. Reads only, and never raises.

`NOT_KNOWN` stands for each answer that could not be had: a fetch that failed is never read as "there is no branch".
"""

from __future__ import annotations

from collections.abc import Iterable
import json
import os
import re
import subprocess
from typing import Any

from .. import config

TIMEOUT_SECONDS = 30
NOT_KNOWN = "not known"
LIMIT = 100

_FIELDS = "number,title,state,headRefName,headRefOid,baseRefName,isCrossRepository"


class _Unknown(Exception):
    """One question has no answer."""


def standing(branch: str | None, key: str) -> dict[str, Any]:
    """What stands on origin of `branch`; without a name, of the one open PR for `key`, the ticket's key or number.

    `on_origin` is `yes`, `no`, which only origin itself says, or `NOT_KNOWN`; `head` is the branch's commit there.
    `pr` is the number of its open PR, else of the newest one that was merged or closed and that the branch has not
    moved past. `pr_state` is `open`, `merged` or `closed`, and `base` the branch that the PR goes into.
    `stacked_on_pr` is the PR of `base` while that one has not landed. Each is null when there is none.
    """
    unknown = dict.fromkeys(("branch", "on_origin", "head", "pr", "pr_state", "base", "stacked_on_pr"), NOT_KNOWN)
    if branch is None:
        try:
            named = [pull for pull in _pulls("--search", key) if _is_for(pull, key)]
        except _Unknown:
            return unknown
        if len(named) != 1:
            return unknown
        branch = str(named[0]["headRefName"])
    found: dict[str, Any] = {**unknown, "branch": branch}
    try:
        found["head"] = _head(branch)
        found["on_origin"] = "yes" if found["head"] else "no"
    except _Unknown:
        pass
    try:
        pull = _pull_of(branch)
        # A name can be used again: what was pushed after a PR had ended is new work, not that PR's.
        if pull and pull["state"] != "OPEN" and found["on_origin"] == "yes" and pull["headRefOid"] != found["head"]:
            pull = None
        found["pr"] = pull["number"] if pull else None
        found["pr_state"] = pull["state"].lower() if pull else None
        found["base"] = base = pull["baseRefName"] if pull else None
        below = _pull_of(base) if base and base != config.get("default_branch") else None
        # One that was closed stays named: its commits are in this branch and never landed.
        found["stacked_on_pr"] = below["number"] if below and below["state"] != "MERGED" else None
    except (_Unknown, config.ConfigError):
        pass
    return found


def address(number: int, branch: str) -> str | None:
    """The web address of this repository's pull request `number`, when it is one of `branch`; else, or unknown, None.

    A number alone could be that of another repository.
    """
    try:
        pull = json.loads(_run(["gh", "pr", "view", str(number), "--json", "url,headRefName"]))
        return str(pull["url"]) if pull["headRefName"] == branch else None
    except (_Unknown, ValueError, TypeError, KeyError):
        return None


def of_ticket(key: str, names: Iterable[str]) -> list[str] | None:
    """The branches on origin that `names` holds or whose own name, or open PR, is for the ticket `key`; None when
    origin does not say, or when none is found by name and the pull requests cannot be listed.

    A name counts below a folder too, as in `feature/T-1-x`: to name one too many costs a look, to miss one costs work.
    """
    try:
        refs = _run(["git", "ls-remote", "--heads", "origin"]).splitlines()
    except _Unknown:
        return None
    wanted, listed = set(names), True
    try:
        wanted |= {str(pull["headRefName"]) for pull in _pulls("--search", key) if _is_for(pull, key)}
    except _Unknown:  # then only its name tells what a branch is for
        listed = False
    there = [ref.partition("\t")[2].removeprefix("refs/heads/") for ref in refs]
    named = re.compile(rf"(?:^|/){re.escape(key)}(?:[/_-]|$)", re.IGNORECASE)
    found = [name for name in there if name in wanted or named.search(name)]
    return found if found or listed else None


def _is_for(pull: dict[str, Any], key: str) -> bool:
    """Whether a pull request's branch or title names the ticket. A bare number counts in a title only behind `#`."""
    name = rf"#{key}" if key.isdigit() else re.escape(key)
    branch, title = str(pull["headRefName"]), str(pull["title"])
    return bool(
        re.match(rf"{re.escape(key)}[/-]", branch, re.IGNORECASE)
        or re.search(rf"(?<![\w-]){name}(?![\w-])", title, re.IGNORECASE)
    )


def _head(branch: str) -> str | None:
    """The commit that `branch` has on origin; None when origin has no such branch."""
    name = f"refs/heads/{branch}"
    # `ls-remote` takes a pattern, so only the exact name counts.
    for line in _run(["git", "ls-remote", "origin", name]).splitlines():
        sha, _, ref = line.partition("\t")
        if ref == name:
            return sha
    return None


def _pull_of(branch: str) -> dict[str, Any] | None:
    """The branch's open pull request, else its newest: a merge can delete the branch, and then only the PR tells."""
    pulls = _pulls(f"--head={branch}", state="all")
    still_open = [pull for pull in pulls if pull["state"] == "OPEN"]
    if len(still_open) > 1:
        raise _Unknown
    counted = still_open or pulls
    return max(counted, key=lambda pull: pull["number"]) if counted else None


def _pulls(*which: str, state: str = "open") -> list[dict[str, Any]]:
    """The pull requests from this repository's own branches, all of them or no answer."""
    listed = _run(["gh", "pr", "list", "--state", state, "--limit", str(LIMIT), "--json", _FIELDS, *which])
    try:
        pulls = json.loads(listed)
        # `gh` counts forks in its limit too, so a full list may lack the one that matters.
        if len(pulls) >= LIMIT:
            raise _Unknown
        return [pull for pull in pulls if not pull["isCrossRepository"]]
    except (ValueError, TypeError, KeyError):
        raise _Unknown from None


def _run(command: list[str]) -> str:
    try:
        done = subprocess.run(
            command,
            cwd=config.resolved_root(),
            capture_output=True,
            text=True,
            errors="replace",
            timeout=TIMEOUT_SECONDS,
            stdin=subprocess.DEVNULL,  # the server's own carries protocol frames
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "GH_PROMPT_DISABLED": "1"},
        )
    except (OSError, ValueError, AssertionError, subprocess.SubprocessError, config.ConfigError):
        raise _Unknown from None
    if done.returncode != 0:
        raise _Unknown
    return done.stdout
