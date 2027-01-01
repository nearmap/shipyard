"""Where a colleague's branch stands: three outcomes on origin, and the pull requests around it."""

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


def pull(
    number: int,
    head: str,
    base: str = "main",
    title: str = "",
    fork: bool = False,
    state: str = "OPEN",
    oid: str = "f" * 40,
) -> dict[str, Any]:
    names = {"number": number, "title": title, "state": state, "headRefName": head, "baseRefName": base}
    return {**names, "headRefOid": oid, "isCrossRepository": fork}


@pytest.fixture
def pulls(monkeypatch) -> list[dict[str, Any]]:
    """The pull requests, as the command that lists them would give them; add to it."""
    held: list[dict[str, Any]] = []
    run = branches._run

    def answer(command: list[str]) -> str:
        if command[0] != "gh":
            return run(command)
        head = next((part.removeprefix("--head=") for part in command if part.startswith("--head=")), None)
        states = {"open": ("OPEN",), "all": ("OPEN", "MERGED", "CLOSED")}[command[command.index("--state") + 1]]
        limit = int(command[command.index("--limit") + 1])
        # As `gh` does: the newest first, a fork's too, and cut at the limit without a word.
        asked = [found for found in held if head in (None, found["headRefName"]) and found["state"] in states]
        return json.dumps(sorted(asked, key=lambda found: -found["number"])[:limit])

    monkeypatch.setattr(branches, "_run", answer)
    return held


def test_a_branch_on_origin_with_a_pr_on_top_of_another(origin, pulls):
    pulls += [pull(4, "t-1-x", "t-0"), pull(3, "t-0"), pull(9, "t-1-x", fork=True)]
    assert branches.standing("t-1-x", "T-1") == {
        "branch": "t-1-x",
        "on_origin": "yes",
        "head": origin["head"],
        "pr": 4,
        "pr_state": "open",
        "base": "t-0",
        "stacked_on_pr": 3,
    }


def of_pr(name: str) -> tuple[Any, ...]:
    found = branches.standing(name, "T-1")
    return tuple(found[field] for field in ("on_origin", "pr", "pr_state", "base", "stacked_on_pr"))


@pytest.mark.parametrize(
    ("held", "pr", "state"),
    [
        ([pull(6, "gone", state="MERGED")], 6, "merged"),
        ([pull(6, "gone", state="CLOSED")], 6, "closed"),
        ([pull(6, "gone", state="MERGED"), pull(7, "gone", state="CLOSED")], 7, "closed"),
        ([pull(6, "gone", state="CLOSED"), pull(7, "gone", state="MERGED")], 7, "merged"),
        ([pull(5, "gone"), pull(7, "gone", state="MERGED")], 5, "open"),
        ([pull(6, "gone", state="MERGED"), pull(9, "gone", fork=True)], 6, "merged"),
    ],
    ids=["merged", "closed", "closed above merged", "merged above closed", "open below merged", "a fork's above"],
)
def test_the_open_pr_of_a_branch_or_else_its_newest_is_named_when_the_branch_is_gone(origin, pulls, held, pr, state):
    pulls += held
    assert of_pr("gone") == ("no", pr, state, "main", None)


@pytest.mark.parametrize("state", ["MERGED", "CLOSED"])
def test_a_pr_that_has_ended_speaks_for_its_branch_only_until_the_branch_moves(origin, pulls, state):
    pulls.append(pull(4, "t-1-x", state=state, oid=origin["head"]))
    assert of_pr("t-1-x") == ("yes", 4, state.lower(), "main", None)
    pulls[0]["headRefOid"] = "e" * 40
    assert of_pr("t-1-x") == ("yes", None, None, None, None)


@pytest.mark.parametrize(("below", "stacked"), [("OPEN", 3), ("MERGED", None), ("CLOSED", 3)])
def test_a_pr_below_counts_until_it_has_landed_and_the_base_is_always_named(origin, pulls, below, stacked):
    pulls += [pull(4, "t-1-x", "t-0"), pull(3, "t-0", state=below)]
    assert of_pr("t-1-x") == ("yes", 4, "open", "t-0", stacked)


def test_a_list_that_was_cut_does_not_say_that_there_is_no_pr(origin, pulls):
    pulls += [pull(number, "t-1-x", fork=True) for number in range(10, 109)]
    assert of_pr("t-1-x") == ("yes", None, None, None, None)
    pulls += [pull(4, "t-1-x"), pull(109, "t-1-x", fork=True)]
    assert of_pr("t-1-x") == ("yes", UNKNOWN, UNKNOWN, UNKNOWN, UNKNOWN)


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
    assert set(branches.of_ticket("T-1", []) or []) == {"t-1-x", "old/t-1-y"}
    assert branches.of_ticket("T-2", []) is None, "a PR can name it in its title alone"


def test_without_a_name_the_one_pull_request_of_the_ticket_gives_it(origin, pulls):
    pulls += [pull(8, "t-12-other", title="T-12: other"), pull(4, "t-1-x"), pull(5, "t-1-z", fork=True)]
    assert branches.standing(None, "T-1")["branch"] == "t-1-x"
    pulls.append(pull(6, "anything", title="[T-1] a second one"))
    assert set(branches.standing(None, "T-1").values()) == {UNKNOWN}, "two of them name none"


def test_every_branch_of_a_ticket_is_listed_and_only_origin_says_that_there_is_none(origin, pulls, tmp_path):
    assert set(branches.of_ticket("T-1", []) or []) == {"t-1-x", "old/t-1-y"}
    assert branches.of_ticket("1", []) == [], "a number that is a part of another key"
    assert branches.of_ticket("T-2", ["old/t-1-y", "never-pushed"]) == ["old/t-1-y"]
    assert branches.of_ticket("T-2", []) == []
    pulls.append(pull(4, "main", title="T-2: a fix"))
    assert branches.of_ticket("T-2", []) == ["main"], "a title names it too"
    (tmp_path / "there").rename(tmp_path / "gone")
    assert branches.of_ticket("T-1", ["t-1-x"]) is None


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
