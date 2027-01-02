"""Offline tests for the GitHub adapter: the `gh` transport is replaced, never invoked.

The verbs are awaited, but the sync helpers still call `subprocess.run`, so monkeypatching
`adapter.subprocess` intercepts every `gh` call from the worker thread the verb offloads to.
"""

from __future__ import annotations

import itertools
import json
from pathlib import Path
import subprocess
import threading

import pytest

from sy_tools import report_ledger, server
from sy_tools.tests.test_records import BAIL, _body, _record
from sy_tools.tests.test_report_ledger import FIRST
from sy_tools.tests.test_server import (
    BAIL_AGENT,
    BAIL_HUMAN,
    BAIL_ID,
    BAIL_RECORD,
    HTML_LINES,
    KEPT_LINES,
    LOSSY_LINES,
    SHIP_PLAN_AGENT,
    SHIP_PLAN_HUMAN,
    bail_record,
    check_two_uploads_of_one_filename,
    resolves_bail_lines,
    written_half,
)
from sy_tools.tracker import TIMEOUT_SECONDS, TrackerError
from sy_tools.tracker.github import adapter

GIST_URL = "https://gist.github.com/octocat/abc123"
GIST_ID = "abc123"
OTHER_GIST_URL = "https://gist.github.com/octocat/def456"
ARTIFACT_NAME = "AM-1-transcript.txt"
ARTIFACT_TEXT = "already sanitised\n"
COMMENT_URL = "https://github.com/octocat/repo/issues/7#issuecomment-1"
REPO = "octocat/repo"
HOST = "github.com"
PROJECT = "@me/3"
CANARY = "canary-value-not-for-logs"
"""A planted value that must never appear in a message, kept out of this process's environment.

`_safe` redacts what this process holds, so a canary in the environment proves nothing about a value
that arrives from configuration: the userinfo strip could be deleted and the assertion would still pass.
"""
ISSUE_URL = "https://github.com/octocat/repo/issues/7"
PARENT_URL = "https://github.com/octocat/repo/issues/5"
CHILD_URL = "https://github.com/octocat/repo/issues/9"
BLOCKER_URL = "https://github.com/octocat/repo/issues/4"
TITLE = "Do the thing"
COLUMNS = {
    "columns.backlog": "Backlog",
    "columns.ready": "Ready",
    "columns.in_progress": "In Progress",
    "columns.in_review": "In review",
    "columns.done": "Done",
}
PROJECT_VIEW = {"id": "PVT_1", "number": 3, "title": "Shipyard"}
REPO_ARGS = ["--repo", REPO]
OWNER_ARGS = ["3", "--owner", "@me", "--format", "json"]
REPO_VIEW_ARGS = ["--json", "nameWithOwner", "-q", ".nameWithOwner"]


@pytest.fixture
def anyio_backend() -> str:
    """The single event loop implementation these tests run on; required by anyio's plugin."""
    return "asyncio"


@pytest.fixture(autouse=True)
def _no_account_kept_from_another_test() -> None:
    """Forget who this account is, which the adapter keeps for the life of the process."""
    adapter._own_login.cache_clear()


_NO_LINKS = {"relatesTo": {"totalCount": 0, "nodes": []}, "duplicateOf": None}


class _FakeSubprocess:
    """Stands in for the `subprocess` module inside the adapter: records argv, replays results."""

    def __init__(self, *results: tuple[int, str, str]) -> None:
        self.results = list(results)
        self.calls: list[list[str]] = []
        self.kwargs: list[dict[str, object]] = []
        self.threads: list[int] = []
        self.graphql: tuple[int, str, str] = _json({"data": {"repository": {"issue": _NO_LINKS}}})
        self.PIPE = subprocess.PIPE
        self.DEVNULL = subprocess.DEVNULL
        self.TimeoutExpired = subprocess.TimeoutExpired

    def run(self, argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        self.calls.append(list(argv))
        self.kwargs.append(dict(kwargs))
        self.threads.append(threading.get_ident())
        if argv[1:3] == ["api", "graphql"]:
            code, out, err = self.graphql
            return subprocess.CompletedProcess(argv, code, out, err)
        assert self.results, f"unexpected extra gh call: {argv}"
        code, out, err = self.results.pop(0)
        return subprocess.CompletedProcess(argv, code, out, err)


class _BoardReads(_FakeSubprocess):
    """A fake board-filtered search: the board, its fields, then one `issue view` per candidate.

    `gh issue list` is refused outright, because both of its bounds drop board items invisibly — its own
    `--limit` hides anything older than the newest rows, and behind `--search` the Search API caps at 1,000
    rows with nothing in the `--json` output to say so. `resolved_repo` is what `gh repo view` answers, a
    slug being a reference `gh` resolved and `""` one it refused; `fields` is how a test drifts a board
    option away from the configured column names.
    """

    def __init__(
        self, items: dict, views: dict[str, dict], *, resolved_repo: str = REPO, fields: dict | None = None
    ) -> None:
        super().__init__()
        self._items = items
        self._views = views
        self._resolved_repo = resolved_repo
        self._fields = fields if fields is not None else _board_fields()

    def run(self, argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        self.calls.append(list(argv))
        self.kwargs.append(dict(kwargs))
        self.threads.append(threading.get_ident())
        args = argv[1:]
        if args[:2] == ["repo", "view"]:
            if not self._resolved_repo:
                return subprocess.CompletedProcess(argv, 1, "", "argument error: invalid path")
            return subprocess.CompletedProcess(argv, 0, f"{self._resolved_repo}\n", "")
        if args[:2] == ["project", "item-list"]:
            payload: object = self._items
        elif args[:2] == ["project", "view"]:
            payload = PROJECT_VIEW
        elif args[:2] == ["project", "field-list"]:
            payload = self._fields
        elif args[:2] == ["issue", "view"]:
            payload = self._views[args[2]]
        else:
            raise AssertionError(f"a board filter may read only the board, its fields and its items: {argv}")
        return subprocess.CompletedProcess(argv, 0, json.dumps(payload), "")


def _install(monkeypatch: pytest.MonkeyPatch, *results: tuple[int, str, str]) -> _FakeSubprocess:
    fake = _FakeSubprocess(*results)
    monkeypatch.setattr(adapter, "subprocess", fake)
    return fake


def _configure(monkeypatch: pytest.MonkeyPatch, **overrides: object) -> None:
    """Patch the config every board-touching verb reads, overriding named keys.

    A config path is not a valid keyword name, so callers pass overrides as `**{"tracker_config.repo": ...}`.
    """
    values: dict[str, object] = {
        **COLUMNS,
        "columns.ready_to_spec": None,
        "tracker_config.project": PROJECT,
        "tracker_config.repo": REPO,
        **overrides,
    }
    original = adapter.config.get

    def fake_get(path: str, *, default: object = adapter.config._UNSET, repo: str = "") -> object:
        return values[path] if path in values else original(path, default=default, repo=repo)

    monkeypatch.setattr(adapter.config, "get", fake_get)


@pytest.fixture
def board(monkeypatch: pytest.MonkeyPatch) -> None:
    """The config every board-touching verb reads: this repo's column names, the board and the repo.

    One fixture rather than per-test patching: the `gh` call sequence a verb makes depends on these values.
    """
    _configure(monkeypatch)


def _json(payload: object) -> tuple[int, str, str]:
    """One queued `gh` result whose stdout is `payload` as JSON."""
    return (0, json.dumps(payload), "")


def _repo_view(slug: str = REPO) -> tuple[int, str, str]:
    """The queued `gh repo view` answer a board-filtered search resolves its repository through."""
    return (0, f"{slug}\n", "")


def _fields(
    *,
    status_options: tuple[str, ...] = ("Backlog", "In progress", "Done"),
    type_options: tuple[str, ...] = ("Epic", "Task"),
) -> dict:
    """A `field-list` payload: two single-selects plus a text field that must be ignored."""
    return {
        "fields": [
            {
                "id": "F_status",
                "name": "Status",
                "options": [{"id": f"o_{name.split()[-1].lower()}", "name": name} for name in status_options],
            },
            {
                "id": "F_type",
                "name": "Type",
                "options": [{"id": f"o_{name.lower()}", "name": name} for name in type_options],
            },
            {"id": "F_title", "name": "Title", "type": "ProjectV2Field"},
        ]
    }


def _board_fields(**overrides: tuple[str, ...]) -> dict:
    """The `field-list` a correctly configured board answers with: a column per configured name.

    `overrides` drifts one option away from the config, which is what a board-filtered search checks against.
    """
    return _fields(**{"status_options": tuple(COLUMNS.values()), **overrides})


def _resolution() -> tuple[tuple[int, str, str], ...]:
    """The two queued `gh` results a board resolution costs: the project, then its fields."""
    return (_json(PROJECT_VIEW), _json(_board_fields()))


def _content(number: int, url: str, kind: str | None) -> dict:
    """A card's `content`, carrying the `Issue`/`PullRequest`/`DraftIssue` type `gh` reports.

    `kind=None` omits the key: the malformed case, a card with a URL but no type to classify it by.
    """
    content: dict[str, object] = {"number": number, "title": TITLE, "url": url}
    return content if kind is None else {**content, "type": kind}


def _items(
    *, status: str = "Backlog", issue_type: str = "Task", present: bool = True, kind: str | None = "Issue"
) -> dict:
    """An `item-list` payload holding the issue under test, or an empty board."""
    if not present:
        return {"items": [], "totalCount": 0}
    item = {"id": "ITEM_1", "status": status, "type": issue_type, "content": _content(7, ISSUE_URL, kind)}
    return {"items": [item], "totalCount": 1}


def _board_items(
    urls: list[str], *, status: str = "Ready", issue_type: str = "Task", kinds: list[str | None] | None = None
) -> dict:
    """A board holding one item per URL, all in one column: what a queue query is really asked about."""
    return {
        "items": [
            {
                "id": f"ITEM_{number}",
                "status": status,
                "type": issue_type,
                "content": _content(number, url, kind),
            }
            for number, (url, kind) in enumerate(
                zip(urls, kinds if kinds is not None else ["Issue"] * len(urls), strict=True), start=1
            )
        ],
        "totalCount": len(urls),
    }


def _links_reply(related: list[str] | None = None, duplicate_of: str | None = None, total: int | None = None) -> tuple:
    nodes = [{"number": int(u.rsplit("/", 1)[-1]), "url": u} for u in related or []]
    node = {"relatesTo": {"totalCount": len(nodes) if total is None else total, "nodes": nodes}}
    node["duplicateOf"] = {"number": 3, "url": duplicate_of} if duplicate_of else None
    return _json({"data": {"repository": {"issue": node}}})


def _issue_view() -> dict:
    """A `gh issue view --json` payload with every relation the canonical read reports."""
    return {
        "number": 7,
        "title": TITLE,
        "body": "## Context\n\nMarkdown in, Markdown out.\n",
        "url": ISSUE_URL,
        "labels": [{"name": "shipyard"}, {"name": "bug"}],
        "parent": {"number": 5, "url": PARENT_URL, "title": "The epic"},
        "subIssues": {"nodes": [{"number": 9, "url": CHILD_URL}], "totalCount": 1},
        "blockedBy": {"nodes": [{"number": 4, "url": BLOCKER_URL}], "totalCount": 1},
        "comments": [
            {
                "id": "IC_1",
                "url": COMMENT_URL,
                "author": {"login": "octocat"},
                "createdAt": "2026-07-31T00:00:00Z",
                "body": "a note",
            }
        ],
        "assignees": [],
    }


def _list_row(number: int = 7, url: str = ISSUE_URL) -> dict:
    """The same issue as `gh issue list` reports it: the shared keys only."""
    return {
        "number": number,
        "title": TITLE,
        "url": url,
        "labels": [{"name": "shipyard"}, {"name": "bug"}],
        "parent": {"number": 5, "url": PARENT_URL},
    }


def _artifact(tmp_path: Path) -> Path:
    path = tmp_path / ARTIFACT_NAME
    path.write_text(ARTIFACT_TEXT, encoding="utf-8")
    return path


def _artifact_comment(filename: str = ARTIFACT_NAME, gist_url: str = GIST_URL, comment_id: str = "IC_1") -> dict:
    """One artifact comment as `gh issue view --json comments` reports it, worded literally.

    Spelled out rather than built from `adapter.ARTIFACT_COMMENT`: that comment is this tracker's entire
    index of which gist holds which artifact, so a rewording the resolver's pattern no longer matches has to
    fail here rather than leave every lifecycle verb reporting an issue as having no artifacts.
    """
    return {
        "id": comment_id,
        "author": {"login": "octocat"},
        "createdAt": "2026-07-31T00:00:00Z",
        "body": f"Shipyard artifact `{filename}`: {gist_url}\n\nSecret gist — reachable only from this link.",
    }


def _happy_path(secret: bool = True) -> tuple[tuple[int, str, str], ...]:
    return (
        (0, f"{GIST_URL}\n", ""),
        (0, json.dumps({"id": "abc123", "public": not secret}), ""),
        (0, f"{COMMENT_URL}\n", ""),
    )


@pytest.mark.anyio
async def test_attach_artifact_gists_the_file_then_links_it_from_a_comment(tmp_path, monkeypatch):
    fake = _install(monkeypatch, *_happy_path())
    path = _artifact(tmp_path)

    evidence = await adapter.GithubAdapter().attach_artifact("1", path)

    create, verify, comment = fake.calls
    assert create[:3] == ["gh", "gist", "create"], create
    assert str(path) in create, "the gist must be created from the artifact file itself"
    assert verify[:3] == ["gh", "api", "gists/abc123"], "privacy must be re-read, not assumed"
    assert comment[:4] == ["gh", "issue", "comment", "1"], comment
    body = comment[comment.index("--body") + 1]
    assert GIST_URL in body, "the comment must carry the gist URL, or the artifact is undiscoverable"
    assert evidence["gist_url"] == GIST_URL, "evidence must report the URL the transport produced"
    assert evidence["comment_url"] == COMMENT_URL, "evidence must report the comment the write returned"


@pytest.mark.anyio
async def test_the_blocking_gh_work_runs_off_the_event_loop_thread(tmp_path, monkeypatch):
    """The offload must be real: `gh` blocks, so it may not block the loop that serves other calls."""
    fake = _install(monkeypatch, *_happy_path())

    await adapter.GithubAdapter().attach_artifact("1", _artifact(tmp_path))

    loop_thread = threading.get_ident()
    assert fake.threads, "no gh call was recorded, so nothing was proved about where it ran"
    assert all(ident != loop_thread for ident in fake.threads), (
        f"gh ran on the event loop thread ({loop_thread}); the verb is async in name only and a "
        f"slow attachment would block every other tool call. Observed: {fake.threads}"
    )


@pytest.mark.anyio
async def test_the_gist_is_never_created_public(tmp_path, monkeypatch):
    fake = _install(monkeypatch, *_happy_path())

    await adapter.GithubAdapter().attach_artifact("1", _artifact(tmp_path))

    assert "--public" not in fake.calls[0], (
        "gh gists are secret by default; passing --public would publish the transcript irrevocably"
    )


@pytest.mark.anyio
async def test_a_gist_that_reads_back_public_is_refused_before_any_comment(tmp_path, monkeypatch):
    fake = _install(monkeypatch, *_happy_path(secret=False))

    with pytest.raises(TrackerError, match="public"):
        await adapter.GithubAdapter().attach_artifact("1", _artifact(tmp_path))

    assert len(fake.calls) == 2, "a public gist must not be linked from the work item"


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("result", "reason"),
    [((0, "", ""), "empty output"), ((1, "", "HTTP 422"), "non-zero exit")],
)
async def test_a_failed_gist_call_is_never_a_silent_success(tmp_path, monkeypatch, result, reason):
    fake = _install(monkeypatch, result)

    with pytest.raises(TrackerError):
        await adapter.GithubAdapter().attach_artifact("1", _artifact(tmp_path))

    assert len(fake.calls) == 1, f"{reason} must stop the attachment, not fall through to a comment"


@pytest.mark.anyio
@pytest.mark.parametrize("name", ["back`tick.txt", "new\nline.txt"], ids=["backtick", "newline"])
@pytest.mark.parametrize("verb", ["attach_artifact", "attachment_update"])
async def test_a_filename_the_artifact_index_cannot_hold_is_refused_before_the_upload(
    tmp_path, monkeypatch, board, name, verb
):
    """The linking comment is this tracker's whole artifact index, and it has no escaping to spend.

    `ARTIFACT_LINK` reads the filename back from between backticks on one line, so either character breaks
    the round trip silently: the upload reports success, the next `attachment-update` matches nothing and
    uploads a second gist beside the first, and `attachment-download` reports no artifacts at all. Both are
    legal in a POSIX filename, and the refusal must land before a gist exists to be orphaned.
    """
    hostile = tmp_path / name
    hostile.write_text(ARTIFACT_TEXT, encoding="utf-8")
    fake = _install(monkeypatch)

    with pytest.raises(TrackerError, match="backtick or a newline"):
        await getattr(adapter.GithubAdapter(), verb)("7", hostile)

    assert fake.calls == [], f"the name must be refused before anything is uploaded or commented: {fake.calls}"


@pytest.mark.anyio
@pytest.mark.parametrize("verb", ["attach_artifact", "attachment_update"])
async def test_a_payload_the_artifact_store_cannot_hold_is_refused_before_the_upload(
    tmp_path, monkeypatch, board, verb
):
    """A gist holds text, so bytes that do not decode have no representation there for either verb to write.

    `attachment_update` has to decode the file anyway to compare it against the read-back, and while that
    decode was the only refusal, `attach_artifact` was free to hand the same bytes to `gh gist create` and
    link whatever came back: an upload reporting success over an artifact no later read can reproduce. The
    check belongs to `_checked_artifact` for that reason, and both verbs must fail before any `gh` call.
    """
    payload = tmp_path / ARTIFACT_NAME
    payload.write_bytes(b"\x89\xff")
    fake = _install(monkeypatch)

    with pytest.raises(TrackerError, match="not UTF-8 text"):
        await getattr(adapter.GithubAdapter(), verb)("7", payload)

    assert fake.calls == [], f"the payload must be refused before anything is uploaded or commented: {fake.calls}"


@pytest.mark.anyio
async def test_a_credential_in_command_output_never_reaches_the_error_message(tmp_path, monkeypatch):
    monkeypatch.setenv("SHIPYARD_TEST_TOKEN", "s3cr3t-value-not-for-logs")
    _install(monkeypatch, (1, "", "bad credentials: s3cr3t-value-not-for-logs"))

    with pytest.raises(TrackerError) as raised:
        await adapter.GithubAdapter().attach_artifact("1", _artifact(tmp_path))

    assert "s3cr3t-value-not-for-logs" not in str(raised.value), "a held credential leaked into an error"


@pytest.mark.anyio
async def test_a_credential_in_the_command_arguments_never_reaches_the_error_message(monkeypatch, board):
    """The argv is interpolated into failures too, and `--body` carries whatever the caller wrote."""
    monkeypatch.setenv("SHIPYARD_TEST_TOKEN", "s3cr3t-value-not-for-logs")
    _install(monkeypatch, (1, "", "HTTP 422"))

    with pytest.raises(TrackerError) as raised:
        await adapter.GithubAdapter().update_issue("7", "token: s3cr3t-value-not-for-logs")

    assert "s3cr3t-value-not-for-logs" not in str(raised.value), "a credential in the argv leaked into an error"


@pytest.mark.anyio
async def test_extra_redaction_words_apply_to_error_messages(tmp_path, monkeypatch):
    """`redaction.extra_words` must redact command output here exactly as on tracker text writes."""
    monkeypatch.setenv("NM_BEARER", "org-secret-value-9f8e7d6c")
    monkeypatch.setattr(adapter.config, "extra_secret_words", lambda: frozenset({"BEARER"}))
    _install(monkeypatch, (1, "", "bad credentials: org-secret-value-9f8e7d6c"))

    with pytest.raises(TrackerError) as raised:
        await adapter.GithubAdapter().attach_artifact("1", _artifact(tmp_path))

    assert "org-secret-value-9f8e7d6c" not in str(raised.value), "an org-named credential leaked"


@pytest.mark.anyio
async def test_preflight_reports_facts_without_the_token(monkeypatch, board):
    status = (
        "github.com\n  ✓ Logged in to github.com account octocat (keyring)\n"
        "  - Token: gho_exampletokenvalue\n  - Token scopes: 'gist', 'project', 'repo'\n"
    )
    fake = _install(monkeypatch, (0, "gh version 2.94.0 (2025-01-01)\n", ""), (0, status, ""), _json(_items()))

    facts = await adapter.GithubAdapter().preflight()

    assert facts["account"] == "octocat" and facts["scopes"] == ["gist", "project", "repo"], facts
    assert "gho_exampletokenvalue" not in json.dumps(facts), "preflight must never return a token"
    assert fake.calls[-1][1:3] == ["project", "item-list"], (
        f"a green preflight has to have read the board it says is reachable: {fake.calls}"
    )


@pytest.mark.anyio
async def test_preflight_fails_a_scoped_token_whose_board_is_not_reachable(monkeypatch, board):
    """A scope is a property of the credential; reachability is a property of the board.

    A token that reports `project` still fails every board write if `tracker_config.project` names a board
    that has been deleted, renamed or made invisible to it, so checking the scope string alone deferred the
    failure to the first real `set-status`. The board is therefore read on this path too.
    """
    fake = _install(
        monkeypatch,
        (0, "gh version 2.96.0 (2025-01-01)\n", ""),
        (0, _auth_status("  - Token scopes: 'gist', 'project', 'repo'\n"), ""),
        (1, "", "Could not resolve to a ProjectV2 with the number 3."),
    )

    with pytest.raises(TrackerError, match="unconfirmed") as raised:
        await adapter.GithubAdapter().preflight()

    message = str(raised.value)
    assert PROJECT in message, f"the failure must name the board that could not be read: {message}"
    assert "tracker_config.project" in message, (
        f"a token that already holds 'project' must be sent to the board, not back to gh auth: {message}"
    )
    assert fake.calls[-1][1:3] == ["project", "item-list"], fake.calls


@pytest.mark.anyio
async def test_no_gh_call_inherits_the_servers_stdin(monkeypatch, board):
    """This process's stdin carries JSON-RPC frames, and a child inherits it by default.

    A `gh` credential helper prompting for input — or anything else `gh` reads a line from — would
    consume a frame the server needed, desynchronising the session exactly as a stray stdout line does.
    """
    fake = _install(monkeypatch, (0, "gh version 2.96.0 (2025-01-01)\n", ""), (0, _auth_status(), ""), _json(_items()))

    await adapter.GithubAdapter().preflight()

    assert fake.kwargs and all(call.get("stdin") == subprocess.DEVNULL for call in fake.kwargs), (
        f"a gh call was handed the server's own stdin: {fake.kwargs}"
    )


def _auth_status(scopes_line: str = "") -> str:
    """`gh auth status` output, with or without the `Token scopes:` line only some tokens produce."""
    return f"github.com\n  ✓ Logged in to github.com account octocat (keyring)\n{scopes_line}"


@pytest.mark.anyio
async def test_preflight_fails_a_token_whose_scopes_lack_project(monkeypatch):
    """A `repo`-only token authenticates and then dies on the first `set-status`.

    That is the half-finished workflow preflight exists to prevent, so the scope it names as required
    is the scope it checks, whenever the scopes are there to check.
    """
    fake = _install(
        monkeypatch,
        (0, "gh version 2.94.0 (2025-01-01)\n", ""),
        (0, _auth_status("  - Token scopes: 'gist', 'repo'\n"), ""),
    )

    with pytest.raises(TrackerError, match="'project' scope") as raised:
        await adapter.GithubAdapter().preflight()

    assert "gh auth" in str(raised.value), f"the failure must say how to fix it: {raised.value}"
    assert len(fake.calls) == 2, "scopes that answer the question must not cost a board read"


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("board_read", "reason"),
    [((0, json.dumps(_items()), ""), "readable"), ((1, "", "HTTP 403 Resource not accessible"), "refused")],
)
async def test_preflight_confirms_a_scopeless_token_by_reading_the_board(monkeypatch, board, board_read, reason):
    """`gh auth status` prints no scopes line for a fine-grained PAT or an App token.

    Those are fully able to write Projects v2, so an absent line must not fail a working setup — but a
    green preflight still has to mean something was checked, so the board is read instead and its
    answer decides. `scopes: None` says which check ran; `[]` would read as "a token with no scopes".
    """
    fake = _install(monkeypatch, (0, "gh version 2.96.0 (2025-01-01)\n", ""), (0, _auth_status(), ""), board_read)

    if reason == "refused":
        with pytest.raises(TrackerError, match="unconfirmed") as raised:
            await adapter.GithubAdapter().preflight()
        assert "gh auth" in str(raised.value), f"the failure must say how to fix it: {raised.value}"
    else:
        facts = await adapter.GithubAdapter().preflight()
        assert facts["authenticated"] is True and facts["account"] == "octocat", facts
        assert facts["scopes"] is None, (
            f"a fabricated or empty scope list hides which check confirmed capability: {facts}"
        )

    assert fake.calls[-1][1:3] == ["project", "item-list"], (
        f"an absent scopes line must be answered by a positive board read: {fake.calls}"
    )


