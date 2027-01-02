"""Post a pull-request comment whose last line names the Claude Code session that wrote it.

The marker is `<!-- shipyard:agent session=<uuid> -->`, a hidden HTML comment appended here after a
blank line, so it renders as nothing and a reader anchors on the body's final line with `MARKER_RE`.
This module writes it and a caller never does: a body already carrying one is refused.

The session is an argument, never this process's environment: the server this runs in outlives a
`/clear`, so its own environment can name a session the caller has already left. A caller passes the
value its own Bash tool prints for `$CLAUDE_CODE_SESSION_ID`, and the `pr_session_guard` hook checks it
against the live session before the call arrives here.

Every post is read back: the body the code host stored must equal the body sent, or this raises.
"""

from __future__ import annotations

import json
import re
import subprocess
from typing import Any

from .. import config, secrets
from ..tracker import TrackerError

MARKER_RE = re.compile(
    r"^<!-- shipyard:agent session=(?P<session>[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}) -->\Z",
    re.M,
)
"""Matches the marker only as the body's last line; `MARKER_RE.search(body)['session']` is the writer's session."""

TIMEOUT_SECONDS = 30
BODY_LIMIT = 65_536
"""The longest comment the code host takes, the marker included. It documents none and names this one in its refusal."""

# Without `@`: a URL may carry a credential before its host, and this one goes into messages.
PR_URL = re.compile(r"https://(?P<host>[^/\s@]+)/(?P<owner>[^/\s@]+)/(?P<repo>[^/\s@]+)/pull/(?P<n>\d+)/?")
_SESSION = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
ANY_MARKER = re.compile(r"<!--\s*shipyard:agent\b", re.I)
_MAY_BE_POSTED = (
    "; the comment may already be posted, so look for this session's shipyard:agent marker on the pull request "
    "before posting again"
)
_REFUSED = re.compile(r"4(?!08|25|29)\d\d")
"""The status of an answer after which nothing was written: not one that only says to try later."""


