"""The one place that knows which concrete tracker is selected.

`skills/tracker/CONTRACT.md` states that tracker selection happens in exactly one place; this is that
place for the MCP deployment. Every tool in `sy_tools/server.py` asks `adapter()` for a
`TrackerAdapter` and speaks only canonical verbs to it, and `sy_tools/tests/test_tracker_seam.py`
fails the build if anything above this module names a tracker.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from mcp.server.mcpserver.exceptions import ToolError

from .. import config, records

STATUS_CONFIG_KEYS = {
    "backlog": "columns.backlog",
    "ready-to-spec": "columns.ready_to_spec",
    "ready": "columns.ready",
    "in-progress": "columns.in_progress",
    "in-review": "columns.in_review",
    "done": "columns.done",
}
"""Each canonical lifecycle status and the required config key naming this repo's column for it.

`skills/tracker/CONTRACT.md` is opinionated about the five columns, not their names: the name is a
required per-repo setting, and every adapter reads these same keys. The one exception is
`OPTIONAL_STATUSES`.
"""

OPTIONAL_STATUSES = {"ready-to-spec": "backlog"}
"""Each status a board may leave out, and the status whose column stands in for it while its key is unset."""

TYPE_NAMES = {"epic": "Epic", "task": "Task", "bug": "Bug"}
"""Each canonical issue type and the native name every current adapter happens to use for it.

No tracker is obliged to agree: an adapter whose native names differ maps its own and ignores this.
"""

LINK_KINDS = ("relates", "duplicates", "clones", "causes")
"""Every canonical non-blocking relation `add-link` records. Blocking is `add-dependency`, never a kind."""

TIMEOUT_SECONDS = 30
"""How long any single tracker transport call may take before it is a failure.

The transports are async, so a stalled call no longer wedges the calls queued behind it — but it still
holds a connection open, and a transport blocked on a credential prompt never returns at all. Every
adapter transport passes this to its own timeout and turns the expiry into a `TrackerError`.
"""

CODE_HOST = "github.com"
"""The host that the code host's command line asks when neither a link nor `GH_HOST` names one."""


def latest_comment(newest_first: list[dict], heading: str, with_newer: bool = False) -> dict:
    """The comment keys of a `get-issue` read narrowed to the newest comment whose body starts with `heading`.

    `with_newer` also keeps every comment posted after it, newest first, so the match comes last.
    """
    matching = [i for i, c in enumerate(newest_first) if c["body"].lstrip().startswith(heading)]
    kept = newest_first[0 if with_newer else matching[0] : matching[0] + 1] if matching else []
    return {"comments": kept, "comments_total": len(newest_first), "comments_matching": len(matching)}


def about_comments(
    newest_first: list[dict], on: str, heading: str | None = None, with_newer: bool = False, *, cut: bool = False
) -> dict:
    """What a `get-issue` read of the ticket `on` adds to its comment page, which `cut` says is not all there is.

    `records` has one line for each comment saved with data, oldest first, and of a kind without version and name
    one for the current comment alone. A review has one without data too, as it asks for an answer. It is read from
    the whole page, so a clash is named even when `heading` then narrows `comments` as `latest_comment` does.
    """
    current = records.current(newest_first, on, cut=cut)
    found = [records.line(read) for read in current if read.state != "old" or read.kind == "review"]
    narrowed = latest_comment(newest_first, heading, with_newer) if heading else {}
    return {**({"records": found} if found else {}), **narrowed}


class TrackerError(ToolError):
    """A tracker operation failed. Raised instead of exiting: the process serves other calls.

    An MCP `ToolError`, so the caller reads its message; the SDK hides any other exception's text."""

    refused: bool = False
    """Whether the tracker's own answer proves that the call that failed wrote nothing. False means not known.

    It speaks for that one call only: a verb that makes several may have written in an earlier one.
    """