@pytest.mark.anyio
async def test_a_hung_gh_is_bounded_and_becomes_an_actionable_failure(tmp_path, monkeypatch):
    """A `gh` that never returns must not wedge a server that has other calls to serve."""
    fake = _install(monkeypatch, *_happy_path())

    await adapter.GithubAdapter().attach_artifact("1", _artifact(tmp_path))

    assert all(call["timeout"] == TIMEOUT_SECONDS for call in fake.kwargs), fake.kwargs

    class _Hangs(_FakeSubprocess):
        def run(self, argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
            raise subprocess.TimeoutExpired(argv, TIMEOUT_SECONDS)

    monkeypatch.setattr(adapter, "subprocess", _Hangs())
    with pytest.raises(TrackerError) as raised:
        await adapter.GithubAdapter().preflight()
    assert str(TIMEOUT_SECONDS) in str(raised.value), "the failure must name the bound it hit"


@pytest.mark.anyio
async def test_missing_gh_is_an_actionable_preflight_failure(monkeypatch):
    class _Missing:
        PIPE = subprocess.PIPE
        DEVNULL = subprocess.DEVNULL

        def run(self, argv: list[str], **_: object) -> subprocess.CompletedProcess[str]:
            raise FileNotFoundError(argv[0])

    monkeypatch.setattr(adapter, "subprocess", _Missing())

    with pytest.raises(TrackerError, match="not installed"):
        await adapter.GithubAdapter().preflight()


@pytest.mark.anyio
@pytest.mark.parametrize("case", ["a root that does not exist", "a root that is not a directory"])
async def test_an_unusable_resolved_root_is_not_reported_as_a_missing_gh(monkeypatch, tmp_path, case):
    """A resolved root that does not exist, or is not a directory, must be named as the fault it is.

    `subprocess.run` blames a missing `cwd` with `FileNotFoundError` — the missing-binary class the test
    above pins — so such a root was reported as "install the GitHub CLI"; a root that exists but is not a
    directory raises `NotADirectoryError`, which nothing caught, escaping as a raw `OSError` against this
    adapter's contract that every failure is a `TrackerError`.
    """
    unusable = tmp_path / "no-such-checkout"
    if case == "a root that is not a directory":
        unusable.write_text("", encoding="utf-8")
    monkeypatch.setattr(adapter.config, "resolved_root", lambda: unusable)
    # the real `subprocess`, deliberately: which exception Python raises for this `cwd` is what is under
    # test, and a fake would decide it rather than reveal it. Nothing is executed either way.

    with pytest.raises(TrackerError) as raised:
        await adapter.GithubAdapter().preflight()

    message = str(raised.value)
    assert str(unusable) in message, f"the failure must name the root it could not run in: {message}"
    assert "not installed" not in message, f"a bad resolved root was blamed on gh: {message}"


@pytest.mark.anyio
async def test_set_status_resolves_the_board_case_insensitively_and_reads_the_move_back(monkeypatch, board):
    """The board spells the column `In progress`; this repo's config spells it `In Progress`.

    The argv is asserted whole because both board reads must ask for `--limit 10000`: `field-list`
    defaults to 30 fields, and a board wide enough to push `Status` past that would resolve without it.
    """
    fake = _install(
        monkeypatch,
        _json({"url": ISSUE_URL}),
        _json(PROJECT_VIEW),
        _json(_fields()),
        _json(_items()),
        (0, "", ""),
        _json(_items(status="in progress")),
    )

    moved = await adapter.GithubAdapter().set_status("7", "in-progress")

    assert [call[1:] for call in fake.calls] == [
        ["issue", "view", "7", *REPO_ARGS, "--json", "url"],
        ["project", "view", *OWNER_ARGS],
        ["project", "field-list", *OWNER_ARGS, "--limit", "10000"],
        ["project", "item-list", *OWNER_ARGS, "--limit", "10000"],
        [
            "project",
            "item-edit",
            "--id",
            "ITEM_1",
            "--project-id",
            "PVT_1",
            "--field-id",
            "F_status",
            "--single-select-option-id",
            "o_progress",
        ],
        ["project", "item-list", *OWNER_ARGS, "--limit", "10000"],
    ], fake.calls
    assert moved == {"id": ISSUE_URL, "status": "in-progress", "native": "In Progress"}, moved


@pytest.mark.anyio
async def test_a_board_write_is_re_read_until_the_eventually_consistent_list_catches_up(monkeypatch, board):
    """Measured live: the item list can miss a card that was just added, then show it a second later.

    Failing on the first read reported a landed write as a failure. The first two reads here are what a
    lagging board really returns — the card absent entirely, then present but unset.
    """
    monkeypatch.setattr(adapter.time, "sleep", lambda _seconds: None)
    fake = _install(
        monkeypatch,
        _json({"url": ISSUE_URL}),
        _json(PROJECT_VIEW),
        _json(_fields()),
        _json(_items()),
        (0, "", ""),
        _json(_items(present=False)),
        _json({"items": [{"id": "ITEM_1", "content": {"number": 7, "url": ISSUE_URL}}], "totalCount": 1}),
        _json(_items(status="In progress")),
    )

    moved = await adapter.GithubAdapter().set_status("7", "in-progress")

    assert moved == {"id": ISSUE_URL, "status": "in-progress", "native": "In Progress"}, moved
    reads = [call for call in fake.calls if call[1:3] == ["project", "item-list"]]
    assert len(reads) == 4, f"one read to find the card plus three verifying reads: {fake.calls}"


@pytest.mark.anyio
async def test_a_field_that_never_reads_back_is_a_bounded_failure_not_a_hang(monkeypatch, board):
    """The retry must not swallow a write that genuinely did not take."""
    monkeypatch.setattr(adapter.time, "sleep", lambda _seconds: None)
    fake = _install(
        monkeypatch,
        _json({"url": ISSUE_URL}),
        _json(PROJECT_VIEW),
        _json(_fields()),
        _json(_items()),
        (0, "", ""),
        *([_json(_items(status="Backlog"))] * adapter.VERIFY_ATTEMPTS),
    )

    with pytest.raises(TrackerError, match="treat the board update as failed"):
        await adapter.GithubAdapter().set_status("7", "in-progress")

    verifying = [call for call in fake.calls if call[1:3] == ["project", "item-list"]]
    assert len(verifying) == 1 + adapter.VERIFY_ATTEMPTS, f"the retry must be bounded: {len(verifying)} reads"


@pytest.mark.anyio
async def test_an_option_missing_from_the_cached_board_is_re_resolved_before_it_is_a_failure(monkeypatch, board):
    """A column added after the board was resolved must work without restarting the server."""
    stale = _fields(status_options=("Backlog", "Done"))
    fake = _install(
        monkeypatch,
        _json({"url": ISSUE_URL}),
        _json(PROJECT_VIEW),
        _json(stale),
        _json(PROJECT_VIEW),
        _json(_fields()),
        _json(_items()),
        (0, "", ""),
        _json(_items(status="In progress")),
    )

    await adapter.GithubAdapter().set_status("7", "in-progress")

    field_lists = [call for call in fake.calls if call[1:3] == ["project", "field-list"]]
    assert len(field_lists) == 2, (
        f"a lookup miss must re-resolve the board once before failing; saw {len(field_lists)} field-list calls"
    )


@pytest.mark.anyio
async def test_an_unmatched_board_option_names_the_available_options_and_the_config_key(monkeypatch, board):
    stale = _fields(status_options=("Backlog", "Done"))
    fake = _install(
        monkeypatch,
        _json({"url": ISSUE_URL}),
        _json(PROJECT_VIEW),
        _json(stale),
        _json(PROJECT_VIEW),
        _json(stale),
    )

    with pytest.raises(TrackerError) as raised:
        await adapter.GithubAdapter().set_status("7", "in-progress")

    message = str(raised.value)
    assert "['Backlog', 'Done']" in message, f"the failure must list what the board does offer: {message}"
    assert "columns.*" in message and "docs/github-setup.md" in message, message
    assert len(fake.calls) == 5, "a board with nowhere to move the card must not be edited"


@pytest.mark.anyio
@pytest.mark.parametrize("already_on_the_board", [True, False])
async def test_an_issue_is_added_to_the_board_only_when_it_is_not_on_it(monkeypatch, board, already_on_the_board):
    results = [
        _json({"url": ISSUE_URL}),
        _json(PROJECT_VIEW),
        _json(_fields()),
        _json(_items(present=already_on_the_board)),
    ]
    if not already_on_the_board:
        results.append(_json({"id": "ITEM_9"}))
    results += [(0, "", ""), _json(_items(status="In progress"))]
    fake = _install(monkeypatch, *results)

    await adapter.GithubAdapter().set_status("7", "in-progress")

    adds = [call for call in fake.calls if call[1:3] == ["project", "item-add"]]
    assert bool(adds) is not already_on_the_board, (
        "an issue already on the board must not be added twice, and one absent from it must be added"
    )
    if adds:
        assert adds[0][1:] == ["project", "item-add", "3", "--owner", "@me", "--url", ISSUE_URL, "--format", "json"]
    edit = next(call for call in fake.calls if call[1:3] == ["project", "item-edit"])
    assert edit[edit.index("--id") + 1] == ("ITEM_1" if already_on_the_board else "ITEM_9"), edit


@pytest.mark.anyio
async def test_create_issue_sets_the_board_type_then_links_the_parent(monkeypatch, board):
    fake = _install(
        monkeypatch,
        (0, f"{ISSUE_URL}\n", ""),
        _json(PROJECT_VIEW),
        _json(_fields()),
        _json(_items(present=False)),
        _json({"id": "ITEM_9"}),
        (0, "", ""),
        _json(_items(issue_type="Task")),
        (0, f"{ISSUE_URL}\n", ""),
    )

    created = await adapter.GithubAdapter().create_issue("task", TITLE, "body", parent="5")

    assert fake.calls[0][1:] == ["issue", "create", *REPO_ARGS, "--title", TITLE, "--body", "body"], fake.calls[0]
    edit = next(call for call in fake.calls if call[1:3] == ["project", "item-edit"])
    assert edit[edit.index("--field-id") + 1] == "F_type", "type is a board single-select, not a native field"
    assert edit[edit.index("--single-select-option-id") + 1] == "o_task", edit
    assert fake.calls[-1][1:] == ["issue", "edit", ISSUE_URL, *REPO_ARGS, "--parent", "5"], (
        "the parent link must use gh's native --parent flag"
    )
    assert created == {"id": ISSUE_URL, "url": ISSUE_URL, "type": "task", "title": TITLE, "parent": "5"}, created


@pytest.mark.anyio
async def test_an_unknown_canonical_type_is_refused_before_anything_is_created(monkeypatch, board):
    fake = _install(monkeypatch)

    with pytest.raises(TrackerError, match="unknown canonical type"):
        await adapter.GithubAdapter().create_issue("saga", TITLE)

    assert fake.calls == [], "an unmappable type must not leave an issue created with no type on it"


@pytest.mark.anyio
async def test_get_issue_reports_board_values_relations_labels_and_comments(monkeypatch, board):
    fake = _install(monkeypatch, _json(_issue_view()), _json(_items(status="In review", issue_type="Epic")))

    issue = await adapter.GithubAdapter().get_issue("7")

    assert fake.calls[0][1:] == ["issue", "view", "7", *REPO_ARGS, "--json", adapter.ISSUE_FIELDS], fake.calls[0]
    assert (issue["status"], issue["type"]) == ("in-review", "epic"), "board values must arrive canonicalised"
    assert (issue["parent"], issue["children"]) == (PARENT_URL, [CHILD_URL]), issue
    assert issue["dependencies"] == [BLOCKER_URL], "blocked-by is the inbound dependency relation"
    assert (issue["children_truncated"], issue["dependencies_truncated"]) == (False, False), (
        f"a relation gh returned in full must not read as clipped: {issue}"
    )
    assert issue["labels"] == ["shipyard", "bug"], issue["labels"]
    assert issue["links"] == {}, "an issue with no relatesTo and no duplicateOf reports no links"
    assert issue["comments"] == [
        {
            "id": "IC_1",
            "url": COMMENT_URL,
            "author": "octocat",
            "created": "2026-07-31T00:00:00Z",
            "edited": None,
            "body": "a note",
        }
    ], issue["comments"]
    assert (issue["id"], issue["ref"]) == (ISSUE_URL, ISSUE_URL), "the number asked for is not the reference"
    assert issue["body"].startswith("## Context"), "this tracker is native Markdown; nothing may convert the body"


@pytest.mark.anyio
async def test_get_issue_reads_relates_and_duplicate_of_from_graphql(monkeypatch, board):
    fake = _install(monkeypatch, _json(_issue_view()), _json(_items()))
    fake.graphql = _links_reply([CHILD_URL, PARENT_URL], duplicate_of=BLOCKER_URL)

    issue = await adapter.GithubAdapter().get_issue("7")

    assert issue["links"] == {
        "relates": [{"issue": CHILD_URL, "direction": "to"}, {"issue": PARENT_URL, "direction": "to"}],
        "duplicates": [{"issue": BLOCKER_URL, "direction": "to"}],
    }, issue["links"]
    call = next(c for c in fake.calls if c[1:3] == ["api", "graphql"])
    flags = list(itertools.pairwise(call))
    assert ("-f", "owner=octocat") in flags and ("-f", "name=repo") in flags, f"-F would coerce a digit name: {call}"
    assert ("-F", "number=7") in flags, call


@pytest.mark.anyio
@pytest.mark.parametrize(
    "reply",
    [
        (1, "", "GraphQL: boom"),
        _json({"errors": [{"message": "boom"}], "data": None}),
        _json({"data": {"repository": {"issue": None}}}),
        _links_reply([CHILD_URL], total=150),
    ],
    ids=["gh-failure", "graphql-errors", "no-issue", "truncated"],
)
async def test_get_issue_fails_rather_than_reporting_links_it_could_not_read_whole(monkeypatch, board, reply):
    fake = _install(monkeypatch, _json(_issue_view()), _json(_items()))
    fake.graphql = reply

    with pytest.raises(TrackerError):
        await adapter.GithubAdapter().get_issue("7")


@pytest.mark.anyio
async def test_get_issue_with_a_heading_returns_only_the_newest_comment_under_it(monkeypatch, board):
    """`gh` returns the thread oldest first, so the newest match is the last one."""
    view = _issue_view()
    view["comments"] = [
        {"id": f"IC_{i}", "author": {"login": "octocat"}, "createdAt": "", "body": body}
        for i, body in enumerate(["# MVP ledger\n\nold", "a note", "# MVP ledger\n\nnew", "# Other"])
    ]
    replies = _json(view), _json(_items(status="In review", issue_type="Epic"))
    _install(monkeypatch, *replies, *replies, *replies)

    read = await adapter.GithubAdapter().get_issue("7", latest_comment_heading="# MVP ledger")
    newer = await adapter.GithubAdapter().get_issue("7", latest_comment_heading="# MVP ledger", with_newer=True)
    unmatched = await adapter.GithubAdapter().get_issue("7", latest_comment_heading="# Absent", with_newer=True)

    assert [c["id"] for c in read["comments"]] == ["IC_2"], read["comments"]
    assert (read["comments_total"], read["comments_matching"]) == (4, 2), read
    assert [c["id"] for c in newer["comments"]] == ["IC_3", "IC_2"], "newest first, ending at the match"
    assert (unmatched["comments"], unmatched["comments_total"]) == ([], 4), "no match returns no comment"


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("edited", "says"),
    [(False, ""), (True, ". edited after it was saved, so its data does not count: read its text")],
    ids=["as posted", "edited in a browser"],
)
async def test_get_issue_says_of_a_saved_record_whether_its_data_counts(monkeypatch, board, edited, says):
    view = _issue_view()
    body = _body(_record(BAIL, on=view["url"]))
    view["comments"] = [
        {
            "id": "IC_1",
            "author": {"login": "octocat"},
            "createdAt": "2026-01-02T03:04:05Z",
            "includesCreatedEdit": edited,
            "body": body.replace("\n", "\r\n") if edited else body,
        }
    ]
    _install(monkeypatch, _json(view), _json(_items()))

    read = await adapter.GithubAdapter().get_issue("7", latest_comment_heading="# Something else")

    assert (read["comments"], read["records"]) == (
        [],
        [f"bail MY_PROJ-12-v3-GATE-r2: checked, comment IC_1 by octocat{says}"],
    )