class CommentError(TrackerError):
    """A pull-request comment was refused before posting, or the post itself failed or did not verify."""

    def __init__(self, message: str, *, refused: bool = False, posted: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.refused = refused
        self.posted = posted
        """What `post` would have returned, when the comment stands and only its stored body differs."""


def checked_url(pr_url: str) -> re.Match[str]:
    """The `host`, `owner`, `repo` and number `n` of a pull request's URL. Raises `CommentError` for any other text."""
    match = PR_URL.fullmatch(pr_url)
    if match is None:
        raise CommentError("`pr_url` is not a pull request URL: https://<host>/<owner>/<repo>/pull/<n>")
    return match


def checked(pr_url: str, session: str) -> re.Match[str]:
    """As `checked_url`, and it refuses a `session` that is no session's id."""
    match = checked_url(pr_url)
    if not _SESSION.fullmatch(session):
        raise CommentError(
            f'session {session!r} is not a lowercase UUID; pass what `echo "$CLAUDE_CODE_SESSION_ID"` prints'
        )
    return match


def signed(body: str, session: str) -> str:
    """`body` with the session marker as its last line."""
    return f"{body.rstrip()}\n\n<!-- shipyard:agent session={session} -->"


def post(pr_url: str, body: str, session: str, reply_to: int | None = None) -> dict[str, Any]:
    """Post `body` plus the session marker on the pull request at `pr_url`, and verify what was stored.

    `pr_url` is `https://<host>/<owner>/<repo>/pull/<n>`; anything else is refused. `session` must be a
    lowercase UUID. With `reply_to`, the comment is a reply in the thread of that review comment id, a
    reply's id included; without it, a top-level comment. Returns `{url, id, session}` for the comment
    created. Raises `CommentError` on a refused argument, a `pr_url` whose number is not a pull request, a
    missing or failing `gh`, or a stored body that differs from the one sent.
    """
    match = checked(pr_url, session)
    if ANY_MARKER.search(body):
        raise CommentError("the body already carries a shipyard:agent marker; this tool writes it, never the caller")
    if not body.strip():
        raise CommentError("the body is empty")
    if reply_to is not None and reply_to < 1:
        raise CommentError(f"reply_to {reply_to!r} is not a review comment id")
    full = signed(body, session)
    host, owner, repo, number = match["host"], match["owner"], match["repo"], match["n"]
    if reply_to is None:
        call(host, f"repos/{owner}/{repo}/pulls/{number}")
        endpoint = f"repos/{owner}/{repo}/issues/{number}/comments"
    else:
        replied = call(host, f"repos/{owner}/{repo}/pulls/comments/{reply_to}")
        if not str(replied.get("pull_request_url", "")).endswith(f"/pulls/{number}"):
            raise CommentError(
                f"review comment {reply_to} is not on pull request {number}; take reply_to from this pull request's"
                " review comments"
            )
        thread = replied.get("in_reply_to_id") or reply_to
        endpoint = f"repos/{owner}/{repo}/pulls/{number}/comments/{thread}/replies"
    try:
        created = call(host, endpoint, {"body": full})
    except CommentError as exc:
        told = "; nothing was posted" if exc.refused else _MAY_BE_POSTED
        raise CommentError(f"{exc}{told}", refused=exc.refused) from None
    posted = {"url": created["html_url"], "id": created["id"], "session": session}
    if created.get("body") != full:
        raise CommentError(
            f"the comment at {created.get('html_url')!r} was stored with a body that differs from the one sent; "
            "correct it with a new comment rather than trusting it",
            posted=posted,
        )
    return posted


def call(host: str, endpoint: str, payload: dict[str, str] | None = None) -> dict[str, Any]:
    """The object with `id` and `html_url` that the code host answers: to a read, or to a post of `payload`.

    Raises `CommentError`, whose `refused` says whether the post certainly wrote nothing.
    """
    stdout = _gh(host, endpoint, payload)
    got = _parsed(stdout, endpoint)
    if not isinstance(got, dict) or "id" not in got or "html_url" not in got:
        raise CommentError(f"gh api {endpoint} returned no object with id and html_url: {scrubbed(str(got))[:200]}")
    return got


def listed(host: str, endpoint: str) -> list[Any]:
    """Every entry of the list at `endpoint`, from all of its pages. Raises `CommentError`."""
    # One entry a line. Whole pages come one after the other or joined, as the version of `gh` has it.
    lines = _gh(host, endpoint, None, "--paginate", "--jq", ".[]").split("\n")
    return [_parsed(line, endpoint) for line in lines if line.strip()]


def _parsed(text: str, endpoint: str) -> Any:
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        raise CommentError(f"gh api {endpoint} returned non-JSON output: {scrubbed(text)[:200]}") from None


def _gh(host: str, endpoint: str, payload: dict[str, str] | None, *options: str) -> str:
    root = config.resolved_root()
    if not root.is_dir():
        raise CommentError(
            f"the repository the configuration resolved against, {root}, is not an existing directory", refused=True
        )
    if payload is None:
        args, sent, stdin = ["gh", "api", "--hostname", host, *options, endpoint], None, subprocess.DEVNULL
    else:
        args = ["gh", "api", "--hostname", host, "--method", "POST", endpoint, "--input", "-"]
        sent, stdin = json.dumps(payload), None
    try:
        # `input=` or `stdin=DEVNULL` keeps the child off the server's stdin, so it never reads JSON-RPC frames.
        proc = subprocess.run(
            args,
            input=sent,
            stdin=stdin,
            capture_output=True,
            text=True,
            check=False,
            timeout=TIMEOUT_SECONDS,
            cwd=root,
        )
    except FileNotFoundError:
        raise CommentError("gh is not installed or not on PATH; install the code host's CLI", refused=True) from None
    except UnicodeDecodeError:
        raise CommentError(f"gh api {endpoint} ran, but what it printed is not UTF-8 text") from None
    except subprocess.TimeoutExpired:
        raise CommentError(f"gh api {endpoint} did not finish within {TIMEOUT_SECONDS}s and was killed") from None
    if proc.returncode != 0:
        statuses = re.findall(r"\bHTTP (\d{3})\b", proc.stderr)
        raise CommentError(
            f"gh api {endpoint} failed (exit {proc.returncode}): {scrubbed(proc.stderr.strip())}",
            refused=bool(statuses) and all(map(_REFUSED.fullmatch, statuses)),
        )
    return proc.stdout


def scrubbed(text: str) -> str:
    """`text` without any credential that this process holds."""
    known = secrets.redactable_vars(extra_words=config.extra_secret_words())
    return secrets.scrub_text(text, known)[0]