@runtime_checkable
class TrackerAdapter(Protocol):
    """Every canonical verb of `skills/tracker/CONTRACT.md`, plus three reads that are no verb: core's only surface.

    The three have no tool of their own: core uses `read_comments` and `as_read` to check a comment before and
    after it posts one, and `is_public` to know who could read it.

    The per-method docstrings are what a verb *means*, independently of any tracker. Issue ids are
    opaque strings that round-trip untouched; only an adapter may interpret one.

    Three contract verbs have no method of their own, each being one of these writes carrying
    different content: `create-child` is `create_issue` with `parent` set, `post-log` is a
    `post_comment` carrying only a fenced JSON block, and `link-pr`'s durable half is a `post_comment`
    carrying the PR URL. Keeping them out means one write path per effect. Method, not tool: `post-log`
    does have a tool of its own above this seam, because that is where a machine log's heading and
    fence get assembled — the adapter still only ever sees the one finished string.

    The verbs are `async` because the transports are I/O-bound and the server serves calls
    concurrently: a slow upload must not block an unrelated tool call. An adapter with only a
    synchronous transport still presents an `async` verb and offloads the blocking work to a worker
    thread, so the seam stays uniform above this module.
    """

    name: str

    async def create_issue(self, issue_type: str, title: str, body: str = "", parent: str | None = None) -> dict:
        """Create an issue of canonical `issue_type` with `title` and Markdown `body`, under `parent` if given."""
        ...

    async def get_issue(self, issue: str, latest_comment_heading: str | None = None, with_newer: bool = False) -> dict:
        """Read one issue: title, Markdown body, canonical status and type, relations, labels, comments.

        With `latest_comment_heading`, `comments` holds only the newest comment whose body starts with it,
        and with `with_newer` those posted after it, plus the counts `latest_comment` adds. `ref` is the
        tracker's own reference for the issue, the `issue` of `read_comments`, or None where the answer had
        none. Each comment is as in `read_comments`. `about_comments` adds `records`.

        `taken_by` names everybody assigned but this account, as the tracker shows them: `[]` when there is
        nobody else, None when that is not known, which never fails the read. Who this account is costs one
        small read, made only for an issue that has an assignee and kept for the life of the process.
        """
        ...

    async def read_comments(self, issue: str) -> dict:
        """The whole comment thread of one issue, oldest first. Not a contract verb.

        Returns `{"issue", "comments", "comments_truncated"}`. `issue` is the tracker's own reference, the
        same for every way to name the issue. Each comment has `id` as `get_issue` gives it, `url`, `author`,
        `created`, `edited` and `body`; `edited` is None where the tracker does not say. A true
        `comments_truncated` means that a comment may be missing.
        """
        ...

    def as_read(self, body: str) -> str:
        """The text a later read is expected to give back for a comment posted as `body`. Not a contract verb.

        It calls no tracker, so it is not `async`.
        """
        ...

    async def is_public(self, issue: str) -> bool | None:
        """Whether the repository that `issue` itself is in is a public one. Not a contract verb.

        That repository need not be the configured one. None means not known, for any fault and for an answer
        this adapter does not recognise; it never raises. A tracker without public repositories answers False.
        """
        ...

    async def update_issue(self, issue: str, body: str | None = None, title: str | None = None) -> dict:
        """Replace `issue`'s whole Markdown body, its title or both; never appends. None leaves that one as stored."""
        ...

    async def add_line(self, issue: str, line: str) -> dict:
        """Append `line`, one line of Markdown, to `issue`'s body as its own paragraph, and verify by re-reading.

        Everything else in the body stays as the tracker stored it, also what Markdown cannot say. Returns
        `{"id", "url", "created"}`; `created: False` when a top-level paragraph already reads the same, and then
        nothing is written. An edit that lands between the read and the write is lost.
        """
        ...

    async def find_issues(
        self,
        *,
        status: str | None = None,
        issue_type: str | None = None,
        parent: str | None = None,
        text: str | None = None,
        limit: int = 50,
        page_token: str | None = None,
    ) -> dict:
        """One page of issues in the configured project by canonical status, type, parent and/or free text.

        `page_token` is the opaque cursor a previous page returned as `next_page_token`; `None` asks for
        the first page. A cursor is only ever meaningful to the adapter that minted it, so a caller
        passes one back untouched and interprets nothing. An adapter whose transport exposes no cursor
        accepts `page_token`, ignores it, and reports `next_page_token: None`.
        """
        ...

    async def set_status(self, issue: str, status: str) -> dict:
        """Move `issue` into the column this repo names for canonical `status`, and report the native name."""
        ...

    async def assign(self, issue: str, assignee: str = "@me", unless_taken: bool = False) -> dict:
        """Assign `issue` and report the resolved account. `@me` is the caller need both adapters serve.

        With `unless_taken`, an issue anybody else owns, even beside this account, is left alone: the result is
        `{"id", "taken_by"}`, naming the others.
        """
        ...

    async def link_parent(self, issue: str, parent: str) -> dict:
        """Re-parent the existing issue `issue` under `parent`."""
        ...

    async def add_dependency(self, issue: str, blocked_by: str) -> dict:
        """Record that `issue` is blocked by `blocked_by`, and verify the link arrived."""
        ...

    async def remove_dependency(self, issue: str, blocked_by: str) -> dict:
        """Remove the relation in which `blocked_by` blocks `issue`, and verify that it is gone.

        The reverse relation and every other kind stay. No such relation is a success that writes nothing, with
        `removed: False`; one that cannot be told from what was read is a `TrackerError`.
        """
        ...

    async def add_link(self, issue: str, target: str, kind: str) -> dict:
        """Record that `issue` `kind` `target`, one of `LINK_KINDS`, and verify it by re-reading.

        An existing identical link is a success that writes nothing. A kind the adapter does not support
        is a `TrackerError`, never a stand-in.
        """
        ...

    async def add_label(self, issue: str, label: str) -> dict:
        """Add `label` to `issue`, preserving the labels already on it, and return the resulting set."""
        ...

    body_limit: int
    """The largest body this tracker is believed to take, in characters of the Markdown body Shipyard
    sends. Best-effort, not a guarantee.

    Annotation only, with no value: a default here would put a non-method into `vars()`, which is where
    `sy_tools/tests/tracker/test_canonical.py` pins the method set.

    It guards issue descriptions as well as comments, which is why it is not `comment_body_limit`.
    No figure here is firm. Each adapter declares its own, and records that figure's provenance —
    what attests it and how far that attestation reaches — in its own `ADAPTER.md`, since provenance
    is inherently tracker-specific and this Protocol names no tracker.

    So a body under the limit is one this tracker has not been observed to refuse, not one it promises
    to accept. The point of the number is to turn the common overflow into a refusal a caller can act
    on before the write, not to certify the boundary.
    """

    async def post_comment(self, issue: str, body: str) -> dict:
        """Post `body` as a Markdown comment on `issue` and return the comment the write created."""
        ...

    async def attach_artifact(self, issue: str, path: Path) -> dict:
        """Upload an artifact the server has already checked to `issue`; returns its evidence.

        `id` in it is what `attachment_download` takes. A true `by_link` means that anybody with the artifact's link
        can open it.
        """
        ...

    async def type_convert(self, issue: str, issue_type: str) -> dict:
        """Change an existing `issue`'s type to canonical `issue_type`, verified by reading it back.

        Changing a type is a write a workflow may quietly refuse, so an adapter that cannot confirm
        the new type fails rather than reporting the conversion it asked for.
        """
        ...

    async def attachment_download(self, issue: str, filename_or_id: str, output_path: Path) -> dict:
        """Write the one attachment on `issue` matching `filename_or_id` to `output_path`.

        Exactly one attachment must match, by filename or by the adapter's own attachment id; none, or
        several sharing a filename, is a `TrackerError` naming the candidates rather than a guess at
        which upload the caller meant. Returns the byte count and the destination, so a caller can tell
        an empty artifact from one that never arrived.
        """
        ...

    async def attachment_update(self, issue: str, path: Path) -> dict:
        """Replace the attachment(s) on `issue` named `path.name` with `path`; zero existing is fine.

        Takes no id and resolves purely by filename — a corrective overwrite, since the caller
        regenerating an artifact knows the name it writes and not the id the tracker minted (see
        `../../skills/tracker/CONTRACT.md`, "Attachment lifecycle has no delete"). How many namesakes
        one call replaces is adapter-specific, documented in each `ADAPTER.md`; the returned evidence
        says how many were, so a caller can see whether it superseded anything.
        """
        ...

    async def preflight(self) -> dict:
        """Confirm credentials and account identifiers are usable, naming nothing secret."""
        ...