@pytest.mark.anyio
@pytest.mark.parametrize("newline", ["\n", "\r\n"], ids=["as posted", "edited in a browser"])
async def test_a_ledger_snapshot_survives_the_round_trip(monkeypatch, board, newline, tmp_path):
    monkeypatch.setattr(server.config, "scratch_dir", lambda _: tmp_path)
    monkeypatch.setattr(server.tracker, "adapter", adapter.GithubAdapter)
    view = {**_issue_view(), "comments": []}
    fake = _install(monkeypatch, _json(view), (0, COMMENT_URL, ""), _json(view))
    await server.report_ledger("7", "The brief.", FIRST)
    stored = {"id": "IC_1", "author": {"login": "octocat"}, "createdAt": "", "url": COMMENT_URL}
    stored["body"] = fake.calls[1][-1]

    view["comments"] = [{**stored, "body": stored["body"].replace("\n", newline)}]
    fake = _install(monkeypatch, _json(view), (0, COMMENT_URL, ""), _json(view))
    await server.report_ledger("7", "The plan.", {"phase": "PLAN"})

    posted = report_ledger.snapshot(fake.calls[1][-1])
    assert posted is not None, fake.calls[1]
    assert posted.model_dump(by_alias=True) == {"schema": "shipyard.report_ledger.v1", **FIRST, "phase": "PLAN"}


async def _post_then_store(monkeypatch: pytest.MonkeyPatch, human: str, agent_detail: str) -> dict:
    """Post one comment through the tool, and have the next read find it as `gh issue view` lists it."""
    monkeypatch.setattr(server.tracker, "adapter", adapter.GithubAdapter)
    fake = _install(monkeypatch, (0, COMMENT_URL, ""))
    posted = await server.post_comment("7", human, agent_detail)
    body = fake.calls[-1][fake.calls[-1].index("--body") + 1]
    stored = {"id": "IC_kwDOdemo1", "author": {"login": "octocat"}, "createdAt": "", "url": COMMENT_URL, "body": body}
    _install(monkeypatch, _json({**_issue_view(), "comments": [stored]}), _json(_items(status="Ready")))
    return posted


@pytest.mark.anyio
async def test_a_posted_plan_reaches_the_plan_file_unchanged(monkeypatch, tmp_path):
    _configure(monkeypatch, **{"scratch.dir": str(tmp_path)})
    await _post_then_store(monkeypatch, SHIP_PLAN_HUMAN, SHIP_PLAN_AGENT)

    read = await server.plan_file("7")

    assert (read["comment_id"], read["version"]) == ("IC_kwDOdemo1", 4), read
    assert resolves_bail_lines(read["path"])[0] == f"- resolves bail: {BAIL_ID}"
    assert written_half(read["path"]) == SHIP_PLAN_AGENT + "\n"


@pytest.mark.anyio
async def test_a_bail_record_survives_the_round_trip(monkeypatch, board):
    await _post_then_store(monkeypatch, BAIL_HUMAN, BAIL_AGENT)

    read = await server.get_issue("7")

    assert bail_record(read["comments"][0]["body"]) == BAIL_RECORD


@pytest.mark.anyio
async def test_a_comments_post_id_is_not_the_id_a_read_gives_it(monkeypatch, board):
    """Today's form, not a wish: a post names the number in the URL, a read names the node id."""
    posted = await _post_then_store(monkeypatch, "A note.", "HEAD d2a7c4e9")

    read = await server.get_issue("7")

    assert posted["comment_id"] == "1", posted
    assert [comment["id"] for comment in read["comments"]] == ["IC_kwDOdemo1"], read["comments"]


@pytest.mark.anyio
async def test_an_issue_id_gh_would_read_as_a_flag_is_refused_before_any_call(monkeypatch, board, tmp_path):
    """An id crosses the tool boundary opaque and lands in `gh`'s argv, where a leading dash is a flag.

    With `tracker_config.repo` unset there is no `--repo` ahead of it, so `-Rowner/repo` would retarget
    the write to a repository the caller named.
    """
    fake = _install(monkeypatch)

    with pytest.raises(TrackerError, match="not an issue reference"):
        await adapter.GithubAdapter().update_issue("-Rattacker/repo", "new body")
    with pytest.raises(TrackerError, match="not an issue reference"):
        await adapter.GithubAdapter().get_issue("--json")
    with pytest.raises(TrackerError, match="not an issue reference"):
        await adapter.GithubAdapter().post_comment("-Rattacker/repo", "hello")
    with pytest.raises(TrackerError, match="not an issue reference"):
        await adapter.GithubAdapter().attach_artifact("-Rattacker/repo", tmp_path / "missing.txt")

    assert fake.calls == [], "an id gh would parse as a flag must never reach its argv"


@pytest.mark.anyio
async def test_a_relation_of_the_wrong_shape_is_never_reported_as_no_dependencies(monkeypatch, board):
    """`dependencies: []` is what a caller reads as "not blocked", so an unparseable relation must raise.

    A genuinely absent relation still means no dependencies: that distinction is the whole point.
    """
    malformed = {**_issue_view(), "blockedBy": {"nodes": {"4": {"url": BLOCKER_URL}}}}
    _install(monkeypatch, _json(malformed), _json(_items()))

    with pytest.raises(TrackerError, match="not a list of issues"):
        await adapter.GithubAdapter().get_issue("7")

    unaddressable_wrapper = {**_issue_view(), "blockedBy": {"edges": [{"node": {"url": BLOCKER_URL}}]}}
    _install(monkeypatch, _json(unaddressable_wrapper), _json(_items()))
    with pytest.raises(TrackerError, match="no nodes list"):
        await adapter.GithubAdapter().get_issue("7")

    absent = {key: value for key, value in _issue_view().items() if key != "blockedBy"}
    _install(monkeypatch, _json(absent), _json(_items()))
    assert (await adapter.GithubAdapter().get_issue("7"))["dependencies"] == [], (
        "an issue gh reports no blockedBy for really has no dependencies"
    )


@pytest.mark.anyio
# both counts: the drop is reported from `_refs`'s own tally, so a `totalCount` drifting down to agree with
# the shortened list must still read as truncated — length arithmetic alone would call it complete
@pytest.mark.parametrize("total", [2, 1], ids=["count-sees-the-shortfall", "count-agrees-with-the-short-list"])
async def test_a_relation_node_that_names_no_issue_is_reported_truncated_not_raised(monkeypatch, board, total):
    """Raising per entry here failed `get_issue` whole over one unreadable relation node.

    `_refs` sits inside `get_issue` on two *optional* relations, and what the relation has that the board
    page did not is `totalCount` — so the node is skipped and the shortfall reported instead: the invariant
    is that no dropped node is claimed complete, not that reading one must fail.
    """
    nodes = [{"number": 4, "url": BLOCKER_URL}, {"title": "a blocker gh named no other way"}]
    _install(
        monkeypatch,
        _json({**_issue_view(), "blockedBy": {"nodes": nodes, "totalCount": total}}),
        _json(_items()),
    )

    issue = await adapter.GithubAdapter().get_issue("7")

    assert issue["dependencies"] == [BLOCKER_URL], f"the blocker gh did name must still come back: {issue}"
    assert issue["dependencies_truncated"] is True, f"a dropped node must not read as a whole relation: {issue}"
    assert issue["title"] == TITLE, "and one unreadable relation node must not fail the whole issue read"
    assert issue["children_truncated"] is False, "the untouched relation on the same read must not be tainted"


@pytest.mark.anyio
@pytest.mark.parametrize(
    "relation",
    # both countless shapes, because the tolerant branch keys off the count's presence, not the nesting
    [
        {"nodes": [{"number": 4, "url": BLOCKER_URL}, {"title": "a blocker gh named no other way"}]},
        [{"number": 4, "url": BLOCKER_URL}, {"title": "a blocker gh named no other way"}],
    ],
    ids=["wrapper-without-a-count", "bare-list"],
)
async def test_an_unreadable_relation_node_with_no_count_to_report_it_from_fails_the_read(monkeypatch, board, relation):
    """The tolerance above is bought with `totalCount`; without one there is nothing to signal the drop.

    `_relation` derives `dependencies_truncated` from the count the relation carries, so skipping a node in
    a shape that carries none would answer with a shorter `dependencies` list marked complete.
    """
    _install(monkeypatch, _json({**_issue_view(), "blockedBy": relation}), _json(_items()))

    with pytest.raises(TrackerError, match="no totalCount") as failure:
        await adapter.GithubAdapter().get_issue("7")

    assert "entry 1" in str(failure.value), failure.value


@pytest.mark.anyio
@pytest.mark.parametrize(
    "entry",
    ["shipyard", {"color": "ededed"}, {"name": ""}, None],
    ids=["bare-string", "no-name", "empty-name", "null"],
)
async def test_a_label_entry_with_no_readable_name_fails_the_read_rather_than_dropping_out(monkeypatch, board, entry):
    """Parity with jira's `_summary`, which refuses this same shape drift on its own `labels` field.

    A filtered list reads as the issue's real labels, which is what a caller checks to decide whether an
    issue is already decomposed or already shipped.
    """
    drifted = {**_issue_view(), "labels": [{"name": "shipyard"}, entry]}
    _install(monkeypatch, _json(drifted), _json(_items()))

    with pytest.raises(TrackerError, match="labels field") as failure:
        await adapter.GithubAdapter().get_issue("7")

    assert "entry 1" in str(failure.value), failure.value


@pytest.mark.anyio
@pytest.mark.parametrize("field", ["labels", "comments"])
async def test_a_field_gh_did_not_return_as_a_list_is_never_read_as_an_empty_one(monkeypatch, board, field):
    """The per-entry refusals above are reached through `_as_list`, which never raises.

    So the entries were checked and the field holding them was not: `labels: "shipyard"` became `[]`, an
    issue reporting no labels at all and indistinguishable from one that genuinely has none. Jira's
    `_summary` has always refused its whole `labels` field; this is the half of that parity github lacked.
    """
    drifted = {**_issue_view(), field: "shipyard"}
    _install(monkeypatch, _json(drifted), _json(_items()))

    with pytest.raises(TrackerError, match=f"{field} field read back as str"):
        await adapter.GithubAdapter().get_issue("7")

    # the field check sits ahead of the parser that unwraps `gh`'s own `{field: [...]}` nesting, so
    # refusing everything but a bare list breaks that wrapper — silent in the other direction
    nested = {**_issue_view(), field: {field: _issue_view()[field]}}
    _install(monkeypatch, _json(nested), _json(_items()))
    issue = await adapter.GithubAdapter().get_issue("7")
    assert len(issue[field]) == len(_issue_view()[field]), (
        f"gh's own {{{field!r}: [...]}} nesting is what _as_list exists to unwrap and must stay readable"
    )


@pytest.mark.anyio
@pytest.mark.parametrize("entry", ["a note", 7, None], ids=["bare-string", "number", "null"])
async def test_a_malformed_comment_entry_fails_the_read_rather_than_leaving_the_thread_short(monkeypatch, board, entry):
    """Parity with jira's `_comments`, which refuses this same drift on its own thread.

    On this tracker the comments are also the only index of which gist holds which artifact, so a dropped
    entry read as an artifact that was never attached, in a thread still reporting itself whole.
    """
    drifted = {**_issue_view(), "comments": [*_issue_view()["comments"], entry]}
    _install(monkeypatch, _json(drifted), _json(_items()))

    with pytest.raises(TrackerError, match="comments field") as failure:
        await adapter.GithubAdapter().get_issue("7")

    assert "entry 1" in str(failure.value), failure.value


@pytest.mark.anyio
@pytest.mark.parametrize("author", ["octocat", 7, []], ids=["bare-string", "number", "list"])
async def test_a_comment_author_of_the_wrong_shape_raises_a_tracker_error_not_an_attribute_error(
    monkeypatch, board, author
):
    """`(author or {}).get("login")` was a raw `AttributeError` for any non-dict author.

    Every caller of this adapter guards `TrackerError`, so that escapes as an unhandled crash rather than
    the refusal this module promises.
    """
    first, *rest = _issue_view()["comments"]
    drifted = {**_issue_view(), "comments": [{**first, "author": author}, *rest]}
    _install(monkeypatch, _json(drifted), _json(_items()))

    with pytest.raises(TrackerError, match="author that read back as"):
        await adapter.GithubAdapter().get_issue("7")


@pytest.mark.anyio
async def test_a_comment_with_no_author_reads_as_an_empty_author_rather_than_failing(monkeypatch, board):
    """`gh` omits the author for a deleted account, which is absence, not shape drift."""
    first, *rest = _issue_view()["comments"]
    _install(monkeypatch, _json({**_issue_view(), "comments": [{**first, "author": None}, *rest]}), _json(_items()))

    issue = await adapter.GithubAdapter().get_issue("7")
    assert issue["comments"][0]["author"] == "", issue["comments"][0]


@pytest.mark.anyio
async def test_a_relation_gh_paged_reports_itself_clipped_rather_than_short(monkeypatch, board):
    """`gh` caps these relations at one page — 50 blocked-by — and reports `totalCount` beside the nodes.

    Reading only `nodes`, an issue with sixty blockers came back as exactly fifty, which is
    indistinguishable from an issue that really has fifty and is read by a caller deciding whether the
    issue is blocked at all. The count is the only signal that says the list is short.
    """
    blockers = [
        {"number": number, "url": f"https://github.com/octocat/repo/issues/{number}"} for number in range(100, 150)
    ]
    clipped = {**_issue_view(), "blockedBy": {"nodes": blockers, "totalCount": 60}}
    _install(monkeypatch, _json(clipped), _json(_items()))

    issue = await adapter.GithubAdapter().get_issue("7")

    assert len(issue["dependencies"]) == 50, "every blocker gh did return must still come back"
    assert issue["dependencies_truncated"] is True, (
        f"60 blockers reported as 50 with no truncation signal reads as a fully-known relation: {issue}"
    )
    assert issue["children_truncated"] is False, "the untruncated relation on the same read must not be tainted"

    _install(monkeypatch, _json({**_issue_view(), "blockedBy": {"nodes": blockers, "totalCount": 50}}), _json(_items()))
    assert (await adapter.GithubAdapter().get_issue("7"))["dependencies_truncated"] is False, (
        "a relation whose count matches what came back is complete"
    )


@pytest.mark.anyio
async def test_find_issues_filters_on_board_values_and_reports_is_last_honestly(monkeypatch, board):
    fake = _install(
        monkeypatch,
        _repo_view(),
        _json(_items(status="In Progress")),
        *_resolution(),
        _json({**_list_row(), "body": "a widget"}),
    )

    found = await adapter.GithubAdapter().find_issues(status="in-progress", text="widget")

    assert [call[1:3] for call in fake.calls] == [
        ["repo", "view"],
        ["project", "item-list"],
        ["project", "view"],
        ["project", "field-list"],
        ["issue", "view"],
    ], f"the repo, the board, the board's fields, then one read per surviving candidate: {fake.calls}"
    assert fake.calls[0][1:] == ["repo", "view", REPO, *REPO_VIEW_ARGS], fake.calls[0]
    assert fake.calls[1][1:] == ["project", "item-list", *OWNER_ARGS, "--limit", adapter.ITEM_LIMIT], fake.calls[1]
    assert fake.calls[-1][1:] == ["issue", "view", ISSUE_URL, *REPO_ARGS, "--json", f"{adapter.SUMMARY_FIELDS},body"], (
        "the labels, parent and body a card does not carry are read per surviving candidate"
    )
    assert not any(call[1:3] == ["issue", "list"] for call in fake.calls), (
        "a board filter must not go through issue list: --search caps at 1,000 rows invisibly"
    )
    assert [item["url"] for item in found["issues"]] == [ISSUE_URL], found
    assert (found["count"], found["is_last"], found["next_page_token"]) == (1, True, None), found

    rows = [_list_row(), _list_row(number=8, url="https://github.com/octocat/repo/issues/8")]
    unfiltered = _install(monkeypatch, _json(rows), _json(_items()))
    full_page = await adapter.GithubAdapter().find_issues(limit=2)
    assert full_page["is_last"] is False, "a full page must not claim to be the last one"
    assert unfiltered.calls[0][unfiltered.calls[0].index("--limit") + 1] == "2", (
        "with no board-value filter the list call is the page, so it may still page at `limit`"
    )


@pytest.mark.anyio
async def test_statuses_that_share_a_column_read_filter_and_move_through_it(monkeypatch):
    _configure(monkeypatch, **{"columns.in_review": "In Progress"})
    shared = {"status": "in-progress", "status_also": ["in-review"]}
    in_column = _json(_items(status="In Progress"))
    _install(monkeypatch, _repo_view(), in_column, *_resolution(), _json(_list_row()))
    [found] = (await adapter.GithubAdapter().find_issues(status="in-review"))["issues"]
    assert {k: found[k] for k in shared} == shared, found

    _install(monkeypatch, _json(_issue_view()), in_column)
    read = await adapter.GithubAdapter().get_issue("7")
    assert {k: read[k] for k in shared} == shared, read

    fake = _install(
        monkeypatch,
        _json({"url": ISSUE_URL}),
        _json(PROJECT_VIEW),
        _json(_fields()),
        _json(_items()),
        (0, "", ""),
        in_column,
    )
    moved = await adapter.GithubAdapter().set_status("7", "in-review")
    assert moved == {"id": ISSUE_URL, "status": "in-review", "native": "In Progress"}, moved
    assert "o_progress" in fake.calls[4], fake.calls


@pytest.mark.anyio
async def test_find_issues_for_an_unset_optional_status_returns_its_stand_in_column(monkeypatch, board):
    _install(monkeypatch, _repo_view(), _json(_items(status="Backlog")), *_resolution(), _json(_list_row()))

    found = await adapter.GithubAdapter().find_issues(status="ready-to-spec")

    assert [item["url"] for item in found["issues"]] == [ISSUE_URL], (
        f"with columns.ready_to_spec unset, a ready-to-spec search reads the Backlog column: {found}"
    )


@pytest.mark.anyio
async def test_find_issues_accepts_a_page_token_and_still_reports_no_cursor(monkeypatch, board):
    """The canonical signature carries a cursor, and this adapter has none to resume.

    `gh` exposes no cursor, so the parameter is accepted for protocol parity and ignored rather than faked:
    a caller looping on the two paging keys then behaves correctly without asking which tracker it has.
    """
    fake = _install(monkeypatch, _json([_list_row()]), _json(_items()))

    found = await adapter.GithubAdapter().find_issues(page_token="eyJzdGFydEF0Ijo1MH0")

    assert found["next_page_token"] is None, f"a cursor this adapter cannot resume must not be invented: {found}"
    assert not any("eyJzdGFydEF0Ijo1MH0" in str(arg) for call in fake.calls for arg in call), (
        f"an ignored token must not reach gh's argv: {fake.calls}"
    )


