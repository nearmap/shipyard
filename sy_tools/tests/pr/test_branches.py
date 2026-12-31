"""Where a colleague's branch stands: three outcomes on origin, and the open pull requests around it."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
from typing import Any

import pytest

from sy_tools import config
from sy_tools.pr import branches

UNKNOWN = "not known"


def _git(cwd: Path, *arguments: str) -> str:
    who = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
    done = subprocess.run(["git", *who, *arguments], cwd=cwd, check=True, capture_output=True, text=True)
    return done.stdout.strip()


@pytest.fixture
def origin(tmp_path, monkeypatch) -> dict[str, str]:
    """A checkout whose origin has the branches `t-1-x` and `old/t-1-y`; their commits."""
    there, here = tmp_path / "there", tmp_path / "here"
    _git(tmp_path, "init", "-q", "-b", "main", str(there))
    _git(there, "commit", "-q", "--allow-empty", "-m", "one")
    for name in ("t-1-x", "old/t-1-y"):
        _git(there, "branch", name)
    _git(tmp_path, "init", "-q", str(here))
    _git(here, "remote", "add", "origin", str(there))
    monkeypatch.setattr(config, "resolved_root", lambda: here)
    monkeypatch.setattr(config, "get", lambda name: {"default_branch": "main"}[name])
    return {"head": _git(there, "rev-parse", "t-1-x"), "url": str(there)}


def pull(number: int, head: str, base: str = "main", title: str = "", fork: bool = False) -> dict[str, Any]:
    names = {"number": number, "title": title, "headRefName": head, "baseRefName": base}
    return {**names, "headRefOid": "f" * 40, "isCrossRepository": fork}


@pytest.fixture
def pulls(monkeypatch) -> list[dict[str, Any]]:
    """The open pull requests, as the command that lists them would give them; add to it."""
    held: list[dict[str, Any]] = []
    run = branches._run

    def answer(command: list[str]) -> str:
        if command[0] != "gh":
            return run(command)
        head = next((part.removeprefix("--head=") for part in command if part.startswith("--head=")), None)
        return json.dumps([found for found in held if head in (None, found["headRefName"])])

    monkeypatch.setattr(branches, "_run", answer)
    return held


def test_a_branch_on_origin_with_a_pr_on_top_of_another(origin, pulls):
    pulls += [pull(4, "t-1-x", "t-0"), pull(3, "t-0"), pull(9, "t-1-x", fork=True)]
    assert branches.standing("t-1-x", "T-1") == {
        "branch": "t-1-x",
        "on_origin": "yes",
        "head": origin["head"],
        "pr": 4,
        "stacked_on_pr": 3,
    }


def test_only_origin_says_that_there_is_no_branch(origin, pulls, tmp_path):
    # `ls-remote` takes `t-1-y` for the end of `old/t-1-y` too.
    for name in ("gone", "t-1-y", "t-1-*"):
        found = branches.standing(name, "T-1")
        assert (found["on_origin"], found["head"], found["pr"]) == ("no", None, None), name
    _git(tmp_path / "here", "remote", "set-url", "origin", str(tmp_path / "nowhere"))
    found = branches.standing("gone", "T-1")
    assert (found["on_origin"], found["head"]) == (UNKNOWN, UNKNOWN)


def test_pull_requests_that_cannot_be_listed_are_not_known(origin, monkeypatch):
    run = branches._run

    def answer(command: list[str]) -> str:
        if command[0] == "gh":
            raise branches._Unknown
        return run(command)

    monkeypatch.setattr(branches, "_run", answer)
    found = branches.standing("t-1-x", "T-1")
    assert (found["on_origin"], found["pr"], found["stacked_on_pr"]) == ("yes", UNKNOWN, UNKNOWN)
    assert set(branches.standing(None, "T-1").values()) == {UNKNOWN}


def test_without_a_name_the_one_pull_request_of_the_ticket_gives_it(origin, pulls):
    pulls += [pull(8, "t-12-other", title="T-12: other"), pull(4, "t-1-x"), pull(5, "t-1-z", fork=True)]
    assert branches.standing(None, "T-1")["branch"] == "t-1-x"
    pulls.append(pull(6, "anything", title="[T-1] a second one"))
    assert set(branches.standing(None, "T-1").values()) == {UNKNOWN}, "two of them name none"


@pytest.mark.parametrize(("title", "named"), [("Closes #12", True), ("Take 12 rows", False), ("Closes #123", False)])
def test_a_bare_number_counts_only_as_a_reference(origin, pulls, title, named):
    pulls.append(pull(4, "t-1-x", title=title))
    assert (branches.standing(None, "12")["branch"] == "t-1-x") is named


def test_a_command_that_cannot_run_or_fails_is_not_an_answer(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "resolved_root", lambda: tmp_path)
    for command in (["no-such-command-here"], ["git", "no-such-verb"]):
        with pytest.raises(branches._Unknown):
            branches._run(command)


@pytest.mark.parametrize(
    ("answer", "found"),
    [
        ('{"url": "https://git.example.test/acme/widgets/pull/42", "headRefName": "t-1-x"}', True),
        ('{"url": "https://git.example.test/acme/widgets/pull/42", "headRefName": "another"}', False),
        ("[]", False),
        ("no JSON", False),
        (None, False),
    ],
)
def test_a_number_has_an_address_only_when_that_pull_request_is_of_the_branch(monkeypatch, answer, found):
    asked = []

    def run(command: list[str]) -> str:
        asked.append(command)
        if answer is None:
            raise branches._Unknown
        return answer

    monkeypatch.setattr(branches, "_run", run)
    address = "https://git.example.test/acme/widgets/pull/42" if found else None
    assert branches.address(42, "t-1-x") == address
    assert asked == [["gh", "pr", "view", "42", "--json", "url,headRefName"]]