def column_names() -> dict[str, str]:
    """This repo's column name for each canonical status, from resolved config. Fails fast.

    An unset column is a configuration error, not a default to guess: guessing would move an issue to
    a column that happens to exist on someone else's board. Several statuses may name one column, since a
    board can have fewer columns than the lifecycle has statuses, but a column shared with `done` is refused.
    """
    resolved, missing = _configured_columns()
    if missing:
        raise TrackerError(
            "missing required column name(s): "
            + ", ".join(missing)
            + ". Set them in the repo's .shipyard/config.json; see docs/configuration.md."
        )
    collisions = _collision_messages(resolved)
    if collisions:
        raise TrackerError(collisions[0])
    return resolved


def column_collisions() -> list[str]:
    """The refusal for a column `done` shares with another status, reported not raised; empty when it has its own.

    An unset column is not an error here: `config.validate()` reports it. A `ConfigError` from `config.get`
    propagates, so a config no tracker verb can use cannot report `valid: true`.
    """
    return _collision_messages(_configured_columns()[0])


def shared_columns() -> dict[str, list[str]]:
    """Each column that serves several canonical statuses, with those statuses in lifecycle order.

    An unset optional status is listed with its stand-in only where that column serves another status too: on
    its own it is not a shared column. A `ConfigError` from `config.get` propagates, as in `column_collisions`.
    """
    resolved, _ = _configured_columns()
    shared = [statuses for statuses in _statuses_by_column(resolved).values() if len(statuses) > 1]
    for status, stand_in in OPTIONAL_STATUSES.items():
        if status not in resolved:
            for statuses in shared:
                if stand_in in statuses:
                    statuses.append(status)
    return {resolved[s[0]]: sorted(s, key=list(STATUS_CONFIG_KEYS).index) for s in shared}