@pytest.mark.anyio
async def test_a_board_issue_outside_any_issue_list_window_is_still_found(monkeypatch, board):
    """The candidate set must be bounded by the board, not by a repo read.

    `--limit limit` on `gh issue list` hid the wanted issue behind newer ones and answered `count: 0` from a
    board that has work on it; widening that read to the repository put the candidate set behind the Search
    API's silent 1,000-row cap instead. Neither bound can bite once the board is the candidate set.
    """
    fake = _BoardReads(_items(status="Ready"), {ISSUE_URL: _list_row()})
    monkeypatch.setattr(adapter, "subprocess", fake)

    found = await adapter.GithubAdapter().find_issues(status="ready", limit=2)

    assert [item["url"] for item in found["issues"]] == [ISSUE_URL], f"the ready issue went missing: {found}"
    assert (found["count"], found["is_last"]) == (1, True), found
    assert [call[1:3] for call in fake.calls] == [
        ["repo", "view"],
        ["project", "item-list"],
        ["project", "view"],
        ["project", "field-list"],
        ["issue", "view"],
    ], f"one repo resolution, one board read, one field check, then one read per candidate: {fake.calls}"


@pytest.mark.anyio
async def test_a_filtered_result_longer_than_the_limit_is_paged_not_dropped(monkeypatch, board):
    """`limit` bounds the page and `is_last` reports the rest honestly, at one read past the page.

    The third candidate is deliberately unanswerable: knowing a further match exists is all `is_last`
    needs, so reading the remainder of the board would only cost a caller time.
    """
    other = "https://github.com/octocat/repo/issues/8"
    third = "https://github.com/octocat/repo/issues/9"
    fake = _install(
        monkeypatch,
        _repo_view(),
        _json(_board_items([ISSUE_URL, other, third])),
        *_resolution(),
        _json(_list_row()),
        _json(_list_row(number=8, url=other)),
    )

    found = await adapter.GithubAdapter().find_issues(status="ready", limit=1)

    assert (found["count"], found["is_last"]) == (1, False), f"a truncated page must say so: {found}"
    reads = [call for call in fake.calls if call[1:3] == ["issue", "view"]]
    assert len(reads) == 2, f"reads must stop one match past the page: {fake.calls}"


@pytest.mark.anyio
async def test_text_with_a_board_filter_matches_the_title_or_body_of_board_candidates(monkeypatch, board):
    """Client-side by design: server-side ranking is not reproduced, completeness for the board is."""
    other = "https://github.com/octocat/repo/issues/8"
    views = {
        ISSUE_URL: {**_list_row(), "body": "the WIDGET is broken"},
        other: {**_list_row(number=8, url=other), "title": "Ship the widget", "body": "unrelated"},
    }
    fake = _BoardReads(_board_items([ISSUE_URL, other]), views)
    monkeypatch.setattr(adapter, "subprocess", fake)

    body_match = await adapter.GithubAdapter().find_issues(status="ready", text="widget")

    assert [item["url"] for item in body_match["issues"]] == [ISSUE_URL, other], (
        f"a case-insensitive substring of title or body must match: {body_match}"
    )
    assert not any("--search" in call for call in fake.calls), "text must be applied over board candidates"

    only_titles = _BoardReads(_board_items([ISSUE_URL, other]), views)
    monkeypatch.setattr(adapter, "subprocess", only_titles)
    titled = await adapter.GithubAdapter().find_issues(status="ready", text="ship the")

    assert [item["url"] for item in titled["issues"]] == [other], f"the title must be searched too: {titled}"


@pytest.mark.anyio
@pytest.mark.parametrize(
    "configured",
    [
        REPO,
        "OctoCat/Repo",
        f"github.com/{REPO}",
        f"https://github.com/{REPO}",
        f"https://github.com/{REPO}/",
        f"https://github.com/{REPO}.git",
        f"git@github.com:{REPO}.git",
    ],
)
async def test_every_repo_spelling_gh_accepts_finds_the_same_board_cards(monkeypatch, configured):
    """A repo filter this file parses by hand is always a spelling short.

    Every spelling here is one `gh --repo` takes and `_repo_args()` already hands it for every other verb.
    Comparing raw strings emptied the page for most of them, and a hand-written normaliser still missed the
    `.git` suffix and the scp-like SSH form — each miss a correctly configured repo reported as an empty
    queue. So the value goes to `gh repo view` verbatim and `gh`'s own answer is what cards are matched on.
    """
    _configure(monkeypatch, **{"tracker_config.repo": configured})
    fake = _BoardReads(_board_items([ISSUE_URL]), {ISSUE_URL: _list_row()})
    monkeypatch.setattr(adapter, "subprocess", fake)

    found = await adapter.GithubAdapter().find_issues(status="ready")

    assert fake.calls[0][1:] == ["repo", "view", configured, *REPO_VIEW_ARGS], (
        f"the configured value must reach gh unparsed: {fake.calls[0]}"
    )
    assert [item["url"] for item in found["issues"]] == [ISSUE_URL], (
        f"{configured!r} names the repo the card is in, but the card went missing: {found}"
    )
    assert (found["count"], found["is_last"]) == (1, True), found


@pytest.mark.anyio
@pytest.mark.parametrize("configured", [ISSUE_URL, "repo"])
async def test_a_repo_value_gh_refuses_fails_before_the_board_is_read(monkeypatch, configured):
    """A value `gh` will not resolve is a misconfiguration, not something to normalise into a match.

    An issue URL is the case a hand-written parser got wrong in the direction that hides: its last two path
    segments read as the repository `issues/7`, which matches no card, so a misconfigured repo answered
    `count: 0, is_last: true`. `gh repo view` refuses an issue path outright, and refusing is the point.
    """
    _configure(monkeypatch, **{"tracker_config.repo": configured})
    fake = _BoardReads(_board_items([ISSUE_URL]), {ISSUE_URL: _list_row()}, resolved_repo="")
    monkeypatch.setattr(adapter, "subprocess", fake)

    with pytest.raises(TrackerError, match="could not resolve it to a repository") as raised:
        await adapter.GithubAdapter().find_issues(status="ready")

    assert "tracker_config.repo" in str(raised.value), f"the failure must say how to fix it: {raised.value}"
    assert [call[1:3] for call in fake.calls] == [["repo", "view"]], (
        f"an unusable repo value must fail before the board is read: {fake.calls}"
    )


@pytest.mark.anyio
@pytest.mark.parametrize("configured", ["-Rowner/repo", "--json"])
async def test_a_repo_value_gh_would_read_as_a_flag_is_refused_before_gh_is_called(monkeypatch, configured):
    """The configured value is now a bare positional in `gh repo view`'s argv, so it can be a flag.

    Exactly the hazard `_checked_ref` guards on the issue-reference side, one path further out: a value
    starting with `-` is parsed by `gh` as an option rather than as the repository to resolve.
    """
    _configure(monkeypatch, **{"tracker_config.repo": configured})
    fake = _install(monkeypatch)

    with pytest.raises(TrackerError, match="read as a flag") as raised:
        await adapter.GithubAdapter().find_issues(status="ready")

    assert "tracker_config.repo" in str(raised.value), f"the failure must say what to fix: {raised.value}"
    assert fake.calls == [], f"a value gh would read as a flag must never reach its argv: {fake.calls}"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (REPO, REPO),
        ("@me", "@me"),
        ("@me/abc", "@me/abc"),
        ("someone@example.com: see the board", "someone@example.com: see the board"),
        (f"https://{HOST}/{REPO}.git", f"https://{HOST}/{REPO}.git"),
        (f"git@{HOST}:{REPO}.git", f"{HOST}:{REPO}.git"),
        (f"https://x-access-token:{CANARY}@{HOST}/{REPO}", f"https://{HOST}/{REPO}"),
        (f"https://user:pa/ss@{CANARY}@{HOST}/{REPO}", f"https://{HOST}/{REPO}"),
        (f"https://x-access-token:{CANARY}@{HOST}:8080", f"https://{HOST}:8080"),
        (f"//x-access-token:{CANARY}@{HOST}/{REPO}", f"//{HOST}/{REPO}"),
        (f"x-access-token:{CANARY}@{HOST}:{REPO}.git", f"{HOST}:{REPO}.git"),
        ("a note about a@b.example and x: y", "a note about a@b.example and x: y"),
        (f"x-access-token:{CANARY}@{HOST}/{REPO}", f"{HOST}/{REPO}"),
        # more than one `//` authority in one value or output line: every one is stripped, not just the first
        (
            f"see https://{HOST}/{REPO} and https://x-access-token:{CANARY}@{HOST}/octocat/other",
            f"see https://{HOST}/{REPO} and https://{HOST}/octocat/other",
        ),
        (
            f"GraphQL: no repo\nhttps://x:{CANARY}@{HOST}/{REPO}\nhttps://{HOST}/{REPO}",
            f"GraphQL: no repo\nhttps://{HOST}/{REPO}\nhttps://{HOST}/{REPO}",
        ),
        (f"https://x-access-token:tok%40{CANARY}@ghe.example.com:8443/{REPO}", f"https://ghe.example.com:8443/{REPO}"),
        # the opening quote goes with the userinfo: the cosmetic half of the trade for removing the secret
        (
            f"Could not resolve to a Repository with the name 'x-access-token:{CANARY}@{HOST}:{REPO}.git'. (repo)",
            f"Could not resolve to a Repository with the name {HOST}:{REPO}.git'. (repo)",
        ),
        (
            f"Could not resolve to a Repository with the name 'x-access-token:{CANARY}@{HOST}/{REPO}'. (repo)",
            f"Could not resolve to a Repository with the name {HOST}/{REPO}'. (repo)",
        ),
        (f"ping x-access-token:{CANARY}@{HOST}/{REPO} done", f"ping {HOST}/{REPO} done"),
        (f"x-access-token:{CANARY}@{HOST}", HOST),
        (f"x-access-token:{CANARY}@{HOST}.git", f"{HOST}.git"),
        (f"got 'x-access-token:{CANARY}@{HOST}'", f"got {HOST}'"),
        (f"octocat@{HOST}", f"octocat@{HOST}"),
    ],
)
def test_stripping_credentials_survives_a_userinfo_that_holds_a_slash_or_a_second_at(value, expected):
    """A userinfo can hold `/` or `@`, so a regex that stops at either strips out of its own bounds.

    The authority is bounded before the credential is looked for, and an authority that then is not a host
    at all is over-stripped rather than trusted: better a value the operator has to squint at than a
    password with a slash in it in a log. Stripping is per whitespace-separated token rather than per whole
    value, because `gh` quotes the reference it refused inside a sentence and a `--body` wraps prose around
    whatever the caller wrote, so a schemeless `userinfo@host/path` never fullmatched anything.

    The rows that come back unchanged are the controls: `OWNER/REPO`, `@me` and `@me/abc` (a legitimate
    self-reference, not an empty userinfo to strip), and an address followed by a colon in prose.
    """
    assert adapter._stripped_of_credentials(value) == expected, "a credential-bearing shape was mis-stripped"


@pytest.mark.anyio
@pytest.mark.parametrize(
    "configured",
    [
        f"https://x-access-token:{CANARY}@{HOST}/{REPO}.git",
        f"https://user:pa/ss@{CANARY}@{HOST}/{REPO}",
        f"x-access-token:{CANARY}@{HOST}:{REPO}.git",
    ],
)
async def test_a_credential_in_the_configured_repo_never_reaches_the_error_message(monkeypatch, configured):
    """`gh --repo` accepts an https remote, and an https remote can carry userinfo.

    So a misconfigured `tracker_config.repo` can hold a token, and the failure that names the bad value
    printed it verbatim. What is left is still what the operator has to fix.
    """
    _configure(monkeypatch, **{"tracker_config.repo": configured})
    monkeypatch.setattr(adapter, "subprocess", _BoardReads(_board_items([ISSUE_URL]), {}, resolved_repo=""))

    with pytest.raises(TrackerError, match="could not resolve it to a repository") as raised:
        await adapter.GithubAdapter().find_issues(status="ready")

    message = str(raised.value)
    assert CANARY not in message, "a credential in the config leaked into an error"
    assert "tracker_config.repo" in message, f"the failure must still say what to fix: {message}"
    assert adapter._stripped_of_credentials(configured) in message, (
        f"the failure must still show the sanitised value the operator has to go and fix: {message}"
    )


@pytest.mark.anyio
async def test_a_credential_in_the_configured_repo_never_reaches_another_verbs_failure(monkeypatch):
    """The strip covered the two messages about the value, not the argv it rides in.

    `_repo_args()` hands `tracker_config.repo` to *every* verb and every `gh` failure renders its own argv,
    so the strip belongs on the argv, which is where all of those messages meet.
    """
    _configure(monkeypatch, **{"tracker_config.repo": f"https://x-access-token:{CANARY}@{HOST}/{REPO}.git"})
    _install(monkeypatch, (1, "", "gh: Not Found (HTTP 404)"))

    with pytest.raises(TrackerError) as raised:
        await adapter.GithubAdapter().get_issue("7")

    assert CANARY not in str(raised.value), f"the configured repo leaked through a verb's own argv: {raised.value}"


@pytest.mark.anyio
@pytest.mark.parametrize(
    "echoed",
    [
        "GraphQL: Could not resolve to a Repository with the name '{value}'.",
        "gh: Not Found (HTTP 404) requesting {value}",
        "argument error: {value} is not a valid path",
    ],
)
async def test_a_credential_gh_echoes_back_in_its_own_stderr_never_reaches_the_error(monkeypatch, echoed):
    """The argv strip cannot cover the text `gh` writes about the argv.

    Real `gh` (2.96.0) quotes a credentialed `--repo` value back in its own error output for all three
    shapes here, and that stream went through scrubbing only — which redacts the credentials this process
    holds in its environment and can know nothing about one that only ever existed in `tracker_config.repo`.
    """
    configured = f"https://x-access-token:{CANARY}@{HOST}/{REPO}.git"
    _configure(monkeypatch, **{"tracker_config.repo": configured})
    _install(monkeypatch, (1, "", echoed.format(value=configured)))

    with pytest.raises(TrackerError) as raised:
        await adapter.GithubAdapter().get_issue("7")

    message = str(raised.value)
    assert CANARY not in message, f"gh's own stderr echoed the configured credential back: {message}"
    assert f"{HOST}/{REPO}" in message, f"the failure must still say which repository gh refused: {message}"


@pytest.mark.anyio
@pytest.mark.parametrize(
    "configured", [f"x-access-token:{CANARY}@{HOST}:{REPO}.git", f"x-access-token:{CANARY}@{HOST}/{REPO}"]
)
async def test_a_credential_gh_quotes_back_inside_a_sentence_never_reaches_the_error(monkeypatch, configured):
    """`gh` does not echo the refused reference alone, it quotes it inside a sentence.

    Real `gh` (2.96.0) answers a credentialed `--repo` with `Could not resolve to a Repository with the name
    '<value>'. (repository)`, and the two schemeless spellings a git remote can take — scp
    `user:pass@host:path` and `user:pass@host/path`, both values `tracker_config.repo` accepts — were
    recognised only on a whole-string match, which those quotes and that trailing period make impossible.
    """
    _configure(monkeypatch, **{"tracker_config.repo": configured})
    _install(monkeypatch, (1, "", f"GraphQL: Could not resolve to a Repository with the name '{configured}'. (repo)"))

    with pytest.raises(TrackerError, match="could not resolve it to a repository") as raised:
        await adapter.GithubAdapter().find_issues(status="ready")

    message = str(raised.value)
    assert CANARY not in message, f"gh's own sentence carried the configured credential through: {message}"
    assert HOST in message, f"the failure must still name the repository gh refused: {message}"


@pytest.mark.anyio
async def test_a_pathless_credentialed_authority_never_reaches_the_error(monkeypatch):
    """A `user:pass@host` with no path or port at all was not stripped.

    `git credential fill`/`.netrc` hand back exactly this shape, and so does a GHE operator pasting a
    credentialed base host against `--repo`'s `HOST/OWNER/REPO` grammar. The other schemeless patterns each
    require something after the host, so telling this from a bare `user@host` address needs the colon.
    """
    configured = f"x-access-token:{CANARY}@{HOST}"
    _configure(monkeypatch, **{"tracker_config.repo": configured})
    _install(monkeypatch, (1, "", f"GraphQL: Could not resolve to a Repository with the name '{configured}'. (repo)"))

    with pytest.raises(TrackerError, match="could not resolve it to a repository") as raised:
        await adapter.GithubAdapter().find_issues(status="ready")

    message = str(raised.value)
    assert CANARY not in message, f"a pathless credentialed authority leaked through gh's own sentence: {message}"
    assert HOST in message, f"the failure must still name the host gh refused: {message}"


@pytest.mark.anyio
async def test_a_colon_less_pathless_credential_never_reaches_the_error(monkeypatch):
    """A bare `<token>@host` with no colon was still not stripped.

    GitHub's own documented PAT-in-URL form uses the token as the username with nothing after it —
    `https://<PAT>@github.com/...` — which is identical to an email address once free of its scheme and path,
    so no generic pattern can tell them apart without mangling genuine addresses. `tracker_config.repo` is
    never legitimately an email, so this is caught by matching its configured value directly.
    """
    configured = f"{CANARY}@{HOST}"
    _configure(monkeypatch, **{"tracker_config.repo": configured})
    _install(monkeypatch, (1, "", f"GraphQL: Could not resolve to a Repository with the name '{configured}'. (repo)"))

    with pytest.raises(TrackerError, match="could not resolve it to a repository") as raised:
        await adapter.GithubAdapter().find_issues(status="ready")

    message = str(raised.value)
    assert CANARY not in message, f"a colon-less pathless credential leaked through gh's own sentence: {message}"
    assert HOST in message, f"the failure must still name the host gh refused: {message}"


@pytest.mark.anyio
async def test_a_real_email_address_in_a_comment_body_is_still_left_alone(monkeypatch, board):
    """Control for the exact-match pass: it must not catch ordinary content.

    Nothing here holds a credential for that pass to match, and a real address in a comment body is the case
    the generic pattern deliberately does not touch either.
    """
    _install(monkeypatch, (1, "", "gh: Not Found (HTTP 404)"))

    with pytest.raises(TrackerError) as raised:
        await adapter.GithubAdapter().post_comment("7", "cc someone@example.com for visibility")

    assert "someone@example.com" in str(raised.value), (
        f"a real address with no configured credential to match must not be touched: {raised.value}"
    )


@pytest.mark.anyio
async def test_a_credential_embedded_in_a_comment_body_never_reaches_the_error(monkeypatch, board):
    """A `--body` is free-form caller text, so a credentialed reference in it sits mid-sentence.

    The body reaches every `gh` failure through `_shown`, and a reference pasted mid-sentence never matched a
    whole-value pattern. The text around it survives, or the failure cannot say which comment failed.
    """
    _install(monkeypatch, (1, "", "gh: Not Found (HTTP 404)"))

    with pytest.raises(TrackerError) as raised:
        await adapter.GithubAdapter().post_comment("7", f"ping x-access-token:{CANARY}@{HOST}/{REPO} done")

    message = str(raised.value)
    assert CANARY not in message, f"a credential in a comment body leaked through the argv: {message}"
    assert "ping" in message and "done" in message, f"the rest of the body must still be shown: {message}"


