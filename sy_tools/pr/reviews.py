"""An advisory review of any pull request: what it covers, the comment it leaves, its cost log, and who answered it.

`scope` pins the change, `printed` writes the comment and `answers` reads the ticked boxes back for the retro. Anybody
may comment on a public pull request, and can copy a review. So `is_review` decides which comments count, and
`may_hold_cost` where a cost may stand and from where one is believed.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import UTC, datetime, timedelta
import json
import os
from pathlib import Path
import re
import subprocess
from typing import Annotated, Any, Literal

from anyio import to_thread
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import StringConstraints

from .. import config, overlay, records
from ..tracker import CODE_HOST, TrackerAdapter
from . import comment, outcomes, record

LOG_SCHEMA = "shipyard.pr_review.v1"
LOG_TITLE = "Claude Code PR review"
ANSWER_TIME = timedelta(days=7)
"""How long a review waits for its answer before a retro counts it."""
GIT_SECONDS = 300
SKIPPED_SHOWN = 100
"""How many files that the review left out the comment names; a PR can hold thousands."""
OVERLAY = ".shipyard/severity-overlay.yaml"
_HAS_A_ROLE = frozenset({"OWNER", "MEMBER", "COLLABORATOR"})
"""Not `CONTRIBUTOR`, which is anyone with one merged commit."""

_SPEC = {
    "checked": "It was checked against the acceptance checks of the task's spec.",
    "none": "It had no acceptance checks to test against, as no spec for this PR was found.",
    "unreadable": "It had no acceptance checks to test against, as the spec could not be read.",
}
_BOX = r"^[ \t]*[-*+][ \t]+\[([ xX])\][ \t]+"
_FINDING = re.compile(rf"{_BOX}\*\*(F\d+)\*\*", re.MULTILINE)
_ANSWERED = re.compile(rf"{_BOX}\*\*I have answered\*\*", re.MULTILINE)
_COUNT = re.compile(r"^\*\*Findings: (\d{1,4})\.\*\*", re.MULTILINE)
_NO_FINDINGS = re.compile(r"^No findings\.$", re.MULTILINE)


class Finding(records.Strict):
    """One finding of the review, as the gate graded it."""

    severity: Literal["HIGH", "MED", "LOW"]
    at: Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[^\r\n]+:\d+$")]
    what: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class Review(records.Strict):
    """What one review found, as the caller of `pr_comment` gives it."""

    reviewed_sha: Annotated[str, StringConstraints(pattern=r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")]
    spec: Literal["checked", "none", "unreadable"]
    findings: list[Finding]


# --- What to review --------------------------------------------------------------------------------------------------


def scope(pr_url: str) -> dict[str, Any]:
    """Pin the change of the pull request at `pr_url`, and check its head out in a worktree of its own.

    `base_sha` is the merge base with the base commit that the code host recorded, so the diff is the PR's own also
    after a merge, and when its base branch moved or is gone. Returns `tree`, `base_sha`, `head_sha`, `title`, `body`,
    `tickets` (the keys it names, none for a fork), `from_fork`, `public` and `severity_overlay_path`.

    Raises `CommentError` for a PR of another repository, for a diff that is empty or has not as many files as the PR,
    for a malformed severity overlay, and for what git or the code host refuses. No worktree is left then.
    """
    at, pull = comment.checked_url(pr_url), read_pull(pr_url)
    base, head = pull["base"], str(pull["head"]["sha"])
    named = {f"{at['owner']}/{at['repo']}".casefold(), str(base["repo"]["full_name"]).casefold()}
    origin = re.search(r"[:/]([^/\s:]+/[^/\s]+?)(?:\.git)?/?$", _git("remote", "get-url", "origin"))
    if origin is None or origin[1].casefold() not in named:
        raise comment.CommentError(
            f"{pr_url} is a pull request of {base['repo']['full_name']}, and the origin of this checkout is "
            f"{origin[1] if origin else 'not known'}: run the review in a checkout of the pull request's repository"
        )
    _git("fetch", "--no-tags", "origin", f"refs/pull/{at['n']}/head", str(base["sha"]))
    if (fetched := _git("rev-parse", "FETCH_HEAD")) != head:
        raise comment.CommentError(f"the pull request is at {head}, and origin gave {fetched}: call this again")
    base_sha = _merge_base(str(base["sha"]), head)
    changed = len(_git("diff", "-M", "--name-only", base_sha, head).splitlines())
    if not changed or changed != pull["changed_files"]:
        raise comment.CommentError(
            f"the diff {base_sha}..{head} has {changed} files and the pull request {pull['changed_files']}, so it is "
            "not known to be the pull request's own, and no review of it would hold"
        )
    overlay_path = _overlay(str(base["ref"]), str(base["repo"]["default_branch"]), at["n"])
    return {
        "tree": str(_worktree(at["n"], head)),
        "base_sha": base_sha,
        "head_sha": head,
        "title": pull["title"],
        "body": pull["body"] or "",
        "tickets": tickets_of(pull),
        "from_fork": from_fork(pull),
        "public": record.is_public(pull),
        "severity_overlay_path": overlay_path,
    }


def read_pull(pr_url: str) -> dict[str, Any]:
    """The pull request at `pr_url` as the code host describes it. Raises `CommentError`."""
    at = comment.checked_url(pr_url)
    return comment.call(at["host"], f"repos/{at['owner']}/{at['repo']}/pulls/{at['n']}")


def from_fork(pull: Mapping[str, Any]) -> bool:
    """Whether the PR's branch is not known to be in the PR's own repository: a deleted fork is null."""
    head, base = ((pull.get(side) or {}).get("repo") or {} for side in ("head", "base"))
    return not head.get("full_name") or head["full_name"] != base.get("full_name")


def tickets_of(pull: Mapping[str, Any]) -> list[str]:
    """What may be tickets of the PR. None for a fork: whoever sends one picks the ticket that it names."""
    if from_fork(pull):
        return []
    return outcomes.issue_keys(str(pull["title"]), str(pull["head"]["ref"]), pull["body"] or "")


async def ticket(tickets: Iterable[str], adapter: TrackerAdapter | None) -> str | None:
    """The first of `tickets` that the tracker has. None, never an error, when it has none or there is no tracker."""
    if adapter is None:
        return None
    for key in tickets:
        try:
            await adapter.get_issue(key)
            return key
        except (ToolError, config.ConfigError, OSError, ValueError):
            continue  # a branch such as `fix/SHA-256-digest` names no ticket
    return None


def _merge_base(base: str, head: str) -> str:
    try:
        return _git("merge-base", base, head)
    except comment.CommentError as exc:
        shallow = _git("rev-parse", "--is-shallow-repository") == "true"
        fix = ": this checkout is a shallow clone, so run `git fetch --unshallow` in it first" if shallow else ""
        raise comment.CommentError(f"{base} and {head} have no common commit here{fix} ({exc})") from None


def _overlay(branch: str, default: str, number: str) -> str | None:
    """A checked copy of the severity overlay on the base branch, or on the default one when that is gone."""
    if not _git("ls-remote", "--heads", "origin", f"refs/heads/{branch}"):
        branch = default
    _git("fetch", "--no-tags", "origin", f"+refs/heads/{branch}:refs/remotes/origin/{branch}")
    ref = f"refs/remotes/origin/{branch}"
    if not _git("ls-tree", "--full-tree", ref, "--", OVERLAY):
        return None
    text = _git("show", f"{ref}:{OVERLAY}")
    if failures := overlay.check(text):
        raise comment.CommentError(f"origin/{branch}:{OVERLAY} is malformed: {'; '.join(failures)}")
    path = config.repo_scratch_dir() / f"severity-overlay-pr-{number}.yaml"
    path.write_text(f"{text}\n", encoding="utf-8")
    return str(path)


def _worktree(number: str, head: str) -> Path:
    tree = Path(str(config.get("worktree.root"))) / f"pr-review-{number}-{head[:12]}"
    if not tree.exists():
        # The repository's own post-checkout hook is not part of a review.
        _git("-c", f"core.hooksPath={os.devnull}", "worktree", "add", "--detach", str(tree), head)
        return tree
    there = _git("-C", str(tree), "rev-parse", "--show-toplevel", "HEAD").splitlines()
    if there != [str(tree.resolve()), head] or _git("-C", str(tree), "status", "--porcelain", "-uno"):
        raise comment.CommentError(f"{tree} is there already and is not a clean checkout of {head}: remove it first")
    return tree


def _git(*args: str) -> str:
    """What git prints in the repository that the configuration resolved against. Raises `CommentError`."""
    try:
        done = subprocess.run(
            ["git", *args],
            cwd=config.resolved_root(),
            capture_output=True,
            text=True,
            errors="replace",
            check=False,
            timeout=GIT_SECONDS,
            stdin=subprocess.DEVNULL,  # the server's own carries protocol frames
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise comment.CommentError(f"git {args[0]} did not run to its end: {type(exc).__name__}") from None
    if done.returncode != 0:
        said = comment.scrubbed(done.stderr.strip())
        raise comment.CommentError(f"git {args[0]} failed (exit {done.returncode}): {said}")
    return done.stdout.strip()


# --- The comment and its log -----------------------------------------------------------------------------------------


def printed(review: Review, body: str, *, fork: bool) -> str:
    """The comment for `review`, with a box for each finding and a last one that says the boxes are an answer.

    Raises ValueError for a `body` that would hide the boxes or that holds one itself.
    """
    if any(pattern.search(body) for pattern in (_FINDING, _ANSWERED, _COUNT)):
        raise ValueError("`body` holds a box or a count of findings, which only the tool writes: give `findings`")
    probe = "boxes below"
    if records.left_open(body) or [probe] != records.blocks(f"{body}\n\n```\n{probe}\n```")[-1:]:
        raise ValueError("`body` leaves HTML or a code fence open, which would hide the boxes below it: close it")
    about = [f"Reviewed commit: `{review.reviewed_sha}`.", _SPEC[review.spec]]
    if fork:
        about.append("This PR comes from a fork, so the reviewer was told to run no code from it.")
    parts = [
        outcomes.REVIEW_HEADING,
        "This is advice from an agent. It approves nothing, asks for no change and blocks nothing.",
        " ".join(about),
        _left_out(review.reviewed_sha),
        body.strip(),
    ]
    if review.findings:
        boxes = [
            f"- [ ] **F{n}** {found.severity} {_code(found.at)}: {' '.join(found.what.split())}"
            for n, found in enumerate(review.findings, 1)
        ]
        boxes.append("- [ ] **I have answered**: what has no tick above is a finding that I do not accept.")
        parts += [f"**Findings: {len(review.findings)}.** Tick each one that you accept, then the last box."]
        parts += ["\n".join(boxes)]
    else:
        parts.append("No findings.")
    return "\n\n".join(filter(None, parts))


def log(
    review: Review,
    *,
    at: datetime,
    pr_url: str,
    comment_url: str | None,
    session: str,
    tokens: dict[str, dict[str, int]] | None,
) -> dict[str, Any]:
    """What a review cost and found, for the retro. `comment_url` is null in a log that stands in its own comment."""
    return {
        "schema": LOG_SCHEMA,
        "at": at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "pr_url": pr_url,
        "comment_url": comment_url,
        "session": session,
        "reviewed_sha": review.reviewed_sha,
        "spec": review.spec,
        "findings": [{"id": f"F{n}", "severity": found.severity} for n, found in enumerate(review.findings, 1)],
        "tokens": tokens,
    }


def is_review(entry: Mapping[str, Any]) -> bool:
    """Whether a comment, as the code host lists it, is an advisory review by somebody with a role in the repository.

    Anyone can copy the heading and the marker.
    """
    return entry.get("author_association") in _HAS_A_ROLE and _looks_like_one(_text(entry))


def last_review(pr_url: str, session: str) -> str | None:
    """When `session` last left a review on the pull request at `pr_url`. Raises `CommentError`."""
    at = comment.checked_url(pr_url)
    listed = comment.listed(at["host"], f"repos/{at['owner']}/{at['repo']}/issues/{at['n']}/comments?per_page=100")
    own = (entry["created_at"] for entry in listed if is_review(entry) and _session(_text(entry)) == session)
    return max(own, default=None)


def may_hold_cost(public: bool | None) -> bool:
    """Whether a cost log may be written to a place, or believed when read there: only where not everybody can read.

    `public` is None when that is not known. It holds for a ticket only when `tickets_of` gives it.
    """
    return public is False


def _left_out(head: str) -> str:
    """A sentence on the files that the review's bundle skipped; empty when it skipped none."""
    try:
        path = config.repo_scratch_dir() / f"review-bundle-{head[:12]}" / "metadata.json"
        files = json.loads(path.read_text(encoding="utf-8"))["files"]
        skipped = [str(each["path"]) for each in files if each["skip"]]
    except (OSError, ValueError, KeyError, TypeError, config.ConfigError):
        return "Files may have been left out of this review: the list of them is missing."
    if not skipped:
        return ""
    more = f" and {len(skipped) - SKIPPED_SHOWN} more" if len(skipped) > SKIPPED_SHOWN else ""
    return f"Not reviewed, as generated, lock or binary files: {', '.join(map(_code, skipped[:SKIPPED_SHOWN]))}{more}."