def status_fields(native: str | None) -> dict[str, Any]:
    """An issue's `status`, plus `status_also` when its column serves further statuses.

    The board cannot tell those statuses apart, so a caller must not read `status` as the only one.
    """
    status = canonical_status(native)
    target = (native or "").strip().lower()
    also = [s for name, statuses in shared_columns().items() if name.lower() == target for s in statuses[1:]]
    return {"status": status, "status_also": also} if also else {"status": status}


def _configured_columns() -> tuple[dict[str, str], list[str]]:
    """Each canonical status's configured column name, plus the config keys left unset or blank."""
    resolved: dict[str, str] = {}
    missing: list[str] = []
    for canonical, key in STATUS_CONFIG_KEYS.items():
        value = str(config.get(key) or "").strip()
        if value:
            resolved[canonical] = value
        elif canonical not in OPTIONAL_STATUSES:
            missing.append(key)
    return resolved, missing


def _statuses_by_column(resolved: dict[str, str]) -> dict[str, list[str]]:
    """The canonical statuses each column serves, keyed by its lowercased name, in lifecycle order."""
    sharing: dict[str, list[str]] = {}
    for canonical, name in resolved.items():
        sharing.setdefault(name.lower(), []).append(canonical)
    return sharing


def _collision_messages(resolved: dict[str, str]) -> list[str]:
    """One message naming every config key that shares `done`'s column, or nothing."""
    if "done" not in resolved:
        return []
    sharing = _statuses_by_column(resolved)[resolved["done"].lower()]
    if len(sharing) == 1:
        return []
    keys = ", ".join(sorted(STATUS_CONFIG_KEYS[canonical] for canonical in sharing))
    return [
        f"{keys} all name the column {resolved['done']!r}, but `done` needs a column of its own: open work in it "
        "would read as finished. Names are compared ignoring case."
    ]


def canonical_status(native: str | None) -> str | None:
    """The canonical token for a column name, matched case-insensitively.

    A column this repo does not map passes through unchanged, so an issue parked in some extra column
    still reports where it actually is. A column serving several statuses gives the earliest of them;
    `status_fields` names the rest.
    """
    if not native:
        return native
    target = native.strip().lower()
    for canonical, name in column_names().items():
        if name.strip().lower() == target:
            return canonical
    return native


def canonical_type(native: str | None) -> str | None:
    """The canonical token for a native type name, matched case-insensitively; unmapped passes through."""
    if not native:
        return native
    target = native.strip().lower()
    for canonical, name in TYPE_NAMES.items():
        if name.strip().lower() == target:
            return canonical
    return native


def native_status(canonical: str) -> str:
    """The column name this repo uses for one canonical status. Rejects an unknown token.

    An optional status whose column is unset resolves to the column of the status that stands in for it.
    """
    names = column_names()
    if canonical in OPTIONAL_STATUSES and canonical not in names:
        canonical = OPTIONAL_STATUSES[canonical]
    if canonical not in names:
        raise TrackerError(f"unknown canonical status {canonical!r}; expected one of {sorted(STATUS_CONFIG_KEYS)}")
    return names[canonical]


def native_type(canonical: str) -> str:
    """The native type name for one canonical type. Rejects an unknown token."""
    if canonical not in TYPE_NAMES:
        raise TrackerError(f"unknown canonical type {canonical!r}; expected one of {sorted(TYPE_NAMES)}")
    return TYPE_NAMES[canonical]


def adapter() -> TrackerAdapter:
    """The adapter for the configured `tracker` key. The single selection point."""
    name = str(config.get("tracker"))
    if name == "jira":
        from .jira.adapter import JiraAdapter

        return JiraAdapter()
    if name == "github":
        from .github.adapter import GithubAdapter

        return GithubAdapter()
    raise TrackerError(f"no MCP adapter for tracker {name!r}; known adapters: github, jira")


__all__ = [
    "CODE_HOST",
    "OPTIONAL_STATUSES",
    "STATUS_CONFIG_KEYS",
    "TIMEOUT_SECONDS",
    "TYPE_NAMES",
    "TrackerAdapter",
    "TrackerError",
    "about_comments",
    "adapter",
    "canonical_status",
    "canonical_type",
    "column_collisions",
    "column_names",
    "native_status",
    "native_type",
    "shared_columns",
    "status_fields",
]