@pytest.mark.anyio
async def test_a_project_value_holding_the_self_reference_syntax_is_reported_verbatim(monkeypatch):
    """`@me` is legitimate syntax, and an empty userinfo is not a credential to strip.

    The schemeless pattern allowed zero characters before the `@`, so `@me/abc` was reported back as
    `me/abc` — a value nobody set, in the one message whose whole job is to name the value that is wrong.
    """
    _configure(monkeypatch, **{"tracker_config.project": "@me/abc"})
    fake = _install(monkeypatch)

    with pytest.raises(TrackerError, match=r"tracker_config\.project must be") as raised:
        await adapter.GithubAdapter().find_issues(status="ready")

    assert "'@me/abc'" in str(raised.value), f"a value with no credential in it must be shown as set: {raised.value}"
    assert fake.calls == [], f"an unusable project value must be refused before any gh call: {fake.calls}"


@pytest.mark.anyio
@pytest.mark.parametrize(
    "configured",
    [
        f"https://x-access-token:{CANARY}@{HOST}/orgs/octocat/projects",
        f"https://x-access-token:{CANARY}@{HOST}/orgs/octocat/projects/3",
    ],
)
async def test_a_credential_in_the_configured_project_never_reaches_the_error_message(monkeypatch, configured):
    """`tracker_config.project` is the other configured value, and it reaches more messages than one.

    The first spelling is refused as malformed; the second parses as `<owner>/<number>` with the whole URL as
    the owner, and the owner is named by the failure of every board read, write and verification here. So the
    owner must be shaped like a login or `@me`, which is all `gh --owner` takes.
    """
    _configure(monkeypatch, **{"tracker_config.project": configured})
    fake = _install(monkeypatch)

    with pytest.raises(TrackerError, match=r"tracker_config\.project must be") as raised:
        await adapter.GithubAdapter().find_issues(status="ready")

    message = str(raised.value)
    assert CANARY not in message, f"a credential in the configured project leaked into an error: {message}"
    assert adapter._stripped_of_credentials(configured) in message, (
        f"the failure must still show the sanitised value the operator has to go and fix: {message}"
    )
    assert fake.calls == [], f"an unusable project value must be refused before any gh call: {fake.calls}"


@pytest.mark.anyio
async def test_only_issue_cards_answer_an_issue_search(monkeypatch):
    """`find_issues` owes the caller issues, and a board column holds PR and draft cards too.

    `gh issue view` reads a pull request URL without complaint, so a PR card came back as an issue — which
    the duplicate-work checks in the plan and spec skills read as prior work.
    """
    _configure(monkeypatch)
    # the fake answers no `issue view` for this URL, so reading it fails the test rather than passing quietly
    pull = "https://github.com/octocat/repo/pull/8"
    items = {
        "items": [
            {"id": "ITEM_1", "status": "Ready", "type": "Task", "content": _content(7, ISSUE_URL, "Issue")},
            {"id": "ITEM_2", "status": "Ready", "type": "Task", "content": _content(8, pull, "PullRequest")},
            {"id": "ITEM_3", "status": "Ready", "type": "Task", "title": "a draft", "content": {"type": "DraftIssue"}},
        ],
        "totalCount": 3,
    }
    fake = _BoardReads(items, {ISSUE_URL: _list_row()})
    monkeypatch.setattr(adapter, "subprocess", fake)

    found = await adapter.GithubAdapter().find_issues(status="ready")

    assert [item["url"] for item in found["issues"]] == [ISSUE_URL], f"a non-issue card leaked in: {found}"
    assert (found["count"], found["is_last"]) == (1, True), found
    reads = [call for call in fake.calls if call[1:3] == ["issue", "view"]]
    assert [call[3] for call in reads] == [ISSUE_URL], (
        f"a pull request card must be excluded before it costs a read: {fake.calls}"
    )


@pytest.mark.anyio
async def test_a_card_with_no_content_type_is_a_failure_rather_than_a_guess(monkeypatch):
    """Guessing "issue" publishes a PR as one; guessing "not an issue" drops a real issue silently."""
    _configure(monkeypatch)
    fake = _BoardReads(_board_items([ISSUE_URL], kinds=[None]), {ISSUE_URL: _list_row()})
    monkeypatch.setattr(adapter, "subprocess", fake)

    with pytest.raises(TrackerError, match="no content type"):
        await adapter.GithubAdapter().find_issues(status="ready")

    assert not any(call[1:3] == ["issue", "view"] for call in fake.calls), (
        f"an unclassifiable card must not be read as an issue: {fake.calls}"
    )


@pytest.mark.anyio
async def test_a_card_with_neither_a_content_type_nor_a_url_is_a_failure_not_a_silent_drop(monkeypatch):
    """The url-less drop swallowed the malformed card before the type check saw it.

    A `DraftIssue` legitimately has no URL and is excluded silently, since nothing here can read one. A card
    with no URL *and* no content type is not a draft, so dropping it takes a card off a complete page.
    """
    _configure(monkeypatch)
    draft = {"id": "ITEM_1", "status": "Ready", "type": "Task", "content": {"type": "DraftIssue"}}
    malformed = {"id": "ITEM_2", "status": "Ready", "type": "Task", "content": {}}
    issue = {"id": "ITEM_3", "status": "Ready", "type": "Task", "content": _content(7, ISSUE_URL, "Issue")}

    drafts_only = _BoardReads({"items": [draft, issue], "totalCount": 2}, {ISSUE_URL: _list_row()})
    monkeypatch.setattr(adapter, "subprocess", drafts_only)
    found = await adapter.GithubAdapter().find_issues(status="ready")
    assert [item["url"] for item in found["issues"]] == [ISSUE_URL], f"a draft card must not answer: {found}"

    monkeypatch.setattr(
        adapter, "subprocess", _BoardReads({"items": [malformed, issue], "totalCount": 2}, {ISSUE_URL: _list_row()})
    )
    with pytest.raises(TrackerError, match="no content type") as raised:
        await adapter.GithubAdapter().find_issues(status="ready")

    assert "ITEM_2" in str(raised.value), f"the failure must name the card it cannot read: {raised.value}"


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("card", "reason"),
    [
        ({"id": "ITEM_1", "status": "Ready", "type": "Task", "content": None}, "REDACTED"),
        ({"id": "ITEM_1", "status": "Ready", "type": "Task"}, "no content key at all"),
        ({"id": "ITEM_1", "status": "Ready", "type": "Task", "content": "REDACTED"}, "content that is not an object"),
    ],
)
async def test_a_card_the_token_may_not_view_is_skipped_rather_than_failing_every_read(monkeypatch, card, reason):
    """The url-less guard could not tell a documented board state from a broken payload.

    Projects v2 returns an item the credential may not view as `REDACTED` and `gh` renders that card's
    `content` as `null`, so raising on it broke `find_issues` and — the index being built for the whole board
    — `get_issue` on every other issue too. Only "no content object at all" is skipped, including a `content`
    that is not an object; a `content` present but empty is still the unreadable shape the test above covers.
    """
    _configure(monkeypatch)
    issue = {"id": "ITEM_2", "status": "Ready", "type": "Task", "content": _content(7, ISSUE_URL, "Issue")}
    items = {"items": [card, issue], "totalCount": 2}

    monkeypatch.setattr(adapter, "subprocess", _BoardReads(items, {ISSUE_URL: _list_row()}))
    found = await adapter.GithubAdapter().find_issues(status="ready")

    assert [item["url"] for item in found["issues"]] == [ISSUE_URL], (
        f"a card the token cannot view ({reason}) must not take the rest of the board with it: {found}"
    )
    assert (found["count"], found["is_last"]) == (1, True), found

    _install(monkeypatch, _json(_issue_view()), _json(items))
    read = await adapter.GithubAdapter().get_issue("7")

    assert (read["url"], read["status"]) == (ISSUE_URL, "ready"), (
        f"one unviewable card poisoned the board index every other read goes through: {read}"
    )


@pytest.mark.anyio
async def test_an_unset_repo_scopes_the_search_to_the_repo_gh_resolves_not_the_whole_board(monkeypatch):
    """Unset means "the repo `gh` resolves here", exactly as `_repo_args()` means it for every write.

    A board may span repositories, so treating unset as "no repo filter" answered a queue query with
    another repository's work — work no other verb in this adapter would have touched.
    """
    _configure(monkeypatch, **{"tracker_config.repo": ""})
    elsewhere = "https://github.com/octocat/other-repo/issues/3"
    fake = _BoardReads(_board_items([ISSUE_URL, elsewhere]), {ISSUE_URL: _list_row()}, resolved_repo="OctoCat/Repo")
    monkeypatch.setattr(adapter, "subprocess", fake)

    found = await adapter.GithubAdapter().find_issues(status="ready")

    assert [item["url"] for item in found["issues"]] == [ISSUE_URL], (
        f"another repository's card answered this repository's queue: {found}"
    )
    assert fake.calls[0][1:] == ["repo", "view", *REPO_VIEW_ARGS], (
        f"an unset repo names no reference, so gh resolves the working directory's: {fake.calls[0]}"
    )
    reads = [call for call in fake.calls if call[1:3] == ["issue", "view"]]
    assert [call[3] for call in reads] == [ISSUE_URL], (
        f"the resolved repo must scope the candidates before any of them is read: {fake.calls}"
    )


@pytest.mark.anyio
async def test_a_repo_gh_cannot_resolve_is_a_failure_not_a_board_wide_search(monkeypatch):
    """No repository to scope to must fail loudly, not widen the search to every repo on the board."""
    _configure(monkeypatch, **{"tracker_config.repo": ""})
    fake = _BoardReads(_board_items([ISSUE_URL]), {ISSUE_URL: _list_row()}, resolved_repo="")
    monkeypatch.setattr(adapter, "subprocess", fake)

    with pytest.raises(TrackerError, match="working directory") as raised:
        await adapter.GithubAdapter().find_issues(status="ready")

    assert "tracker_config.repo" in str(raised.value), f"the failure must say how to fix it: {raised.value}"
    assert [call[1:3] for call in fake.calls] == [["repo", "view"]], (
        f"an unresolved repo must not fall back to reading the whole board: {fake.calls}"
    )


@pytest.mark.anyio
async def test_a_filter_that_matches_nothing_stops_at_the_read_bound_instead_of_scanning_the_column(monkeypatch):
    """`limit` cannot bound the reads when `text` rejects every candidate after it has been read.

    Each rejected candidate is one `gh issue view` subprocess, individually bounded by `TIMEOUT_SECONDS`
    and in aggregate by nothing, so a wide column turned a query into minutes and then reported nothing
    — indistinguishable from an empty board. The bound fails instead, saying what to narrow.
    """
    _configure(monkeypatch)
    monkeypatch.setattr(adapter, "MAX_BOARD_READS", 3)
    urls = [f"https://github.com/octocat/repo/issues/{number}" for number in range(1, 7)]
    views = {
        url: {**_list_row(number=number, url=url), "body": "nothing a needle matches"}
        for number, url in enumerate(urls, start=1)
    }
    fake = _BoardReads(_board_items(urls), views)
    monkeypatch.setattr(adapter, "subprocess", fake)

    with pytest.raises(TrackerError, match="narrow") as raised:
        await adapter.GithubAdapter().find_issues(status="ready", text="widget")

    assert "3" in str(raised.value), f"the failure must name the bound it hit: {raised.value}"
    reads = [call for call in fake.calls if call[1:3] == ["issue", "view"]]
    assert len(reads) == adapter.MAX_BOARD_READS, (
        f"the bound must stop the reads rather than report after them all: {len(reads)} reads"
    )


@pytest.mark.anyio
async def test_a_column_wider_than_the_read_bound_still_answers_a_plain_page(monkeypatch):
    """The bound is on reads, not on the column: with no text or parent filter, `limit` bounds them.

    Refusing a query that costs `limit + 1` reads because the column behind it is large would break the
    queue query this verb exists for, on exactly the busy board where it matters most.
    """
    _configure(monkeypatch)
    monkeypatch.setattr(adapter, "MAX_BOARD_READS", 3)
    urls = [f"https://github.com/octocat/repo/issues/{number}" for number in range(1, 7)]
    views = {url: _list_row(number=number, url=url) for number, url in enumerate(urls, start=1)}
    fake = _BoardReads(_board_items(urls), views)
    monkeypatch.setattr(adapter, "subprocess", fake)

    found = await adapter.GithubAdapter().find_issues(status="ready", limit=2)

    assert (found["count"], found["is_last"]) == (2, False), f"a page of a wide column must still come back: {found}"
    reads = [call for call in fake.calls if call[1:3] == ["issue", "view"]]
    assert len(reads) == 3, f"one read past the page is all a bounded page costs: {len(reads)} reads"


@pytest.mark.anyio
async def test_the_read_bound_reached_with_a_full_page_returns_it_as_a_truncated_page(monkeypatch):
    """A page the caller asked for is not worth discarding, and must not be called complete either.

    Raising here would throw away results that are correct; `is_last: true` would claim the board holds
    nothing else, which is the false completeness this whole path keeps growing.
    """
    _configure(monkeypatch)
    monkeypatch.setattr(adapter, "MAX_BOARD_READS", 3)
    urls = [f"https://github.com/octocat/repo/issues/{number}" for number in range(1, 7)]
    views = {
        url: {**_list_row(number=number, url=url), "body": "the widget" if number <= 2 else "unrelated"}
        for number, url in enumerate(urls, start=1)
    }
    fake = _BoardReads(_board_items(urls), views)
    monkeypatch.setattr(adapter, "subprocess", fake)

    found = await adapter.GithubAdapter().find_issues(status="ready", text="widget", limit=2)

    assert [item["url"] for item in found["issues"]] == urls[:2], f"the matches read must survive: {found}"
    assert (found["count"], found["is_last"]) == (2, False), (
        f"a page the bound cut short must report itself unfinished: {found}"
    )
    reads = [call for call in fake.calls if call[1:3] == ["issue", "view"]]
    assert len(reads) == 3, f"the bound must still bound the reads: {len(reads)}"


@pytest.mark.anyio
async def test_a_candidate_read_that_returns_no_issue_is_a_failure_not_a_result(monkeypatch):
    """A zero-exit read with no url is a failed read, as `get_issue` already treats it.

    Without the check the card became a result whose `id` and `url` were empty strings: a caller handed
    an issue it cannot then read, inside a page reporting itself complete.
    """
    _configure(monkeypatch)
    fake = _BoardReads(_board_items([ISSUE_URL]), {ISSUE_URL: {}})
    monkeypatch.setattr(adapter, "subprocess", fake)

    with pytest.raises(TrackerError, match="returned no issue"):
        await adapter.GithubAdapter().find_issues(status="ready")


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("filters", "expected"),
    [({"status": "in_progress"}, "unknown canonical status"), ({"issue_type": "story"}, "unknown canonical type")],
)
async def test_an_unrecognised_status_or_type_token_is_refused_not_answered_with_an_empty_page(
    monkeypatch, board, filters, expected
):
    """A token that matches no card is a bad query, and this was the only verb here answering it as data.

    `in_progress` for `in-progress` matched nothing and answered `count: 0, is_last: true`, which the
    duplicate-work checks in the plan and spec skills read as "no prior work on this".
    """
    fake = _install(monkeypatch)

    with pytest.raises(TrackerError, match=expected):
        await adapter.GithubAdapter().find_issues(**filters)

    assert fake.calls == [], f"a token no board value can match must be refused before any gh call: {fake.calls}"


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("filters", "drift", "field", "requested"),
    [
        ({"status": "ready"}, {"status_options": ("Backlog", "Up Next", "Done")}, "Status", "Ready"),
        ({"issue_type": "task"}, {"type_options": ("Epic", "Chore")}, "Type", "Task"),
    ],
)
async def test_a_board_name_the_config_does_not_match_fails_instead_of_emptying_the_page(
    monkeypatch, filters, drift, field, requested
):
    """Only the write path noticed board/config drift; the read path went quiet.

    The write path checks the native name the `columns.*` config maps to against the board's real field
    options. The read path compared canonical tokens instead, and `canonical_status`/`canonical_type` pass a
    board value no configured column names through unchanged — so a renamed column, or a `Type` option
    outside `Epic`/`Task`/`Bug`, matched no card and answered `count: 0, is_last: true` from a live board.
    """
    _configure(monkeypatch)
    fake = _BoardReads(
        # the card sits in the drifted column on purpose: it is the work the caller would be told is absent
        _board_items([ISSUE_URL], status="Up Next", issue_type="Chore"),
        {ISSUE_URL: _list_row()},
        fields=_board_fields(**drift),
    )
    monkeypatch.setattr(adapter, "subprocess", fake)

    with pytest.raises(TrackerError, match="has no option matching") as raised:
        await adapter.GithubAdapter().find_issues(**filters)

    message = str(raised.value)
    assert f"{field!r}" in message and f"{requested!r}" in message, (
        f"the failure must name the field and the option the config asked for: {message}"
    )
    assert all(option in message for option in drift[f"{field.lower()}_options"]), (
        f"the failure must name what the board actually offers, as the write path's does: {message}"
    )
    assert "empty page" in message, f"the failure must say the search was refused, not answered: {message}"
    assert not any(call[1:3] == ["issue", "view"] for call in fake.calls), (
        f"a filter no board value can match must not cost a candidate read: {fake.calls}"
    )


@pytest.mark.anyio
@pytest.mark.parametrize("fields", [{"totalCount": 5}, {"fields": {}}, {}])
async def test_a_field_list_with_no_field_list_is_a_failure_not_a_boardless_board(monkeypatch, fields):
    """A board whose field options cannot be read must not read as a board with none.

    `field-list` went through the same tolerant `_as_list` the board-drift check exists to catch drift
    through, so an unreadable answer misdiagnosed itself as `columns.*` drift and sent whoever read the
    failure to fix configuration that was never wrong. `_as_list` stays tolerant on purpose elsewhere.
    """
    _configure(monkeypatch)
    fake = _BoardReads(_board_items([ISSUE_URL]), {ISSUE_URL: _list_row()}, fields=fields)
    monkeypatch.setattr(adapter, "subprocess", fake)

    with pytest.raises(TrackerError, match="no list of fields"):
        await adapter.GithubAdapter().find_issues(status="ready")


@pytest.mark.anyio
async def test_a_card_whose_url_holds_no_repository_is_a_failure_not_a_silent_drop(monkeypatch):
    """An unreadable URL was dropped like another repo's card.

    The repository comparison runs before the issue-card check and read "no pair in this URL" as "not this
    repository", so the card left the candidate set silently and the unclassifiable-card failure never saw it.
    """
    _configure(monkeypatch)
    fake = _BoardReads(_board_items(["https://github.com/issues"]), {})
    monkeypatch.setattr(adapter, "subprocess", fake)

    with pytest.raises(TrackerError, match="no owner/repo") as raised:
        await adapter.GithubAdapter().find_issues(status="ready")

    assert REPO in str(raised.value), f"the failure must name the repository it could not compare: {raised.value}"


@pytest.mark.anyio
async def test_a_board_whose_names_match_the_config_still_answers_with_its_matches(monkeypatch):
    """The control for the check above: nothing drifted, so the page must come back, one resolve deep."""
    _configure(monkeypatch)
    fake = _BoardReads(_board_items([ISSUE_URL], status="Ready", issue_type="Task"), {ISSUE_URL: _list_row()})
    monkeypatch.setattr(adapter, "subprocess", fake)

    found = await adapter.GithubAdapter().find_issues(status="ready", issue_type="task")

    assert [item["url"] for item in found["issues"]] == [ISSUE_URL], f"a matching board lost its card: {found}"
    assert (found["count"], found["is_last"]) == (1, True), found
    assert len([call for call in fake.calls if call[1:3] == ["project", "view"]]) == 1, (
        f"both filters must share one board resolution, as two writes in one call do: {fake.calls}"
    )


@pytest.mark.anyio
async def test_a_board_larger_than_one_read_fails_instead_of_answering_from_its_first_page(monkeypatch, board):
    """`item-list` reports the board's `totalCount` beside a list `--limit ITEM_LIMIT` has truncated.

    Measured against the real `gh`: a board of 65 items answers `--limit 3` with three items and
    `totalCount: 65`. Every caller of the board read treats it as the whole board — `is_last`, the
    preflight's reachability check, the write-back verification's "the card is not there".
    """
    truncated = {**_board_items([ISSUE_URL]), "totalCount": 2}
    fake = _install(monkeypatch, _repo_view(), _json(truncated))

    with pytest.raises(TrackerError, match="ITEM_LIMIT") as raised:
        await adapter.GithubAdapter().find_issues(status="ready")

    assert "2" in str(raised.value) and adapter.ITEM_LIMIT in str(raised.value), (
        f"the failure must name both counts so it is actionable: {raised.value}"
    )
    assert not any(call[1:3] == ["issue", "view"] for call in fake.calls), (
        f"a board that cannot be read completely must not be answered from partially: {fake.calls}"
    )