def _code(text: str) -> str:
    """`text` from outside as one span of code, which no character in it can end."""
    return f"`{records.shown(text, records.LONG).replace('`', chr(39))}`"


# --- The answers -----------------------------------------------------------------------------------------------------


async def answers(
    repos: Iterable[str], window: tuple[datetime, datetime], adapter: TrackerAdapter | None
) -> dict[str, Any]:
    """Every advisory review of `repos` (`owner/name`) that a retro over `window`, `[start, end)`, has to know of.

    `reviews` holds those made from `ANSWER_TIME` before the window to its end. One made in its last `ANSWER_TIME`
    is only `too_recent`: a window that starts at `end` has it again, with its late answer. The cut is at the window's
    end and never at the time of reading, or a late retro would count what the next one counts again.

    Each other review has `findings` and `ticked` (ids), `answered` (null without findings) or `unread` when its boxes
    are damaged, and `tokens`, null with a `tokens_reason` when no cost log that `may_hold_cost` allows is found.
    `not_counted` is how many comments look like a review and are none, by `is_review`.

    Raises `CommentError` when a repository's comments cannot be listed.
    """
    start, end = (edge.astimezone(UTC) for edge in window)
    host = os.environ.get("GH_HOST") or CODE_HOST
    since = (start - ANSWER_TIME).strftime("%Y-%m-%dT%H:%M:%SZ")
    costs, found, not_counted = _Costs(host, adapter), [], 0
    for repo in repos:
        listed = await to_thread.run_sync(
            comment.listed, host, f"repos/{repo}/issues/comments?since={since}&per_page=100"
        )
        for entry in listed:
            text, created = _text(entry), datetime.fromisoformat(entry["created_at"])
            # `since` goes by the time of the last edit.
            if not _looks_like_one(text) or not start - ANSWER_TIME <= created < end:
                continue
            url = str(entry["html_url"])
            pr_url = url.partition("#")[0]
            if not is_review(entry) or not comment.PR_URL.fullmatch(pr_url):
                not_counted += 1
                continue
            made = {"url": url, "pr_url": pr_url, "created_at": entry["created_at"]}
            if created >= end - ANSWER_TIME:
                found.append({**made, "too_recent": True})
                continue
            found.append({**made, **_boxes(text), **await costs.of(repo, url, pr_url, text)})
    return {"reviews": found, "not_counted": not_counted}


