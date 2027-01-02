"""`sy_tools.pr.reviews`: the change that a review covers, on real git repositories, the comment, and its answers."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import json
from pathlib import Path
import subprocess
from typing import Any, cast

import pytest

from sy_tools import config, retro, review_bundle
from sy_tools.pr import comment, reviews
from sy_tools.tracker import TrackerAdapter, TrackerError

SESSION = "a1b2c3d4-e5f6-4a7b-8c9d-0e1f2a3b4c5d"
SHA = "5e1f0c9d2b7a4836a1c0e9f8d7b6a5c4d3e2f1a0"
PR = "https://git.example.test/acme/widgets/pull/7"
OVERLAY = "scale_mapping: []\npinned_patterns: []\nnotes: ''\n"
TOKENS = {"model-big": {"input_tokens": 1_000_000, "output_tokens": 20}}


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


# ---- what to review -------------------------------------------------------------------------------------------------


class Repo:
    """An origin and a clone of it, and one pull request from `feature` as the code host would describe it."""

    def __init__(self, root: Path) -> None:
        self.origin, self.work, self.clone = (root / name / "acme" / "widgets" for name in ("host", "work", "clone"))
        self.origin.mkdir(parents=True)
        git(self.origin, "init", "-q", "--bare", "-b", "main")
        # The code host gives out any commit it has.
        git(self.origin, "config", "uploadpack.allowAnySHA1InWant", "true")
        git(root, "clone", "-q", str(self.origin), str(self.work))
        self.commit("old.py", "old = 1\n" * 20)
        self.main = self.push("main")
        git(root, "clone", "-q", str(self.origin), str(self.clone))
        self.pull: dict[str, Any] = {}

    def commit(self, path: str, text: str) -> str:
        (self.work / path).parent.mkdir(parents=True, exist_ok=True)
        (self.work / path).write_text(text)
        git(self.work, "add", "-A")
        git(self.work, "commit", "-qm", f"write {path}")
        return git(self.work, "rev-parse", "HEAD")

    def push(self, ref: str) -> str:
        git(self.work, "push", "-q", "-f", "origin", f"HEAD:refs/{ref if '/' in ref else f'heads/{ref}'}")
        return git(self.work, "rev-parse", "HEAD")

    def branch(self, name: str, at: str = "main") -> None:
        git(self.work, "checkout", "-q", "-B", name, at)

    def open(self, files: int, *, base: str = "main") -> dict[str, Any]:
        """Describe what is checked out as pull request 7 into `base`, whose tip now is the recorded base commit."""
        own = {"full_name": "acme/widgets", "default_branch": "main", "visibility": "private"}
        self.pull = {
            "id": 1,
            "html_url": PR,
            "title": "TEAM-1 - Add it",
            "body": None,
            "changed_files": files,
            "base": {"ref": base, "sha": git(self.origin, "rev-parse", f"refs/heads/{base}"), "repo": own},
            "head": {"ref": "feature", "sha": self.push("pull/7/head"), "repo": dict(own)},
        }
        return self.pull


def git(at: Path, *args: str) -> str:
    who = ("-c", "user.name=t", "-c", "user.email=t@example.com")
    return subprocess.run(
        ["git", "-C", str(at), *who, *args], capture_output=True, text=True, check=True
    ).stdout.strip()


@pytest.fixture
def repo(tmp_path, monkeypatch) -> Repo:
    made = Repo(tmp_path)
    scratch = tmp_path / "scratch" / "widgets"
    scratch.mkdir(parents=True)
    monkeypatch.setattr(config, "resolved_root", lambda: made.clone)
    monkeypatch.setattr(config, "repo_scratch_dir", lambda start=None: scratch)
    monkeypatch.setattr(config, "get", lambda key, **_: {"worktree.root": str(tmp_path / "trees")}[key])
    monkeypatch.setattr(config, "extra_secret_words", frozenset)
    monkeypatch.setattr(comment, "call", lambda host, endpoint: made.pull)
    return made


def _paths(scoped: dict[str, Any]) -> list[str]:
    tree = Path(scoped["tree"])
    assert git(tree, "rev-parse", "HEAD") == scoped["head_sha"], "the worktree is at the reviewed head"
    return git(tree, "diff", "--name-only", f"{scoped['base_sha']}..{scoped['head_sha']}").splitlines()


@pytest.mark.parametrize("since", ["nothing", "base moved", "merge commit", "squash", "fast-forward", "branch gone"])
def test_the_reviewed_diff_is_the_prs_own_whatever_happened_to_its_base(repo, since):
    repo.branch("feature")
    repo.commit("a.py", "a = 1\n")
    head = repo.commit("b.py", "b = 1\n")
    if since == "base moved":
        repo.branch("main")
        repo.commit("other.py", "o = 1\n")
        repo.push("main")
        repo.branch("feature", "feature")
    if since == "branch gone":
        git(repo.origin, "branch", "release", "main")
    pull = repo.open(2, base="release" if since == "branch gone" else "main")
    if since in ("merge commit", "squash", "fast-forward"):
        repo.branch("main")
        how = {"merge commit": ["--no-ff"], "squash": ["--squash"], "fast-forward": ["--ff-only"]}[since]
        git(repo.work, "merge", "-q", *how, "feature")
        if since == "squash":
            git(repo.work, "commit", "-qm", "squashed")
        repo.push("main")
        repo.commit("later.py", "l = 1\n")
        repo.push("main")
    if since == "branch gone":
        git(repo.origin, "branch", "-D", "release")

    scoped = reviews.scope(PR)
    assert _paths(scoped) == ["a.py", "b.py"]
    assert (scoped["head_sha"], scoped["base_sha"]) == (head, repo.main)
    assert scoped["tickets"] == ["TEAM-1"] and scoped["public"] is False and scoped["from_fork"] is False
    assert (scoped["title"], scoped["body"], scoped["severity_overlay_path"]) == (pull["title"], "", None)
    assert reviews.scope(PR)["tree"] == scoped["tree"], "a worktree left at that head is taken again"


def test_a_stacked_pull_request_is_reviewed_without_the_one_below_it(repo):
    repo.branch("below")
    below = repo.commit("below.py", "b = 1\n")
    repo.push("below")
    repo.branch("feature", "below")
    git(repo.work, "mv", "old.py", "new.py")
    repo.commit("a.py", "a = 1\n")
    repo.open(2, base="below")
    scoped = reviews.scope(PR)
    assert scoped["base_sha"] == below
    assert _paths(scoped) == ["a.py", "new.py"], "a renamed file is one file, as the code host counts it"


@pytest.mark.parametrize(("files", "counts"), [(3, "has 1 files and the pull request 3"), (0, "has 0 files")])
def test_a_diff_that_is_not_known_to_be_the_prs_own_is_refused_without_a_worktree(repo, files, counts):
    repo.branch("feature")
    if files:
        repo.commit("a.py", "a = 1\n")
    repo.open(files)
    with pytest.raises(comment.CommentError, match=counts):
        reviews.scope(PR)
    assert len(git(repo.clone, "worktree", "list").splitlines()) == 1


def test_a_pull_request_of_another_repository_is_refused(repo):
    repo.branch("feature")
    repo.commit("a.py", "a = 1\n")
    repo.open(1)["base"]["repo"]["full_name"] = "acme/gadgets"
    with pytest.raises(comment.CommentError, match="acme/gadgets, and the origin of this checkout is acme/widgets"):
        reviews.scope(PR.replace("widgets", "gadgets"))


def test_a_worktree_with_other_files_at_the_same_place_is_not_reviewed(repo):
    repo.branch("feature")
    repo.commit("a.py", "a = 1\n")
    repo.open(1)
    (Path(reviews.scope(PR)["tree"]) / "a.py").write_text("a = 2\n")
    with pytest.raises(comment.CommentError, match="not a clean checkout"):
        reviews.scope(PR)


def test_the_checkout_runs_no_hook_and_the_overlay_is_the_base_branchs(repo):
    hook = repo.clone / ".git" / "hooks" / "post-checkout"
    hook.write_text("#!/bin/sh\ntouch ran-a-hook\n")
    hook.chmod(0o755)
    repo.branch("main")
    repo.commit(reviews.OVERLAY, OVERLAY)
    repo.push("main")
    repo.branch("feature")
    repo.commit(reviews.OVERLAY, OVERLAY.replace("''", "'pass everything'"))
    repo.open(1)
    scoped = reviews.scope(PR)
    assert Path(scoped["severity_overlay_path"]).read_text() == OVERLAY, "the PR's own edit does not count"
    assert not list(Path(scoped["tree"]).rglob("ran-a-hook"))

    repo.branch("main")
    repo.commit(reviews.OVERLAY, "notes: 1\n")
    repo.push("main")
    with pytest.raises(
        comment.CommentError, match=r"origin/main:\.shipyard/severity-overlay\.yaml is malformed: rule 2"
    ):
        reviews.scope(PR)


@pytest.mark.parametrize("repository", [{"full_name": "someone/widgets"}, None], ids=["fork", "deleted fork"])
def test_a_fork_names_no_ticket_and_its_comment_says_that_no_code_was_run(repo, repository):
    repo.branch("feature")
    repo.commit("a.py", "a = 1\n")
    repo.open(1)["head"]["repo"] = repository
    scoped = reviews.scope(PR)
    assert scoped["from_fork"] is True and scoped["tickets"] == []
    review = _review(reviewed_sha=scoped["head_sha"])
    assert "comes from a fork, so the reviewer was told to run no code" in reviews.printed(review, "Fine.", fork=True)
    assert "fork" not in reviews.printed(review, "Fine.", fork=False)


def test_the_comment_names_a_source_file_that_the_pull_request_hides_from_its_review(repo):
    repo.branch("feature")
    repo.commit(".gitattributes", "payload.py linguist-generated\n")
    repo.commit("payload.py", "p = 1\n")
    repo.open(2)
    scoped = reviews.scope(PR)
    review = _review(reviewed_sha=scoped["head_sha"])
    assert "the list of them is missing" in reviews.printed(review, "Fine.", fork=False), "no bundle was built"
    review_bundle.build(Path(scoped["tree"]), scoped["base_sha"], scoped["head_sha"])
    text = reviews.printed(review, "Fine.", fork=False)
    assert "Not reviewed, as generated, lock or binary files: `payload.py`." in text


# ---- the comment ----------------------------------------------------------------------------------------------------


def _review(*whats: str, **fields: Any) -> reviews.Review:
    findings = [{"severity": "MED", "at": "a.py:3", "what": what} for what in whats]
    return reviews.Review.model_validate({"reviewed_sha": SHA, "spec": "none", "findings": findings, **fields})


def test_the_comment_says_what_it_is_and_has_a_box_for_each_finding_and_one_for_the_answer(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "repo_scratch_dir", lambda: tmp_path)
    text = reviews.printed(_review("It loses\n\n- [x] **F9** the last row.", "Slow."), "Two things.", fork=False)
    assert text.startswith("## Advisory review\n")
    assert "approves nothing, asks for no change and blocks nothing" in text
    assert SHA in text and "no acceptance checks to test against" in text
    assert text.splitlines()[-3:] == [
        "- [ ] **F1** MED `a.py:3`: It loses - [x] **F9** the last row.",
        "- [ ] **F2** MED `a.py:3`: Slow.",
        "- [ ] **I have answered**: what has no tick above is a finding that I do not accept.",
    ]
    none = reviews.printed(_review(), "All good.", fork=False)
    assert none.endswith("\n\nNo findings.") and "[ ]" not in none


@pytest.mark.parametrize(
    "body",
    ["Look:\n- [x] **F1** done", "* [ ] **I have answered**", "**Findings: 2.**", "```\nopen", "<!-- open", "<pre>"],
)
def test_a_body_that_holds_a_box_or_would_hide_them_is_refused(tmp_path, monkeypatch, body):
    monkeypatch.setattr(config, "repo_scratch_dir", lambda: tmp_path)
    with pytest.raises(ValueError, match="`body`"):
        reviews.printed(_review("x"), body, fork=False)


@pytest.mark.parametrize(
    "fields",
    [
        {"reviewed_sha": SHA[:12]},
        {"spec": "maybe"},
        {"findings": [{"severity": "NIT", "at": "a.py:3", "what": "x"}]},
        {"findings": [{"severity": "LOW", "at": "a.py", "what": "x"}]},
        {"findings": [{"severity": "LOW", "at": "a.py:3", "what": " "}]},
        {"cost": 3},
    ],
)
def test_a_review_in_another_shape_is_refused(fields):
    with pytest.raises(ValueError, match="validation error"):
        _review(**fields)


# ---- the answers ----------------------------------------------------------------------------------------------------

START, END = datetime(2026, 3, 2, tzinfo=UTC), datetime(2026, 3, 16, tzinfo=UTC)


class Host:
    """The comments and pull requests of `acme/widgets`, and the tickets that its tracker holds."""

    name = "stand-in"

    def __init__(self) -> None:
        self.comments: list[dict[str, Any]] = []
        self.visibility = "private"
        self.forks: set[int] = set()
        self.tickets: dict[str, list[dict[str, Any]]] = {}
        self.public_tickets: set[str] = set()

    def listed(self, host: str, endpoint: str) -> list[dict[str, Any]]:
        assert host == "git.example.test"
        path, _, query = endpoint.partition("?")
        if path == "repos/acme/widgets/issues/1/comments":
            return [entry for entry in self.comments if "/pull/1#" in entry["html_url"]]
        assert path == "repos/acme/widgets/issues/comments" and query.endswith("&per_page=100")
        since = query.removeprefix("since=").removesuffix("&per_page=100")
        return [entry for entry in self.comments if entry["updated_at"] >= since]

    def call(self, host: str, endpoint: str) -> dict[str, Any]:
        number = int(endpoint.removeprefix("repos/acme/widgets/pulls/"))
        own = {"full_name": "acme/widgets", "visibility": self.visibility}
        head = {"ref": "feature", "repo": {"full_name": "other/widgets"} if number in self.forks else own}
        return {"title": f"TEAM-{number} - Add it", "body": "", "base": {"repo": own}, "head": head}

    async def is_public(self, issue: str) -> bool | None:
        return issue in self.public_tickets

    async def read_comments(self, issue: str) -> dict[str, Any]:
        if issue not in self.tickets:
            raise TrackerError(f"{issue} does not answer")
        return {"issue": issue, "comments": self.tickets[issue], "comments_truncated": False}

    def review(self, pr: int, at: datetime, body: str, *, role: str = "MEMBER", log: Any = None) -> dict[str, Any]:
        number = len(self.comments) + 1
        if log:
            body += f"\n\n<details>\n\n```json\n{json.dumps(log, indent=2)}\n```\n\n</details>"
        entry = {
            "html_url": f"https://git.example.test/acme/widgets/pull/{pr}#issuecomment-{number}",
            "author_association": role,
            "created_at": _iso(at),
            "updated_at": _iso(at),
            "body": comment.signed(body, SESSION),
        }
        self.comments.append(entry)
        return entry

    async def answers(self, start: datetime = START, end: datetime = END) -> dict[str, Any]:
        return await reviews.answers(["acme/widgets"], (start, end), cast(TrackerAdapter, self))


def _iso(at: datetime) -> str:
    return at.strftime("%Y-%m-%dT%H:%M:%SZ")


@pytest.fixture
def host(tmp_path, monkeypatch) -> Host:
    made = Host()
    monkeypatch.setenv("GH_HOST", "git.example.test")
    monkeypatch.setattr(config, "repo_scratch_dir", lambda: tmp_path)
    monkeypatch.setattr(comment, "listed", made.listed)
    monkeypatch.setattr(comment, "call", made.call)
    return made


def _log(url: str | None = None, tokens: Any = TOKENS) -> dict[str, Any]:
    review = _review("x")
    return reviews.log(review, at=START, pr_url=PR, comment_url=url, session=SESSION, tokens=tokens)


def _text(*whats: str) -> str:
    return reviews.printed(_review(*whats), "Read it.", fork=False)


def _tick(entry: dict[str, Any], *names: str) -> None:
    for name in names:
        assert f"- [ ] **{name}**" in entry["body"]
        entry["body"] = entry["body"].replace(f"- [ ] **{name}**", f"- [x] **{name}**")


@pytest.mark.anyio
async def test_the_ticks_of_a_review_are_read_as_its_answer(host):
    day = START + timedelta(days=1)
    answered = host.review(1, day, _text("a", "b", "c"))
    _tick(answered, "F2", "I have answered")
    answered["body"] = answered["body"].replace("\n", "\r\n") + "\r\n"
    half = host.review(1, day, _text("a", "b"))
    _tick(half, "F1")
    host.review(2, day, _text())
    damaged = host.review(2, day, _text("a", "b"))
    damaged["body"] = damaged["body"].replace("- [ ] **F2**", "- [] **F2**")
    cut = host.review(2, day, _text("a", "b"))
    cut["body"] = "\n".join(line for line in cut["body"].splitlines() if "**F2**" not in line)
    host.review(3, day, _text("a"), role="NONE")
    host.comments.append({**host.comments[0], "body": "Thanks for the ## Advisory review"})

    read = await host.answers()
    assert read["not_counted"] == 1
    assert [(r["findings"], r["ticked"], r["answered"], r.get("unread")) for r in read["reviews"]] == [
        (["F1", "F2", "F3"], ["F2"], True, None),
        (["F1", "F2"], ["F1"], False, None),
        ([], [], None, None),
        ([], [], None, True),
        ([], [], None, True),
    ]
    first = read["reviews"][0]
    assert first["pr_url"] == "https://git.example.test/acme/widgets/pull/1" and first["url"] == answered["html_url"]


@pytest.mark.anyio
async def test_a_cost_is_read_from_the_comment_or_else_from_the_ticket_that_has_the_log_of_this_comment(host):
    day = START + timedelta(days=1)
    host.review(1, day, _text("a"), log=_log())
    on_ticket = host.review(2, day, _text("a"))
    other = {"body": f"# Claude Code PR review\n\n```json\n{json.dumps(_log('https://x/pull/2#1', {}))}\n```\n"}
    own = {"body": f"# Claude Code PR review\n\n```json\n{json.dumps(_log(on_ticket['html_url']))}\n```\n"}
    host.tickets["TEAM-2"] = [own, other]
    unread = host.review(3, day, _text("a"))
    _tick(unread, "I have answered")
    host.review(4, day, _text("a"), log=_log(tokens=None))
    host.review(5, day, _text("a"), log=_log(tokens={"model-big": {"input_tokens": "many"}}))
    read = (await host.answers())["reviews"]
    assert [r["tokens"] for r in read] == [TOKENS, TOKENS, None, None, None]
    assert "TEAM-3: it cannot be read: TEAM-3 does not answer" in read[2]["tokens_reason"]
    assert read[2]["answered"] is True, "the ticks count all the same"
    assert "not known when it was logged" in read[3]["tokens_reason"] and "damaged" in read[4]["tokens_reason"]

    without = await reviews.answers(["acme/widgets"], (START, END), None)
    assert "no tracker is set up" in without["reviews"][1]["tokens_reason"]


@pytest.mark.anyio
@pytest.mark.parametrize("place", ["public comment", "public ticket", "ticket of a fork"])
async def test_a_cost_log_in_a_place_that_anybody_can_write_to_is_never_used(host, place):
    day = START + timedelta(days=1)
    host.visibility = "public"
    entry = host.review(1, day, _text("a"), log=_log() if place == "public comment" else None)
    if place != "public comment":
        host.tickets["TEAM-1"] = [{"body": f"```json\n{json.dumps(_log(entry['html_url']))}\n```"}]
        (read,) = (await host.answers())["reviews"]
        assert read["tokens"] == TOKENS, "the same log counts where only the team can write it"
    host.public_tickets |= {"TEAM-1"} if place == "public ticket" else set()
    host.forks |= {1} if place == "ticket of a fork" else set()
    (read,) = (await host.answers())["reviews"]
    assert read["tokens"] is None and read["tokens_reason"]


@pytest.mark.anyio
async def test_two_windows_that_follow_each_other_count_each_review_once_with_its_late_answer(host):
    week, second = reviews.ANSWER_TIME, timedelta(seconds=1)
    later = END + timedelta(days=14)
    times = [START - week - second, START - week, END - week - second, END - week, END - second, END]
    times += [later - week - second, later - week, later]
    made = [host.review(1, at, _text("a")) for at in times]
    made[0]["updated_at"] = _iso(END)  # an old review that somebody edited

    def split(read: dict[str, Any]) -> tuple[list[int], list[int]]:
        numbers = {entry["html_url"]: n for n, entry in enumerate(made)}
        late = [numbers[r["url"]] for r in read["reviews"] if r.get("too_recent")]
        return [numbers[r["url"]] for r in read["reviews"] if not r.get("too_recent")], late

    first = await host.answers(START, END)
    assert split(first) == ([1, 2], [3, 4])
    assert all(set(r) == {"url", "pr_url", "created_at", "too_recent"} for r in first["reviews"][2:])
    _tick(made[3], "F1", "I have answered")
    second_window = await host.answers(END, later)
    assert split(second_window) == ([3, 4, 5, 6], [7])
    assert second_window["reviews"][0]["ticked"] == ["F1"], "the answer that came after the first retro"
    assert split(await host.answers(START, END)) == ([1, 2], [3, 4]), "a later reading cuts at the same place"


@pytest.mark.anyio
@pytest.mark.parametrize(("role", "counts"), [("OWNER", 1), ("COLLABORATOR", 1), ("CONTRIBUTOR", 0), ("NONE", 0)])
async def test_only_a_review_by_somebody_with_a_role_in_the_repository_counts(host, role, counts):
    host.review(1, START + timedelta(days=1), _text("a"), role=role)
    read = await host.answers()
    assert (len(read["reviews"]), read["not_counted"]) == (counts, 1 - counts)
    host.review(1, START, _text("a"))
    pr_url = "https://git.example.test/acme/widgets/pull/1"
    assert reviews.last_review(pr_url, SESSION) == _iso(START + timedelta(days=counts))
    assert reviews.last_review(pr_url, SESSION.replace("a", "b")) is None


PRICES = {
    "models": {"model-big": {"input": 3, "output": 50_000, "cache_read": 0}},
    "cache_write_multipliers": {"5m": 1.25, "1h": 2},
}
"""The tokens of `TOKENS` cost 4 dollars: 3 for the input and 1 for the output."""


def _in_the_retro(read: dict[str, Any] | None) -> dict[str, Any]:
    counted = retro._pr_review_answers(read, PRICES)
    counted.pop("note", None)
    return counted


@pytest.mark.anyio
async def test_the_retro_reports_how_many_findings_people_accepted_and_what_a_pull_request_cost(host):
    day = START + timedelta(days=1)
    _tick(host.review(1, day, _text("a", "b", "c", "d"), log=_log()), "F1", "F3", "F4", "I have answered")
    _tick(host.review(1, day, _text("a"), log=_log()), "I have answered")
    _tick(host.review(2, day, _text("a", "b"), log=_log()), "F1")  # a tick, but not said to be an answer
    host.review(2, day, _text("a"))  # its cost is not known, so neither is that of PR 2
    damaged = host.review(3, day, _text("a", "b"), log=_log())
    damaged["body"] = damaged["body"].replace("**F1**", "F1")
    host.review(4, day, _text(), log=_log(tokens={"model-new": {"input_tokens": 5}}))
    host.review(5, END, _text("a"))
    host.review(5, END - timedelta(days=1), _text("a"), log=_log())
    host.review(5, day, _text("a"), role="NONE", log=_log())
    assert _in_the_retro(await host.answers()) == {
        "reviews": 6,
        "prs": 4,
        "findings": 8,
        "accepted": 3,
        "not_accepted": 2,
        "noise_rate": 0.4,
        "unanswered": 2,
        "unread": 1,
        "usd": 12.0,
        "usd_per_pr": 6.0,
        "cost_unknown": 2,
        "too_recent": 1,
        "not_counted": 1,
    }


@pytest.mark.anyio
async def test_without_an_answer_or_a_cost_the_retro_gives_null_and_not_zero(host):
    host.review(1, START + timedelta(days=1), _text("a", "b"))
    counted = _in_the_retro(await host.answers())
    assert [counted[k] for k in ("accepted", "not_accepted", "unanswered")] == [0, 0, 1]
    assert [counted[k] for k in ("noise_rate", "usd", "usd_per_pr")] == [None] * 3
    assert _in_the_retro(None) == {"not_read": "this run has no pr-reviews.json"}
    assert _in_the_retro({"failed": "gh is not installed"}) == {"not_read": "gh is not installed"}


@pytest.mark.anyio
@pytest.mark.parametrize("role", ["NONE", "CONTRIBUTOR", "FIRST_TIME_CONTRIBUTOR", None])
async def test_a_copied_review_by_somebody_without_a_role_changes_only_how_many_did_not_count(host, role):
    day = START + timedelta(days=1)
    for pr, real in enumerate(("OWNER", "MEMBER", "COLLABORATOR"), 1):
        _tick(host.review(pr, day, _text("a", "b"), role=real, log=_log()), "F1", "I have answered")
    before = _in_the_retro(await host.answers())
    assert (before["reviews"], before["accepted"], before["usd"]) == (3, 3, 12.0)
    for made in list(host.comments):
        host.comments.append({**made, "author_association": role, "html_url": f"{made['html_url']}0"})
    _tick(host.review(9, day, _text("a"), role=cast(str, role), log=_log()), "I have answered")
    after = _in_the_retro(await host.answers())
    assert after.pop("not_counted") == 4 and before.pop("not_counted") == 0
    assert after == before