@pytest.mark.anyio
@pytest.mark.parametrize(
    "count",
    [{"totalCount": "1"}, {"totalCount": 1.0}, {"totalCount": True}, {"totalCount": False}, {"totalCount": None}, {}],
)
async def test_a_board_read_whose_item_count_is_unreadable_is_a_failure_not_a_skipped_check(monkeypatch, board, count):
    """The completeness check fired only for a clean `int`, so drift bypassed it.

    A `totalCount` of `"65"` — or a float, a bool, a null, or an absent key — skipped the guard and the
    truncated read was answered from as though it were whole. `gh` prints the count for every board, so an
    unreadable one is a shape this adapter must not read a board out of.
    """
    _install(monkeypatch, _repo_view(), _json({"items": _board_items([ISSUE_URL])["items"], **count}))

    with pytest.raises(TrackerError, match="item count"):
        await adapter.GithubAdapter().find_issues(status="ready")


@pytest.mark.anyio
@pytest.mark.parametrize("payload", [{"totalCount": 5}, {"items": {}, "totalCount": 0}, {}])
async def test_a_board_read_with_no_item_list_is_a_failure_not_an_empty_board(monkeypatch, board, payload):
    """`_as_list` is tolerant by design, and tolerance here reads an unreadable board as an empty one.

    The shared helper stays tolerant, because the relations it also parses are legitimately absent, so the
    check lives in `_raw_items` where a missing `items` key means the board was not read at all.
    """
    _install(monkeypatch, _repo_view(), _json(payload))

    with pytest.raises(TrackerError, match="no list of items"):
        await adapter.GithubAdapter().find_issues(status="ready")


@pytest.mark.anyio
async def test_a_repo_gh_answers_with_something_other_than_one_pair_is_a_failure(monkeypatch):
    """A zero-exit answer this cannot compare a card against is as invisible as an empty board.

    `gh repo view` prints one `nameWithOwner`, so anything else is a shape this adapter does not know how
    to scope a search by — and scoping by it silently would filter every card out while the page still
    reported itself complete.
    """
    _configure(monkeypatch)
    fake = _BoardReads(_board_items([ISSUE_URL]), {ISSUE_URL: _list_row()}, resolved_repo="not-a-pair")
    monkeypatch.setattr(adapter, "subprocess", fake)

    with pytest.raises(TrackerError, match="not one owner/repo pair"):
        await adapter.GithubAdapter().find_issues(status="ready")

    assert [call[1:3] for call in fake.calls] == [["repo", "view"]], (
        f"an unusable answer must not fall back to reading the whole board: {fake.calls}"
    )


@pytest.mark.anyio
async def test_a_board_entry_that_is_not_an_item_object_is_a_failure_not_a_shorter_board(monkeypatch, board):
    """Filtering unreadable entries out is the same silent shortening as truncating the read."""
    payload = {"items": [_board_items([ISSUE_URL])["items"][0], "junk"], "totalCount": 2}
    _install(monkeypatch, _repo_view(), _json(payload))

    with pytest.raises(TrackerError, match="other than an item object"):
        await adapter.GithubAdapter().find_issues(status="ready")


@pytest.mark.anyio
async def test_a_genuinely_empty_board_is_still_an_empty_page(monkeypatch, board):
    """The counterpart to the check above: `items: []` is a real answer and must not raise."""
    _install(monkeypatch, _repo_view(), _json({"items": [], "totalCount": 0}), *_resolution())

    found = await adapter.GithubAdapter().find_issues(status="ready")

    assert (found["count"], found["is_last"], found["issues"]) == (0, True, []), (
        f"a board with nothing on it is an empty page, completely read: {found}"
    )


@pytest.mark.anyio
async def test_the_write_verification_retry_tolerates_a_board_read_the_search_paths_refuse(monkeypatch, board):
    """The write's verifying re-read must tolerate a board payload a search is right to refuse.

    A board `gh` pages through internally can transiently answer with a `totalCount` its items disagree with,
    so raising inside the retry loop aborts the retry on its first attempt and reports a landed write as
    failed. On a search and the preflight the same payload must still fail, because there completeness is
    what makes the answer true rather than something a later read can correct.
    """
    monkeypatch.setattr(adapter.time, "sleep", lambda _seconds: None)
    hiccup, malformed = {"items": [], "totalCount": 3}, {"items": {}, "totalCount": 0}
    _install(
        monkeypatch,
        _json({"url": ISSUE_URL}),
        _json(PROJECT_VIEW),
        _json(_fields()),
        _json(_items()),
        (0, "", ""),
        _json(hiccup),
        _json(malformed),
        _json(_items(status="In progress")),
    )

    moved = await adapter.GithubAdapter().set_status("7", "in-progress")

    assert moved == {"id": ISSUE_URL, "status": "in-progress", "native": "In Progress"}, (
        f"a transient board-read hiccup must not report a landed write as failed: {moved}"
    )

    for payload, expected in ((hiccup, "ITEM_LIMIT"), (malformed, "no list of items")):
        _install(monkeypatch, _repo_view(), _json(payload))
        with pytest.raises(TrackerError, match=expected):
            await adapter.GithubAdapter().find_issues(status="ready")


@pytest.mark.anyio
async def test_a_board_read_failure_that_is_not_about_scopes_keeps_its_own_preflight_message(monkeypatch, board):
    """The scopeless-token fallback reads the board, and only `gh` refusing that read is a scope problem.

    A board too large for one call, or a payload this adapter will not parse, is a correctly credentialled
    setup with a different fault; relabelling it sends the reader to `gh auth refresh` for nothing.
    """
    _install(
        monkeypatch, (0, "gh version 2.96.0 (2025-01-01)\n", ""), (0, _auth_status(), ""), _json({"totalCount": 5})
    )

    with pytest.raises(TrackerError, match="no list of items") as raised:
        await adapter.GithubAdapter().preflight()

    assert "auth refresh" not in str(raised.value), (
        f"a board-shape failure must not be reported as a missing token scope: {raised.value}"
    )


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("result", "expected"),
    [
        (_json({}), "no list of issues"),
        ((0, "", ""), "no list of issues"),
        (_json({"issues": {}}), "no list of issues"),
        (_json("not a list"), "no list of issues"),
        (_json([_list_row(), "junk"]), "other than an issue object"),
    ],
)
async def test_an_unreadable_issue_list_is_a_failure_not_an_empty_page(monkeypatch, board, result, expected):
    """The path with no board filter never got the hardening the board-filtered path has.

    `gh issue list` went through the deliberately tolerant `_as_list`, so a response this cannot read came
    back as `count: 0, is_last: true` — the one wrong answer a caller cannot tell from the truth.
    """
    _install(monkeypatch, result)

    with pytest.raises(TrackerError, match=expected):
        await adapter.GithubAdapter().find_issues()


@pytest.mark.anyio
async def test_a_listed_row_with_no_url_is_a_failure_not_an_unaddressable_result(monkeypatch, board):
    """The url-less row the board path and `get_issue` both refuse was a found issue here.

    It came back as `{"id": "", "url": ""}`: a result the caller cannot then read, comment on or move,
    because `_checked_ref` rejects the empty reference every follow-up call would pass.
    """
    fake = _install(monkeypatch, _json([{key: value for key, value in _list_row().items() if key != "url"}]))

    with pytest.raises(TrackerError, match="no issue URL"):
        await adapter.GithubAdapter().find_issues()

    assert [call[1:3] for call in fake.calls] == [["issue", "list"]], (
        f"an unreadable page must fail before the board is read for it: {fake.calls}"
    )


@pytest.mark.anyio
async def test_a_card_whose_content_is_not_an_object_does_not_break_a_board_write(monkeypatch, board):
    """The non-dict-`content` guard covered one of the three sites that read `content`.

    The board-item lookup a write does and the write's verifying re-read did not have it, so the same
    `content: "REDACTED"` card `find_issues` tolerates left `set_status` as a raw `AttributeError`.
    """
    unviewable = {"id": "ITEM_9", "status": "Ready", "type": "Task", "content": "REDACTED"}
    board_read = {"items": [unviewable, *_items(status="In progress")["items"]], "totalCount": 2}
    _install(
        monkeypatch,
        _json({"url": ISSUE_URL}),
        _json(PROJECT_VIEW),
        _json(_fields()),
        _json(board_read),
        (0, "", ""),
        _json(board_read),
    )

    moved = await adapter.GithubAdapter().set_status("7", "in-progress")

    assert moved == {"id": ISSUE_URL, "status": "in-progress", "native": "In Progress"}, (
        f"a card the credential may not view must not break the write's board scan or its re-read: {moved}"
    )


@pytest.mark.anyio
async def test_a_repository_with_no_matching_issues_is_still_an_empty_page(monkeypatch, board):
    """The counterpart to the check above: `gh issue list` printing `[]` is a real, complete answer."""
    _install(monkeypatch, _json([]), _json(_items(present=False)))

    found = await adapter.GithubAdapter().find_issues()

    assert (found["count"], found["is_last"], found["issues"]) == (0, True, []), found


@pytest.mark.anyio
async def test_a_non_positive_limit_is_refused_rather_than_forwarded_to_gh(monkeypatch, board):
    """`--limit 0` asks `gh` for every issue; the other adapter refuses it, and so must this one."""
    fake = _install(monkeypatch)

    with pytest.raises(TrackerError, match="limit must be a positive number of issues"):
        await adapter.GithubAdapter().find_issues(limit=0)

    assert fake.calls == [], "the refusal must come before any gh call"


@pytest.mark.anyio
async def test_get_issue_and_find_issues_agree_on_every_shared_key(monkeypatch, board):
    """A caller that filters a search result then reads the issue must see one spelling, not two."""
    items = _items(status="In review", issue_type="Epic")
    _install(monkeypatch, _json(_issue_view()), _json(items))
    full = await adapter.GithubAdapter().get_issue("7")
    _install(monkeypatch, _json([_list_row()]), _json(items))
    summary = (await adapter.GithubAdapter().find_issues())["issues"][0]

    assert set(summary) < set(full), f"a search result must carry a subset of get_issue's keys: {set(summary)}"
    differing = {key: (summary[key], full[key]) for key in summary if summary[key] != full[key]}
    assert not differing, f"the two verbs canonicalise shared keys differently: {differing}"


@pytest.mark.anyio
async def test_assign_uses_the_native_add_assignee_flag_and_reports_the_resolved_account(monkeypatch, board):
    """`@me` is the request; the resolved login is the evidence, and it is what the caller gets.

    Both adapters report a resolved account here, so one shape covers both. Reading it back is also
    the only way to know the write landed on the identity the caller expected.
    """
    fake = _install(
        monkeypatch,
        _json({"login": "octocat"}),
        (0, f"{ISSUE_URL}\n", ""),
        (0, json.dumps({"assignees": [{"login": "octocat"}]}), ""),
    )

    assigned = await adapter.GithubAdapter().assign("7")

    assert fake.calls[0][1:] == ["api", "user"], f"'@me' must be resolved to a login to check against: {fake.calls}"
    assert fake.calls[1][1:] == ["issue", "edit", "7", *REPO_ARGS, "--add-assignee", "@me"], fake.calls[1]
    assert assigned == {"id": ISSUE_URL, "assignee": "octocat"}, assigned


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("assignees", "reason"),
    [([], "no assignee at all"), ([{"login": "hubot"}], "somebody else's issue")],
)
async def test_an_assignment_the_read_back_does_not_confirm_is_a_failure(monkeypatch, board, assignees, reason):
    """`--add-assignee` is a no-op on an already-assigned issue and exits zero either way.

    So a non-empty assignee list proves someone owns the issue, not that this account does; reporting
    the first login back would fabricate a confirmation of a write that never happened.
    """
    fake = _install(
        monkeypatch,
        _json({"login": "octocat"}),
        (0, f"{ISSUE_URL}\n", ""),
        (0, json.dumps({"assignees": assignees}), ""),
    )

    with pytest.raises(TrackerError, match="unconfirmed"):
        await adapter.GithubAdapter().assign("7")

    assert len(fake.calls) == 3, f"the read-back must happen before the result is trusted ({reason})"


@pytest.mark.anyio
@pytest.mark.parametrize("owners", [["hubot"], ["OctoCat", "hubot"]])
async def test_a_claim_leaves_an_issue_somebody_else_owns_alone_and_names_them(monkeypatch, board, owners):
    read = _json({"url": ISSUE_URL, "assignees": [{"login": login} for login in owners]})
    fake = _install(monkeypatch, _json({"login": "octocat"}), read)

    claimed = await adapter.GithubAdapter().assign("7", unless_taken=True)

    assert claimed == {"id": ISSUE_URL, "taken_by": ["hubot"]}
    assert not any("edit" in call for call in fake.calls), fake.calls


@pytest.mark.anyio
@pytest.mark.parametrize("owners", [[], ["OctoCat"]])
async def test_a_claim_assigns_an_issue_nobody_or_this_account_owns(monkeypatch, board, owners):
    fake = _install(
        monkeypatch,
        _json({"login": "octocat"}),
        _json({"url": ISSUE_URL, "assignees": [{"login": login} for login in owners]}),
        (0, f"{ISSUE_URL}\n", ""),
        _json({"assignees": [{"login": "octocat"}]}),
    )

    assert await adapter.GithubAdapter().assign("7", unless_taken=True) == {"id": ISSUE_URL, "assignee": "octocat"}
    assert any("--add-assignee" in call for call in fake.calls)


@pytest.mark.anyio
async def test_assign_refuses_anyone_but_me_before_calling_gh(monkeypatch, board):
    fake = _install(monkeypatch)

    with pytest.raises(TrackerError, match="only self-assignment"):
        await adapter.GithubAdapter().assign("7", "octocat")

    assert fake.calls == [], "refusing must be a refusal, not a silent self-assignment"


@pytest.mark.anyio
async def test_link_parent_uses_the_native_parent_flag(monkeypatch, board):
    fake = _install(monkeypatch, (0, f"{ISSUE_URL}\n", ""))

    linked = await adapter.GithubAdapter().link_parent("7", PARENT_URL)

    assert fake.calls[0][1:] == ["issue", "edit", "7", *REPO_ARGS, "--parent", PARENT_URL], fake.calls[0]
    assert linked == {"id": ISSUE_URL, "parent": PARENT_URL}, linked


@pytest.mark.anyio
async def test_add_dependency_uses_add_blocked_by_and_verifies_the_relation(monkeypatch, board):
    fake = _install(
        monkeypatch,
        (0, f"{ISSUE_URL}\n", ""),
        _json({"blockedBy": {"nodes": [{"number": 4, "url": BLOCKER_URL}], "totalCount": 1}}),
    )

    added = await adapter.GithubAdapter().add_dependency("7", "4")

    assert fake.calls[0][1:] == ["issue", "edit", "7", *REPO_ARGS, "--add-blocked-by", "4"], fake.calls[0]
    assert fake.calls[1][1:] == ["issue", "view", ISSUE_URL, *REPO_ARGS, "--json", "blockedBy"], fake.calls[1]
    assert added == {"id": ISSUE_URL, "blocked_by": "4", "verified": True}, added


@pytest.mark.anyio
async def test_add_dependency_fails_when_the_relation_does_not_read_back(monkeypatch, board):
    """`verified: True` has to mean it: an empty re-read is a failure, not a warning."""
    _install(monkeypatch, (0, f"{ISSUE_URL}\n", ""), _json({"blockedBy": {"nodes": [], "totalCount": 0}}))

    with pytest.raises(TrackerError, match="does not read back"):
        await adapter.GithubAdapter().add_dependency("7", "4")


def _blocked(*urls: str, total: int | None = None) -> tuple[int, str, str]:
    nodes = [{"number": int(url.rsplit("/", 1)[-1]), "url": url} for url in urls]
    count = len(nodes) if total is None else total
    return _json({"url": ISSUE_URL, "blockedBy": {"nodes": nodes, "totalCount": count}})


OTHER_REPO_BLOCKER = "https://github.com/other/place/issues/4"


@pytest.mark.anyio
async def test_remove_dependency_removes_the_one_relation_and_reads_it_back(monkeypatch, board):
    fake = _install(
        monkeypatch,
        _json({"url": BLOCKER_URL}),
        _blocked(OTHER_REPO_BLOCKER, BLOCKER_URL),
        (0, f"{ISSUE_URL}\n", ""),
        _blocked(OTHER_REPO_BLOCKER),
    )

    removed = await adapter.GithubAdapter().remove_dependency("7", "4")

    edits = [call[1:] for call in fake.calls if "edit" in call]
    assert edits == [["issue", "edit", ISSUE_URL, *REPO_ARGS, "--remove-blocked-by", BLOCKER_URL]]
    assert fake.calls[1][1:] == ["issue", "view", "7", *REPO_ARGS, "--json", "url,blockedBy"], fake.calls[1]
    assert removed == {"id": ISSUE_URL, "blocked_by": "4", "verified": True, "removed": True}


@pytest.mark.anyio
@pytest.mark.parametrize("others", [(), (OTHER_REPO_BLOCKER,)], ids=["none", "same-number-elsewhere"])
async def test_remove_dependency_writes_nothing_when_the_relation_is_not_there(monkeypatch, board, others):
    fake = _install(monkeypatch, _json({"url": BLOCKER_URL}), _blocked(*others))

    removed = await adapter.GithubAdapter().remove_dependency("7", "4")

    assert removed == {"id": ISSUE_URL, "blocked_by": "4", "verified": True, "removed": False}
    assert not any("edit" in call for call in fake.calls), fake.calls


@pytest.mark.anyio
async def test_remove_dependency_does_not_call_a_relation_absent_from_a_page_cut_short(monkeypatch, board):
    fake = _install(monkeypatch, _json({"url": BLOCKER_URL}), _blocked(OTHER_REPO_BLOCKER, total=51))

    with pytest.raises(TrackerError, match="nothing was removed"):
        await adapter.GithubAdapter().remove_dependency("7", "4")

    assert not any("edit" in call for call in fake.calls), fake.calls


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("after", "says"),
    [
        (_blocked(BLOCKER_URL), "still blocks"),
        (_blocked(OTHER_REPO_BLOCKER, total=51), "cannot be confirmed"),
        (_json({"blockedBy": {"nodes": [{"number": 4}], "totalCount": 1}}), "cannot be confirmed"),
    ],
    ids=["still-there", "cut-short", "no-url"],
)
async def test_remove_dependency_fails_when_the_relation_is_not_seen_to_be_gone(monkeypatch, board, after, says):
    _install(monkeypatch, _json({"url": BLOCKER_URL}), _blocked(BLOCKER_URL), (0, f"{ISSUE_URL}\n", ""), after)

    with pytest.raises(TrackerError, match=says):
        await adapter.GithubAdapter().remove_dependency("7", "4")


NAMELESS_BLOCKER = _json({"url": ISSUE_URL, "blockedBy": {"nodes": [{"number": 4}], "totalCount": 1}})
"""A blocker that `gh` gives by its number alone, which may be another repository's issue 4."""


@pytest.mark.anyio
async def test_remove_dependency_does_not_call_a_relation_absent_beside_a_blocker_without_a_url(monkeypatch, board):
    fake = _install(monkeypatch, _json({"url": BLOCKER_URL}), NAMELESS_BLOCKER)

    with pytest.raises(TrackerError, match="nothing was removed"):
        await adapter.GithubAdapter().remove_dependency("7", "4")

    assert not any("edit" in call for call in fake.calls), fake.calls