class _Costs:
    """The cost of reviews, each pull request and ticket read once."""

    def __init__(self, host: str, adapter: TrackerAdapter | None) -> None:
        self._host, self._adapter = host, adapter
        self._pulls: dict[str, dict[str, Any] | str] = {}
        self._threads: dict[str, list[dict[str, Any]] | str] = {}

    async def of(self, repo: str, url: str, pr_url: str, text: str) -> dict[str, Any]:
        """The `tokens` of the review `text` at `url`, or null and why."""
        pull = await self._pull(repo, pr_url)
        if isinstance(pull, str):
            return {"tokens": None, "tokens_reason": pull}
        if may_hold_cost(record.is_public(pull)) and (own := _logs(text)):
            return _tokens(own[-1])
        why = ["no cost log that counts was found"]
        for key in tickets_of(pull):
            thread = await self._thread(key)
            if isinstance(thread, str):
                why.append(f"{key}: {thread}")
                continue
            logs = [log for each in thread for log in _logs(_text(each)) if log.get("comment_url") == url]
            if logs:
                return _tokens(logs[-1])
        return {"tokens": None, "tokens_reason": "; ".join(why)}

    async def _pull(self, repo: str, pr_url: str) -> dict[str, Any] | str:
        if pr_url not in self._pulls:
            try:
                number = pr_url.rpartition("/")[2]
                self._pulls[pr_url] = await to_thread.run_sync(comment.call, self._host, f"repos/{repo}/pulls/{number}")
            except comment.CommentError as exc:
                self._pulls[pr_url] = str(exc)
        return self._pulls[pr_url]

    async def _thread(self, key: str) -> list[dict[str, Any]] | str:
        """The comments of a ticket whose cost logs count, or why there are none."""
        if key not in self._threads:
            self._threads[key] = await self._read(key)
        return self._threads[key]

    async def _read(self, key: str) -> list[dict[str, Any]] | str:
        if self._adapter is None:
            return "no tracker is set up"
        if not may_hold_cost(await self._adapter.is_public(key)):
            return "it is, or may be, public"
        try:
            return (await self._adapter.read_comments(key))["comments"]
        except (ToolError, config.ConfigError, OSError, ValueError) as exc:
            return f"it cannot be read: {exc}"