@pytest.mark.anyio
async def test_add_label_returns_every_label_the_issue_still_carries(monkeypatch, board):
    fake = _install(monkeypatch, (0, f"{ISSUE_URL}\n", ""), _json({"labels": [{"name": "shipyard"}, {"name": "bug"}]}))

    labelled = await adapter.GithubAdapter().add_label("7", "bug")

    assert fake.calls[0][1:] == ["issue", "edit", "7", *REPO_ARGS, "--add-label", "bug"], fake.calls[0]
    assert labelled == {"id": ISSUE_URL, "labels": ["shipyard", "bug"]}, (
        f"the labels already on the issue must survive the write: {labelled}"
    )


@pytest.mark.anyio
async def test_add_label_fails_when_the_label_is_not_there_afterwards(monkeypatch, board):
    _install(monkeypatch, (0, f"{ISSUE_URL}\n", ""), _json({"labels": [{"name": "shipyard"}]}))

    with pytest.raises(TrackerError, match="is not on"):
        await adapter.GithubAdapter().add_label("7", "bug")


@pytest.mark.anyio
async def test_update_issue_and_post_comment_report_what_the_write_returned(monkeypatch, board):
    fake = _install(monkeypatch, (0, f"{ISSUE_URL}\n", ""), (0, f"{COMMENT_URL}\n", ""))

    updated = await adapter.GithubAdapter().update_issue("7", "new body")
    posted = await adapter.GithubAdapter().post_comment("7", "hello")

    assert fake.calls[0][1:] == ["issue", "edit", "7", *REPO_ARGS, "--body", "new body"], fake.calls[0]
    assert fake.calls[1][1:] == ["issue", "comment", "7", *REPO_ARGS, "--body", "hello"], fake.calls[1]
    assert updated == {"id": ISSUE_URL, "updated": True, "url": ISSUE_URL}, updated
    assert posted == {"id": ISSUE_URL, "comment_id": "1", "url": COMMENT_URL}, posted


@pytest.mark.anyio
async def test_update_issue_sends_only_the_flags_it_was_given(monkeypatch, board):
    fake = _install(monkeypatch, *[(0, f"{ISSUE_URL}\n", "")] * 2)

    updated = await adapter.GithubAdapter().update_issue("7", title="A new name")
    await adapter.GithubAdapter().update_issue("7", "new body", "Both")

    assert fake.calls[0][1:] == ["issue", "edit", "7", *REPO_ARGS, "--title", "A new name"], fake.calls[0]
    assert updated == {"id": ISSUE_URL, "updated": True, "url": ISSUE_URL}, updated
    # The body comes last: a long one goes to `gh` on its stdin.
    assert fake.calls[1][1:] == ["issue", "edit", "7", *REPO_ARGS, "--title", "Both", "--body", "new body"]


ROOM_LINE = "Room: <https://example.com/room/1> meta epic; cut no tasks here"
BY_A_PERSON = "## Purpose\r\n\r\n> [!WARNING]\r\n> Ask @ana first\r\n\r\n- [ ] a *task*\r\n\r\n```\ncode\n```\n"


def _described(body: str) -> tuple[int, str, str]:
    return _json({"url": ISSUE_URL, "body": body})


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("body", "after"),
    [
        (BY_A_PERSON, f"{BY_A_PERSON}\n\n{ROOM_LINE}"),
        ("", ROOM_LINE),
        ("text about `<!--`", f"text about `<!--`\n\n{ROOM_LINE}"),
        (f"```\n{ROOM_LINE}\n```", f"```\n{ROOM_LINE}\n```\n\n{ROOM_LINE}"),
    ],
    ids=["written-by-a-person", "empty", "a-comment-mark-in-code", "the-line-stands-only-in-code"],
)
async def test_add_line_appends_after_a_blank_line_and_reads_back(monkeypatch, board, body, after):
    fake = _install(monkeypatch, _described(body), (0, f"{ISSUE_URL}\n", ""), _described(after))

    added = await adapter.GithubAdapter().add_line("7", ROOM_LINE)

    assert fake.calls[1][1:] == ["issue", "edit", ISSUE_URL, *REPO_ARGS, "--body", after], fake.calls[1]
    assert added == {"id": ISSUE_URL, "url": ISSUE_URL, "created": True}


@pytest.mark.anyio
@pytest.mark.parametrize(
    "there",
    [
        ROOM_LINE,
        "Room: https://example.com/room/1 meta epic; cut no tasks here",
        "**Room:** [https://example.com/room/1](https://example.com/room/1) meta epic; cut no tasks here",
    ],
)
async def test_add_line_writes_nothing_when_a_paragraph_reads_the_same(monkeypatch, board, there):
    fake = _install(monkeypatch, _described(f"Purpose\n\n{there}\n\nmore"))

    added = await adapter.GithubAdapter().add_line("7", ROOM_LINE)

    assert len(fake.calls) == 1, fake.calls
    assert added == {"id": ISSUE_URL, "url": ISSUE_URL, "created": False}


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("there", "line", "created"),
    [
        ("Blocked by #5 <!-- m -->", "Blocked by #5", False),
        ("<b>Blocked by #5</b>", "Blocked by #5", False),
        ('<a id="x"></a>Blocked by #5', "Blocked by #5", False),
        ("<p>Blocked by #5</p>", "Blocked by #5", False),
        ("Blocked<br>by #5", "Blocked by #5", False),
        ('Blocked by #5<br clear="all">and #6', "Blocked by #5 and #6", False),
        ('Blocked by #5<br clear="all">and #6', "Blocked by #5and #6", True),
        ("<b>![Blocked by #5](u)</b>", "Blocked by #5", False),
        ("Use <name> here", "Use `<name>` here", True),
    ],
)
async def test_add_line_reads_html_in_a_stored_body_as_the_page_shows_it(monkeypatch, board, there, line, created):
    """A tag or a comment is not shown, so the words around it are the line, and a tag is not its name in code."""
    fake = _install(monkeypatch, _described(there), (0, f"{ISSUE_URL}\n", ""), _described(f"{there}\n\n{line}"))

    assert (await adapter.GithubAdapter().add_line("7", line))["created"] is created
    assert len(fake.calls) == (3 if created else 1), fake.calls


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("body", "line", "says"),
    [
        ("```\ncode", ROOM_LINE, "open code block or HTML comment"),
        ("~~~\ncode\n```", ROOM_LINE, "open code block or HTML comment"),
        ("text\n\n<!-- hidden", ROOM_LINE, "open code block or HTML comment"),
        ("x" * (adapter.GithubAdapter.body_limit - 20), ROOM_LINE, "this tracker takes"),
        ("text", "- item", "not one paragraph"),
        ("text", "<!-- hidden -->", "not one paragraph"),
        ("text", "<p align=center>Blocked by #5</p>", "not one paragraph"),
    ],
    ids=[
        "open-fence",
        "fence-closed-by-the-wrong-mark",
        "open-comment",
        "too-long",
        "not-a-paragraph",
        "a-comment",
        "a-tag-that-the-converter-cannot-read",
    ],
)
async def test_add_line_refuses_what_it_cannot_add_before_any_write(monkeypatch, board, body, line, says):
    fake = _install(monkeypatch, _described(body))

    with pytest.raises(TrackerError, match=says):
        await adapter.GithubAdapter().add_line("7", line)
    assert len(fake.calls) == 1, fake.calls


@pytest.mark.anyio
@pytest.mark.parametrize("line", LOSSY_LINES + HTML_LINES)
async def test_add_line_refuses_a_line_that_loses_a_part_before_any_write(monkeypatch, board, line):
    fake = _install(monkeypatch, _described("Purpose"))

    with pytest.raises(TrackerError, match="would not show all of this line"):
        await adapter.GithubAdapter().add_line("7", line)
    assert len(fake.calls) == 1, fake.calls


@pytest.mark.anyio
@pytest.mark.parametrize("line", [line for line, _ in KEPT_LINES])
async def test_add_line_writes_a_line_that_keeps_every_part(monkeypatch, board, line):
    after = f"Purpose\n\n{line}"
    fake = _install(monkeypatch, _described("Purpose"), (0, f"{ISSUE_URL}\n", ""), _described(after))

    assert (await adapter.GithubAdapter().add_line("7", line))["created"] is True
    assert fake.calls[1][-1] == after, fake.calls[1]


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("body", "read_back"),
    [
        (BY_A_PERSON, _described(BY_A_PERSON)),
        (BY_A_PERSON, _described(f"Another purpose\n\n{ROOM_LINE}")),
        ("Purpose", _described(f"Purpose was changed\n\n{ROOM_LINE}")),
        (BY_A_PERSON, (1, "", "HTTP 502")),
    ],
    ids=["the-line-is-missing", "earlier-text-differs", "the-last-paragraph-was-added-to", "no-answer"],
)
async def test_add_line_says_that_the_line_may_be_there_when_the_read_back_is_wrong(
    monkeypatch, board, body, read_back
):
    _install(monkeypatch, _described(body), (0, f"{ISSUE_URL}\n", ""), read_back)

    with pytest.raises(TrackerError, match=r"line may be on 7 now, and the edit history .* former body"):
        await adapter.GithubAdapter().add_line("7", ROOM_LINE)


@pytest.mark.anyio
@pytest.mark.parametrize("asked", ["7", "#7", ISSUE_URL])
async def test_read_comments_gives_one_reference_for_every_spelling_and_reads_no_board(monkeypatch, board, asked):
    thread = [
        {
            "id": "IC_1",
            "author": {"login": "octocat"},
            "createdAt": "2026-07-31T00:00:00Z",
            "includesCreatedEdit": True,
            "url": COMMENT_URL,
            "body": "first",
        },
        {"id": "IC_2", "author": None, "createdAt": "2026-07-31T00:00:01Z", "body": None},
    ]
    fake = _install(monkeypatch, _json({"url": ISSUE_URL, "comments": thread}))

    read = await adapter.GithubAdapter().read_comments(asked)

    assert [c[1:] for c in fake.calls] == [["issue", "view", asked, *REPO_ARGS, "--json", "url,comments"]]
    assert read == {
        "issue": "https://github.com/octocat/repo/issues/7",
        "comments": [
            {
                "id": "IC_1",
                "url": "https://github.com/octocat/repo/issues/7#issuecomment-1",
                "author": "octocat",
                "created": "2026-07-31T00:00:00Z",
                "edited": True,
                "body": "first",
            },
            {"id": "IC_2", "url": "", "author": "", "created": "2026-07-31T00:00:01Z", "edited": None, "body": ""},
        ],
        "comments_truncated": False,
    }


@pytest.mark.anyio
@pytest.mark.parametrize(
    "answer",
    [{"comments": []}, {"url": ISSUE_URL, "comments": "none"}, {"url": ISSUE_URL, "comments": {"nodes": []}}],
    ids=["no-url", "a-string", "an-unknown-wrapper"],
)
async def test_read_comments_fails_on_an_answer_it_cannot_read(monkeypatch, board, answer):
    _install(monkeypatch, _json(answer))
    with pytest.raises(TrackerError):
        await adapter.GithubAdapter().read_comments("7")


def _account_reads(fake: _FakeSubprocess) -> int:
    return sum(call[1:] == ["api", "user"] for call in fake.calls)


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("assignees", "taken_by"),
    [
        ([{"login": "OctoCat"}], []),
        ([{"login": "OctoCat"}, {"login": "hubot"}, {"login": "Mona"}], ["hubot", "Mona"]),
        ([{"login": "hubot"}, {"id": "U_1"}], None),
    ],
    ids=["only-this-account", "others-beside-it", "one-without-a-login"],
)
async def test_get_issue_names_everybody_assigned_but_this_account(monkeypatch, board, assignees, taken_by):
    view = {**_issue_view(), "assignees": assignees}
    _install(monkeypatch, _json(view), _json(_items()), _json({"login": "octocat"}))

    assert (await adapter.GithubAdapter().get_issue("7"))["taken_by"] == taken_by


@pytest.mark.anyio
@pytest.mark.parametrize(("answer", "taken_by"), [({"assignees": []}, []), ({}, None)], ids=["nobody", "not-said"])
async def test_get_issue_asks_for_no_account_while_nobody_is_assigned(monkeypatch, board, answer, taken_by):
    view = {key: value for key, value in _issue_view().items() if key != "assignees"}
    fake = _install(monkeypatch, _json({**view, **answer}), _json(_items()))

    assert (await adapter.GithubAdapter().get_issue("7"))["taken_by"] == taken_by

    assert "assignees" in fake.calls[0][-1].split(","), fake.calls[0]
    assert _account_reads(fake) == 0


@pytest.mark.anyio
@pytest.mark.parametrize(
    "failure",
    [(1, "", "HTTP 403: Resource not accessible by integration"), _json({}), _json([])],
    ids=["refused", "no-login", "not-an-object"],
)
async def test_an_account_that_cannot_be_read_costs_get_issue_only_taken_by(monkeypatch, board, failure):
    """The failure is not kept, and the first account that can be read is, for every adapter after it."""
    read = [_json({**_issue_view(), "assignees": [{"login": "hubot"}]}), _json(_items())]
    fake = _install(monkeypatch, *read, failure, *read, _json({"login": "octocat"}), *read)

    answers = [await adapter.GithubAdapter().get_issue("7") for _ in range(3)]

    assert [answer["taken_by"] for answer in answers] == [None, ["hubot"], ["hubot"]]
    assert answers[0]["title"] == TITLE
    assert _account_reads(fake) == 2


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("word", "public"), [("PUBLIC", True), ("PRIVATE", False), ("INTERNAL", False), ("SECRET", None), (None, None)]
)
async def test_is_public_reads_the_repository_the_issue_itself_is_in(monkeypatch, board, word, public):
    """The issue was moved: the number and the configured repository lead elsewhere than GitHub's own answer."""
    moved = "https://ghe.example.com/hubot/other/issues/12"
    fake = _install(monkeypatch, _json({"url": moved}), _json({"visibility": word}))

    assert await adapter.GithubAdapter().is_public(ISSUE_URL) is public

    assert [call[1:] for call in fake.calls] == [
        ["issue", "view", ISSUE_URL, *REPO_ARGS, "--json", "url"],
        ["repo", "view", "https://ghe.example.com/hubot/other", "--json", "visibility"],
    ]


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("asked", "answers"),
    [
        ("not-an-issue", []),
        ("7", [(1, "", "HTTP 502")]),
        ("7", [_json({})]),
        ("7", [_json({"url": "https://github.com/octocat"})]),
        ("7", [_json({"url": ISSUE_URL}), (1, "", "HTTP 502")]),
        ("7", [_json({"url": ISSUE_URL}), _json({})]),
    ],
    ids=["bad-reference", "issue-unread", "no-url", "no-repository", "repository-unread", "no-visibility"],
)
async def test_is_public_is_not_known_after_any_fault(monkeypatch, board, asked, answers):
    fake = _install(monkeypatch, *answers)
    assert await adapter.GithubAdapter().is_public(asked) is None
    assert len(fake.calls) == len(answers)


def test_as_read_is_the_body_itself():
    body = "# A_b\r\n\n<details>\n\n*x*  \n"
    assert adapter.GithubAdapter().as_read(body) == body


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("stderr", "refused"),
    [
        ("HTTP 401: Bad credentials (https://api.github.com/graphql)\nTry authenticating with:  gh auth login", True),
        ("HTTP 403: Resource not accessible by integration (https://api.github.com/graphql)", True),
        (
            "GraphQL: Could not resolve to an issue or pull request with the number of 7. (repository.issue)\n",
            True,
        ),
        ("GraphQL: Could not resolve to a Repository with the name 'octocat/repo'. (repository)", True),
        ("GraphQL: Body is too long (maximum is 65536 characters) (addComment)", True),
        ("GraphQL: Resource not accessible by personal access token (addComment)", True),
        ("GraphQL: octocat does not have the correct permissions to execute `AddComment` (addComment)", True),
        ("HTTP 408: Request Timeout (https://api.github.com/graphql)", False),
        ("HTTP 429: Too Many Requests (https://api.github.com/graphql)", False),
        ("HTTP 502: Bad Gateway (https://api.github.com/graphql)\nHTTP 404", False),
        ("GraphQL: Something went wrong while executing your query. (addComment)", False),
        ("GraphQL: Something went wrong while executing your query.", False),
        (
            "GraphQL: Body is too long (maximum is 65536 characters) (addComment), Something went wrong (addComment)",
            False,
        ),
        ('Post "https://api.github.com/graphql": read: connection reset by peer', False),
        ("", False),
    ],
)
async def test_a_failed_comment_is_a_refusal_only_when_gh_proves_nothing_was_written(
    monkeypatch, board, stderr, refused
):
    """The body quotes a refusal in each case, as a message that shows the command would: only stderr counts."""
    _install(monkeypatch, (1, "", stderr))
    with pytest.raises(TrackerError) as failure:
        await adapter.GithubAdapter().post_comment("7", "HTTP 404: Not Found")
    assert failure.value.refused is refused


@pytest.fixture
def own_gh(monkeypatch, board, tmp_path) -> Path:
    """An executable `gh` of the test's own, the only one on PATH: it keeps its arguments and its stdin beside it."""
    script = tmp_path / "gh"
    script.write_text(
        f'#!/bin/sh\nprintf "%s\\n" "$@" > "$0.args"\n/bin/cat > "$0.stdin"\necho {COMMENT_URL}\n', encoding="utf-8"
    )
    script.chmod(0o755)
    # The first resolve runs `git`, which the new PATH does not have.
    adapter.config.resolve()
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setattr(adapter.config, "resolved_root", lambda: tmp_path)
    return script


@pytest.mark.anyio
async def test_a_body_too_long_for_one_argument_reaches_gh_whole_through_its_stdin(own_gh):
    """50,000 characters are within the tracker's limit, and 150,000 bytes over what Linux takes as one argument."""
    body = "\u4e2d" * 50_000

    posted = await adapter.GithubAdapter().post_comment("7", body)

    assert posted["comment_id"] == "1"
    assert own_gh.with_suffix(".stdin").read_text(encoding="utf-8") == body
    assert own_gh.with_suffix(".args").read_text(encoding="utf-8").splitlines()[-2:] == ["--body-file", "-"]
    await adapter.GithubAdapter().post_comment("7", "short")
    assert own_gh.with_suffix(".stdin").read_text(encoding="utf-8") == ""


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("body", "break_it", "says"),
    [
        ("x", lambda gh: gh.unlink(), "not installed or not on PATH"),
        ("x", lambda gh: gh.chmod(0o644), "could not be started: Permission denied"),
        ("a\x00b", lambda gh: None, "could not be started: embedded null byte"),
        ("a\ud800b", lambda gh: None, "could not be started: .*surrogates not allowed"),
    ],
    ids=["no gh", "gh is not executable", "a null character", "half a pair"],
)
async def test_a_gh_that_never_ran_is_a_refusal_as_nothing_was_written(own_gh, body, break_it, says):
    break_it(own_gh)
    with pytest.raises(TrackerError, match=says) as failure:
        await adapter.GithubAdapter().post_comment("7", body)
    assert failure.value.refused is True
    assert not own_gh.with_suffix(".args").exists()


@pytest.mark.anyio
async def test_half_a_pair_in_a_text_for_stdin_is_a_refusal_before_gh_is_called(monkeypatch, board):
    fake = _install(monkeypatch, (0, f"{COMMENT_URL}\n", ""))
    with pytest.raises(TrackerError, match="surrogates not allowed") as failure:
        await adapter.GithubAdapter().post_comment("7", "\ud800" * 200_000)
    assert failure.value.refused is True and fake.calls == []


@pytest.mark.anyio
@pytest.mark.parametrize("status", [0, 1])
@pytest.mark.parametrize("to", ["", " >&2"], ids=["stdout", "stderr"])
async def test_a_gh_that_ran_and_printed_a_byte_that_is_no_text_is_no_refusal(own_gh, status, to):
    own_gh.write_text(f"#!/bin/sh\nprintf '{COMMENT_URL}\\377'{to}\nexit {status}\n", encoding="utf-8")
    with pytest.raises(TrackerError, match=r"^gh issue comment 7 .* ran, but") as failure:
        await adapter.GithubAdapter().post_comment("7", "x")
    assert failure.value.refused is False


@pytest.mark.anyio
async def test_a_file_that_is_no_text_is_not_downloaded_as_a_changed_one(own_gh, monkeypatch, tmp_path):
    monkeypatch.setattr(adapter, "_resolve_gist", lambda issue, name: ("g1", name, ""))
    own_gh.write_text("#!/bin/sh\nprintf 'caf\\351'\n", encoding="utf-8")
    with pytest.raises(TrackerError, match="is not UTF-8 text"):
        await adapter.GithubAdapter().attachment_download("7", "a.txt", tmp_path / "a.txt")
    assert not (tmp_path / "a.txt").exists()


@pytest.mark.anyio
async def test_no_failure_of_an_edit_or_an_unconfirmed_comment_is_a_refusal(monkeypatch, board):
    """`gh issue edit` sends several writes, so a 4xx may follow one that landed."""
    _install(monkeypatch, (1, "", "HTTP 404: Not Found (https://api.github.com/graphql)"), (0, "", ""))
    with pytest.raises(TrackerError) as edited:
        await adapter.GithubAdapter().add_label("7", "bug")
    with pytest.raises(TrackerError) as unconfirmed:
        await adapter.GithubAdapter().post_comment("7", "hello")
    assert (edited.value.refused, unconfirmed.value.refused) == (False, False)


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("result", "reason"),
    [((0, "", ""), "printing nothing"), ((1, "", "HTTP 404"), "exiting non-zero")],
)
async def test_a_write_gh_did_not_confirm_is_never_a_silent_success(monkeypatch, board, result, reason):
    _install(monkeypatch, result)

    with pytest.raises(TrackerError, match=r"gh issue edit"):
        await adapter.GithubAdapter().update_issue("7", f"new body ({reason})")


@pytest.mark.anyio
async def test_a_new_verbs_blocking_gh_work_also_runs_off_the_event_loop_thread(monkeypatch, board):
    fake = _install(monkeypatch, (0, f"{ISSUE_URL}\n", ""), _json({"labels": [{"name": "bug"}]}))

    await adapter.GithubAdapter().add_label("7", "bug")

    loop_thread = threading.get_ident()
    assert fake.threads, "no gh call was recorded, so nothing was proved about where it ran"
    assert all(ident != loop_thread for ident in fake.threads), (
        f"gh ran on the event loop thread ({loop_thread}); the new verbs are async in name only. "
        f"Observed: {fake.threads}"
    )


@pytest.mark.anyio
async def test_a_credential_in_a_new_verbs_command_output_never_reaches_its_error(monkeypatch, board):
    monkeypatch.setenv("SHIPYARD_TEST_TOKEN", "s3cr3t-value-not-for-logs")
    _install(monkeypatch, (1, "", "bad credentials: s3cr3t-value-not-for-logs"))

    with pytest.raises(TrackerError) as raised:
        await adapter.GithubAdapter().set_status("7", "done")

    assert "s3cr3t-value-not-for-logs" not in str(raised.value), "a held credential leaked into an error"


@pytest.mark.anyio
async def test_no_new_verb_writes_to_stdout(monkeypatch, board, capsys):
    _install(monkeypatch, _json(_issue_view()), _json(_items()))
    await adapter.GithubAdapter().get_issue("7")
    _install(monkeypatch, (1, "", "boom"))
    with pytest.raises(TrackerError):
        await adapter.GithubAdapter().add_label("7", "bug")

    assert capsys.readouterr().out == "", "stdout carries JSON-RPC frames; one stray line desynchronises the client"


@pytest.mark.anyio
async def test_type_convert_sets_the_board_type_on_an_existing_issue_and_reads_it_back(monkeypatch, board):
    """Converting a type is the same board single-select write `create_issue` makes, on an older card."""
    fake = _install(
        monkeypatch,
        _json({"url": ISSUE_URL}),
        _json(PROJECT_VIEW),
        _json(_fields()),
        _json(_items()),
        (0, "", ""),
        _json(_items(issue_type="Epic")),
    )

    converted = await adapter.GithubAdapter().type_convert("7", "epic")

    assert [call[1:] for call in fake.calls] == [
        ["issue", "view", "7", *REPO_ARGS, "--json", "url"],
        ["project", "view", *OWNER_ARGS],
        ["project", "field-list", *OWNER_ARGS, "--limit", "10000"],
        ["project", "item-list", *OWNER_ARGS, "--limit", "10000"],
        [
            "project",
            "item-edit",
            "--id",
            "ITEM_1",
            "--project-id",
            "PVT_1",
            "--field-id",
            "F_type",
            "--single-select-option-id",
            "o_epic",
        ],
        ["project", "item-list", *OWNER_ARGS, "--limit", "10000"],
    ], fake.calls
    assert converted == {"id": ISSUE_URL, "type": "epic", "native": "Epic"}, converted


@pytest.mark.anyio
async def test_a_type_the_board_never_reads_back_is_a_failure_not_a_reported_conversion(monkeypatch, board):
    """`gh project item-edit` exits zero whether or not the value changed, so the re-read is the evidence."""
    monkeypatch.setattr(adapter.time, "sleep", lambda _seconds: None)
    _install(
        monkeypatch,
        _json({"url": ISSUE_URL}),
        _json(PROJECT_VIEW),
        _json(_fields()),
        _json(_items()),
        (0, "", ""),
        *([_json(_items(issue_type="Task"))] * adapter.VERIFY_ATTEMPTS),
    )

    with pytest.raises(TrackerError, match="treat the board update as failed"):
        await adapter.GithubAdapter().type_convert("7", "epic")


@pytest.mark.anyio
async def test_type_convert_refuses_an_unknown_canonical_token_before_it_calls_gh(monkeypatch, board):
    fake = _install(monkeypatch)

    with pytest.raises(TrackerError, match="unknown canonical type"):
        await adapter.GithubAdapter().type_convert("7", "story")

    assert fake.calls == [], "an unmappable type must fail before a card is touched"


GIST_DESCRIPTION = "shipyard artifact 7"


class _RealisticGist(_FakeSubprocess):
    """A fake `gh` that reproduces the one `gist view` behaviour a canned reply cannot: the header.

    Real `gh gist view <id> --raw` prepends the gist's *description* and a blank line; naming the file with
    `--filename` returns that file's bytes alone. The canned fakes above answer the same content for either
    argv, so both gist readers shipped without `--filename` and their tests agreed with them until a live run
    disagreed. This fake encodes the distinction so a mock cannot be satisfied by the wrong call.
    """

    def __init__(self, comments: tuple[int, str, str], content: str) -> None:
        super().__init__()
        self._comments = comments
        self._content = content

    def run(self, argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        self.calls.append(list(argv))
        self.kwargs.append(dict(kwargs))
        self.threads.append(threading.get_ident())
        head = argv[1:3]
        if head == ["issue", "view"]:
            code, out, err = self._comments
        elif head == ["gist", "view"]:
            named = "--filename" in argv
            out = self._content if named else f"{GIST_DESCRIPTION}\n\n{self._content}"
            code, err = 0, ""
        elif head == ["gist", "edit"]:
            code, out, err = 0, "", ""
        else:
            raise AssertionError(f"this fake was asked for an unexpected gh call: {argv}")
        return subprocess.CompletedProcess(argv, code, out, err)


@pytest.mark.anyio
async def test_a_gist_read_that_omits_the_filename_reads_the_description_into_the_artifact(
    monkeypatch, board, tmp_path
):
    """Both gist readers must name the file. Driven over a fake that tells the two argvs apart.

    Measured by a live run, not by the offline suite: the download wrote `<description>\n\n<transcript>` to
    disk and still reported success, and the update's read-back compared against a header it had itself asked
    for. The outcome each bug produced is asserted, not merely the flag, so dropping `--filename` fails here.
    """
    destination = tmp_path / "downloaded.txt"
    fake = _RealisticGist(_json({"comments": [_artifact_comment()]}), ARTIFACT_TEXT)
    monkeypatch.setattr(adapter, "subprocess", fake)

    await adapter.GithubAdapter().attachment_download("7", ARTIFACT_NAME, destination)
    written = destination.read_text(encoding="utf-8")
    assert GIST_DESCRIPTION not in written, f"the gist description leaked into the artifact: {written!r}"
    assert written == ARTIFACT_TEXT.strip(), written

    path = _artifact(tmp_path)
    fake = _RealisticGist(_json({"comments": [_artifact_comment()]}), path.read_text(encoding="utf-8"))
    monkeypatch.setattr(adapter, "subprocess", fake)

    replaced = await adapter.GithubAdapter().attachment_update("7", path)
    assert replaced["replaced"] == 1, (
        f"a replacement that landed was reported unconfirmed, which is what comparing against the "
        f"description header does: {replaced}"
    )


@pytest.mark.anyio
async def test_attachment_download_writes_the_raw_gist_the_artifact_comment_names(monkeypatch, board, tmp_path):
    fake = _install(monkeypatch, _json({"comments": [_artifact_comment()]}), (0, ARTIFACT_TEXT, ""))
    destination = tmp_path / "downloaded.txt"

    got = await adapter.GithubAdapter().attachment_download("7", ARTIFACT_NAME, destination)

    assert [call[1:] for call in fake.calls] == [
        ["issue", "view", "7", *REPO_ARGS, "--json", "comments"],
        ["gist", "view", GIST_ID, "--raw", "--filename", ARTIFACT_NAME],
    ], fake.calls
    assert destination.read_text(encoding="utf-8") == ARTIFACT_TEXT.strip(), (
        "the artifact's content must reach disk; gh's trailing newline is trimmed by the transport"
    )
    assert got == {
        "issue": "7",
        "filename": ARTIFACT_NAME,
        "id": GIST_ID,
        "bytes": len(ARTIFACT_TEXT.strip()),
        "path": str(destination),
    }, got


@pytest.mark.anyio
async def test_a_gist_that_reads_back_empty_is_not_downloaded_as_an_empty_file(monkeypatch, board, tmp_path):
    """A zero-byte file on disk reads exactly like an artifact that was never attached."""
    _install(monkeypatch, _json({"comments": [_artifact_comment()]}), (0, "", ""))
    destination = tmp_path / "downloaded.txt"

    with pytest.raises(TrackerError, match="read back empty"):
        await adapter.GithubAdapter().attachment_download("7", ARTIFACT_NAME, destination)

    assert not destination.exists(), "a failed download must leave nothing behind that reads as an artifact"


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("comments", "wanted", "count"),
    [
        (
            [_artifact_comment(), _artifact_comment(gist_url=OTHER_GIST_URL, comment_id="IC_2")],
            ARTIFACT_NAME,
            "2 artifacts",
        ),
        ([_artifact_comment()], "other.txt", "0 artifacts"),
    ],
    ids=["two-gists-one-filename", "no-such-artifact"],
)
async def test_a_name_matching_other_than_exactly_one_artifact_is_refused(
    monkeypatch, board, comments, wanted, count, tmp_path
):
    """Attaching one transcript twice leaves two gists under one name; reading either is unacceptable."""
    fake = _install(monkeypatch, _json({"comments": comments}))

    with pytest.raises(TrackerError) as raised:
        await adapter.GithubAdapter().attachment_download("7", wanted, tmp_path / "downloaded.txt")

    message = str(raised.value)
    assert count in message, f"the failure must say how many matched: {message}"
    assert ARTIFACT_NAME in message and GIST_ID in message, (
        f"the artifacts the comments do record are the actionable part: {message}"
    )
    assert len(fake.calls) == 1, "an unresolved name must not lead to a gist being read"


@pytest.mark.anyio
async def test_a_gist_id_names_one_of_two_artifacts_sharing_a_filename(monkeypatch, board, tmp_path):
    fake = _install(
        monkeypatch,
        _json({"comments": [_artifact_comment(), _artifact_comment(gist_url=OTHER_GIST_URL, comment_id="IC_2")]}),
        (0, "the second artifact\n", ""),
    )

    got = await adapter.GithubAdapter().attachment_download("7", "def456", tmp_path / "downloaded.txt")

    assert fake.calls[1][1:] == ["gist", "view", "def456", "--raw", "--filename", ARTIFACT_NAME], (
        f"the id must select the artifact, not the first namesake: {fake.calls[1]}"
    )
    assert got["id"] == "def456", got


@pytest.mark.anyio
async def test_attachment_update_replaces_the_gist_file_in_place_and_reads_it_back(monkeypatch, board, tmp_path):
    """`gh gist edit --filename <name> <source>` replaces a file, so the linked URL keeps working."""
    path = _artifact(tmp_path)
    fake = _install(monkeypatch, _json({"comments": [_artifact_comment()]}), (0, "", ""), (0, ARTIFACT_TEXT, ""))

    replaced = await adapter.GithubAdapter().attachment_update("7", path)

    assert [call[1:] for call in fake.calls] == [
        ["issue", "view", "7", *REPO_ARGS, "--json", "comments"],
        ["gist", "edit", GIST_ID, "--filename", ARTIFACT_NAME, str(path)],
        ["gist", "view", GIST_ID, "--raw", "--filename", ARTIFACT_NAME],
    ], fake.calls
    assert replaced == {
        "issue": "7",
        "filename": ARTIFACT_NAME,
        "id": GIST_ID,
        "gist_url": GIST_URL,
        "replaced": 1,
    }, replaced


@pytest.mark.anyio
@pytest.mark.parametrize(
    "comments",
    [[], [_artifact_comment(filename="some-other-artifact.txt")]],
    ids=["no-artifacts-at-all", "an-artifact-under-a-different-name"],
)
async def test_a_first_attachment_update_uploads_instead_of_refusing(monkeypatch, board, tmp_path, comments):
    """Zero existing is a plain upload by contract, so an issue with no namesake must not be a failure.

    Routing this through the exactly-one resolver made every first `attachment-update` fail on this
    tracker while the other performed one — a contract the seam states and only one side kept.
    """
    path = _artifact(tmp_path)
    fake = _install(monkeypatch, _json({"comments": comments}), *_happy_path())

    uploaded = await adapter.GithubAdapter().attachment_update("7", path)

    assert [call[1:3] for call in fake.calls] == [
        ["issue", "view"],
        ["gist", "create"],
        ["api", f"gists/{GIST_ID}"],
        ["issue", "comment"],
    ], f"a first update must attach the artifact the way attach-artifact does: {fake.calls}"
    assert uploaded == {
        "issue": "7",
        "filename": ARTIFACT_NAME,
        "id": GIST_ID,
        "gist_url": GIST_URL,
        "replaced": 0,
        "comment_url": COMMENT_URL,
    }, f"a first update must report replacing nothing, not report a supersede: {uploaded}"


@pytest.mark.anyio
async def test_an_update_naming_two_namesakes_still_refuses_rather_than_uploading_a_third(monkeypatch, board, tmp_path):
    """Only *zero* matches became an upload: which of two to overwrite is still unanswerable."""
    fake = _install(
        monkeypatch,
        _json({"comments": [_artifact_comment(), _artifact_comment(gist_url=OTHER_GIST_URL, comment_id="IC_2")]}),
    )

    with pytest.raises(TrackerError, match="2 artifacts"):
        await adapter.GithubAdapter().attachment_update("7", _artifact(tmp_path))

    assert len(fake.calls) == 1, f"an ambiguous name must not lead to a gist being written: {fake.calls}"


@pytest.mark.anyio
async def test_every_gh_call_runs_in_the_repository_the_configuration_resolved_against(monkeypatch, board, tmp_path):
    """`--repo` is optional, and an unqualified `gh` resolves its target repo from where it runs.

    Where it runs is not the consumer's checkout: a `pixi run <declared-task>` launch puts the server in
    the plugin's own checkout, which has an `origin` of its own, so a write with no `--repo` would land
    in the wrong repository and report success. Pinned to the resolved root instead, so the two agree.
    """
    elsewhere = tmp_path / "the-consumer-checkout"
    elsewhere.mkdir()
    monkeypatch.setattr(adapter.config, "resolved_root", lambda: elsewhere)
    fake = _install(monkeypatch, *_happy_path())

    await adapter.GithubAdapter().attach_artifact("1", _artifact(tmp_path))

    assert [call["cwd"] for call in fake.kwargs] == [elsewhere] * len(fake.calls), (
        f"a gh call ran somewhere other than the consumer's checkout: {fake.kwargs}"
    )


@pytest.mark.anyio
async def test_a_gist_still_holding_the_previous_artifact_is_not_a_completed_replacement(monkeypatch, board, tmp_path):
    """`gh gist edit` prints nothing and exits zero, so only the re-read says the new content landed."""
    _install(
        monkeypatch,
        _json({"comments": [_artifact_comment()]}),
        (0, "", ""),
        (0, "the previous transcript\n", ""),
    )

    with pytest.raises(TrackerError, match="does not read back"):
        await adapter.GithubAdapter().attachment_update("7", _artifact(tmp_path))


@pytest.mark.anyio
async def test_the_comment_attach_artifact_writes_is_the_one_the_lifecycle_verbs_find(monkeypatch, board, tmp_path):
    """The comment is this tracker's whole attachment index, so the write and the read must agree.

    Driven end to end rather than over a fixture: the body the attach verb actually posted is fed back to
    the resolver, so a reworded comment cannot pass by being reworded in the test too.
    """
    fake = _install(monkeypatch, *_happy_path())
    path = _artifact(tmp_path)
    await adapter.GithubAdapter().attach_artifact("1", path)
    posted = fake.calls[2][fake.calls[2].index("--body") + 1]

    _install(monkeypatch, _json({"comments": [{"id": "IC_1", "body": posted}]}), (0, ARTIFACT_TEXT, ""))
    got = await adapter.GithubAdapter().attachment_download("1", path.name, tmp_path / "downloaded.txt")

    assert got["id"] == GIST_ID, f"the lifecycle verbs could not find the gist attach-artifact linked: {posted!r}"


class _KeptGists(_FakeSubprocess):
    """A fake `gh` that keeps each uploaded file and posted comment, and answers later reads from them."""

    def __init__(self, *urls: str) -> None:
        super().__init__()
        self.urls = list(urls)
        self.gists: dict[str, str] = {}
        self.comments: list[dict[str, str]] = []

    def run(self, argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        match argv[1:]:
            case ["gist", "create", *_, path]:
                url = self.urls.pop(0)
                self.gists[url.rsplit("/", 1)[-1]] = Path(path).read_text(encoding="utf-8")
                out = url
            case ["api", _]:
                out = json.dumps({"public": False})
            case ["issue", "comment", *rest]:
                body = rest[rest.index("--body") + 1]
                self.comments.append({"id": f"IC_{len(self.comments) + 1}", "body": body})
                out = COMMENT_URL
            case ["issue", "view", *_]:
                out = json.dumps({"comments": self.comments})
            case ["gist", "view", gist_id, *_]:
                out = self.gists[gist_id]
            case _:
                raise AssertionError(f"this fake was asked for an unexpected gh call: {argv}")
        return subprocess.CompletedProcess(argv, 0, f"{out}\n", "")


@pytest.mark.anyio
async def test_two_uploads_of_one_filename_are_told_apart_by_id_through_the_tools(monkeypatch, board, tmp_path):
    monkeypatch.setattr(server.tracker, "adapter", adapter.GithubAdapter)
    monkeypatch.setattr(adapter, "subprocess", _KeptGists(GIST_URL, OTHER_GIST_URL))
    await check_two_uploads_of_one_filename("7", ("abc123", "def456"), tmp_path)


@pytest.mark.anyio
@pytest.mark.parametrize("kind", ["relates", "duplicates", "clones", "causes"])
async def test_add_link_refuses_every_kind_before_any_gh_call(monkeypatch, board, kind):
    """This adapter writes no link kind, and a comment or label would be a stand-in for one."""
    fake = _install(monkeypatch)

    with pytest.raises(TrackerError) as failure:
        await adapter.GithubAdapter().add_link("7", "8", kind)

    message = str(failure.value)
    assert kind in message and "does not support" in message, message
    assert fake.calls == [], f"a refusal must not touch gh: {fake.calls}"