def _text(entry: Mapping[str, Any]) -> str:
    # A comment edited in a browser comes back with CRLF line ends.
    return str(entry.get("body") or "").replace("\r\n", "\n").rstrip()


def _session(text: str) -> str | None:
    marker = comment.MARKER_RE.search(text)
    return marker["session"] if marker else None


def _looks_like_one(text: str) -> bool:
    return outcomes.opens_review(text) and _session(text) is not None


def _boxes(text: str) -> dict[str, Any]:
    marks, done, count = _FINDING.findall(text), _ANSWERED.findall(text), _COUNT.findall(text)
    if not (marks or done or count) and _NO_FINDINGS.search(text):
        return {"findings": [], "ticked": [], "answered": None}
    ids = [name for _, name in marks]
    if len(done) != 1 or len(count) != 1 or not ids or ids != [f"F{n + 1}" for n in range(int(count[0]))]:
        return {"findings": [], "ticked": [], "answered": None, "unread": True}
    return {"findings": ids, "ticked": [name for mark, name in marks if mark != " "], "answered": done[0] != " "}


def _logs(text: str) -> list[dict[str, Any]]:
    """Each cost log among the fenced blocks of a comment."""
    parsed = (records.as_json(block) for block in records.blocks(text))
    return [each for each in parsed if isinstance(each, dict) and each.get("schema") == LOG_SCHEMA]


def _tokens(log: Mapping[str, Any]) -> dict[str, Any]:
    tokens = log.get("tokens")
    if not tokens:
        return {"tokens": None, "tokens_reason": "its cost was not known when it was logged"}
    if not isinstance(tokens, dict) or not all(
        isinstance(counts, dict) and all(type(count) is int and count >= 0 for count in counts.values())
        for counts in tokens.values()
    ):
        return {"tokens": None, "tokens_reason": "its cost log is damaged"}
    return {"tokens": tokens}
