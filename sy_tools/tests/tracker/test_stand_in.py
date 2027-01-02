"""A tracker kept in a local folder, for tests and practice runs with no real tracker, and the tests of how it reads.

The class is in a test module because only those may name a tracker here. Another test imports what it needs by name;
`test_stand_in_faults.py` holds the tests of the faults, of the real adapters' answers and of the served tools.

`stand_in(folder, "rich")` answers as the Jira adapter does and `stand_in(folder, "markdown")` as the GitHub
adapter does: both use that adapter's own conversion, limits and readers. The status names come from the
resolved config, as they do for a real adapter; `write_config` writes one that works.

Several processes can use one folder at once: every call holds a lock while it reads and writes the state.

Faults are switched on with `lose_reply`, `fail_post`, `delay_comment`, `before_post`, `cut_comment`, `refuse_over`,
`fail_reads` and `fail_account`. Each one acts on the next call it matches, or on every one with `always=True` until
`clear_faults`. `issue` limits it to one issue. A fault belongs to the object it was set on, so the second writer
that `as_user` returns is not touched by it. `set_public` is no fault: it changes the tracker in the folder, for
everybody.

To give a real session these tools, start the `sy` server on a folder, with this checkout on `PYTHONPATH`:

    python -m sy_tools.tests.tracker.test_stand_in serve --state <dir> --flavour <rich|markdown> --user <name>
"""

from __future__ import annotations

from abc import ABC, abstractmethod
import argparse
from collections.abc import Callable, Generator
import contextlib
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import inspect
import json
import os
from pathlib import Path
import re
import runpy
import secrets
import subprocess
import tempfile
from typing import Any

from mcp.types import CallToolResult, TextContent
import pytest

from sy_tools import config, tracker
from sy_tools.atomic import atomic_write
from sy_tools.state_lock import locked
from sy_tools.tracker import LINK_KINDS, TIMEOUT_SECONDS, TrackerError, about_comments, native_status, native_type
from sy_tools.tracker.github import adapter as github
from sy_tools.tracker.jira import adapter as jira
from sy_tools.tracker.jira import adf

DEFAULT_USER = "tester"
SITE = "https://example.atlassian.net"
EDITED_AT = "2099-01-01T00:00:00.000+0000"
PROJECT = "PROJ"
REPO = "https://github.com/octocat/repo"

COLUMNS = {
    "backlog": "Created",
    "ready_to_spec": "Ready to Spec",
    "ready": "Ready for Build",
    "in_progress": "In Progress",
    "in_review": "In Review",
    "done": "Closed",
}
"""Column names that differ from the canonical statuses, so a test cannot pass by echoing the status."""

TRACKER_CONFIG = {
    "rich": {"site": SITE.removeprefix("https://"), "email": "tester@example.com", "project": PROJECT},
    "markdown": {"project": "@me/3", "repo": REPO.removeprefix("https://github.com/")},
}


@dataclass(frozen=True)
class _Fault:
    kind: str
    issue: str | None
    always: bool
    value: Any = None


class StandIn(ABC):
    """What both flavours share: the state in the folder, the faults, and every verb the two answer alike."""

    flavour: str
    name: str
    body_limit: int

    def __init__(self, folder: Path, user: str = DEFAULT_USER, clock: Callable[[], datetime] | None = None) -> None:
        self.folder = folder
        self.user = user
        self._clock = clock
        self._faults: list[_Fault] = []
        (folder / "attachments").mkdir(parents=True, exist_ok=True)
        with self._state() as state:
            if state["flavour"] != self.flavour:
                raise ValueError(f"{folder} holds a {state['flavour']} tracker, not a {self.flavour} one")

    def as_user(self, name: str) -> StandIn:
        """The same tracker with `name` as the acting user, and no faults of its own yet."""
        return type(self)(self.folder, name, self._clock)

    # Faults

    def lose_reply(self, *, issue: str | None = None, always: bool = False) -> None:
        """Save a posted comment, then raise what the real adapter raises on a timeout."""
        self._faults.append(_Fault("lose_reply", issue, always))

    def fail_post(self, *, issue: str | None = None, always: bool = False) -> None:
        """Raise the same error as `lose_reply`, with nothing saved: a caller cannot tell the two apart."""
        self._faults.append(_Fault("fail_post", issue, always))

    def delay_comment(self, reads: int, *, issue: str | None = None, always: bool = False) -> None:
        """Leave a posted comment out of the next `reads` reads of its thread, whoever makes them."""
        self._faults.append(_Fault("delay", issue, always, reads))

    def before_post(self, run: Callable[[], object], *, issue: str | None = None, always: bool = False) -> None:
        """Call `run` just before a comment is stored, and await what it returns if that can be awaited."""
        self._faults.append(_Fault("before_post", issue, always, run))

    def cut_comment(self, length: int, *, issue: str | None = None, always: bool = False) -> None:
        """Make a posted comment read back as its first `length` characters only."""
        self._faults.append(_Fault("cut", issue, always, length))

    def refuse_over(self, limit: int, *, issue: str | None = None, always: bool = False) -> None:
        """Refuse a body of more than `limit` characters, where that is less than the usual `body_limit`."""
        self._faults.append(_Fault("limit", issue, always, limit))

    def fail_reads(self, *, issue: str | None = None, always: bool = False) -> None:
        """Raise what the real adapter raises on a timeout from a read of an issue, a thread, a search or a file."""
        self._faults.append(_Fault("fail_read", issue, always))

    def fail_account(self, *, issue: str | None = None, always: bool = False) -> None:
        """Fail the question who the acting user is, which `get_issue` asks only when somebody is assigned."""
        self._faults.append(_Fault("fail_account", issue, always))

    def clear_faults(self) -> None:
        """Switch off every fault that is still on. A comment that is delayed or cut stays so."""
        self._faults.clear()

    def set_public(self, public: bool | None = True) -> None:
        """Make the repository of every issue public or not, or with None let nobody find out which."""
        if self.flavour == "rich":
            raise ValueError("a rich tracker has no repositories, so none can be public")
        with self._state() as state:
            state["public"] = public

    def edit_comment(self, issue: str, comment_id: str, body: str) -> None:
        """Replace a comment's body as a person would on the tracker's own page. Takes a post's id or a read's."""
        with self._state() as state:
            number, record = self._find(state, issue)
            for comment in record["comments"]:
                if comment_id in (self._read_id(comment), self._posted(number, comment)["comment_id"]):
                    comment.update(body=self._stored(body), edited=True, cut=None)
                    return
        raise LookupError(f"no comment {comment_id} on {issue}")

    # The canonical verbs

    async def create_issue(self, issue_type: str, title: str, body: str = "", parent: str | None = None) -> dict:
        """Create an issue in the first column a real one lands in."""
        native, stored = native_type(issue_type), self._stored(body)
        self._check_size(None, body)
        with self._state() as state:
            number = str(len(state["issues"]) + 1)
            state["issues"][number] = {
                "title": title,
                "body": stored,
                "type": native,
                "status": self._first_status(),
                "parent": self._find(state, parent)[0] if parent else None,
                "labels": [],
                "assignees": [],
                "comments": [],
                "attachments": [],
            }
        ref = self._ref(number)
        return {"id": ref, "url": self._url(number), "type": issue_type, "title": title, "parent": parent}

    async def get_issue(self, issue: str, latest_comment_heading: str | None = None, with_newer: bool = False) -> dict:
        """Read one issue and its comments, in the order and to the length the real adapter gives."""
        self._check_read(issue)
        with self._state() as state:
            number, record = self._find(state, issue)
            read = self._issue(state, issue, number, self._visible(record))
            assigned = record["assignees"]
        known = not (assigned and self._take("fail_account", issue))
        read["taken_by"] = [name for name in assigned if name != self.user] if known else None
        newest_first = read["comments"] if self.flavour == "rich" else read["comments"][::-1]
        cut = bool(read.get("comments_truncated"))
        return {**read, **about_comments(newest_first, read["ref"], latest_comment_heading, with_newer, cut=cut)}

    async def read_comments(self, issue: str) -> dict:
        """The whole thread, oldest first, each comment with its url and whether it was edited.

        `issue` in the answer is the ticket's own reference, equal to the `ref` of `get_issue`.
        """
        self._check_read(issue)
        with self._state() as state:
            number, record = self._find(state, issue)
            comments = [
                {
                    "id": self._read_id(comment),
                    "url": self._posted(number, comment)["url"],
                    "author": comment["author"],
                    "created": comment["created"],
                    "edited": comment["edited"],
                    "body": self._text(comment),
                }
                for comment in self._visible(record)
            ]
            ref = self._issue(state, issue, number, [])["ref"]
        return {"issue": ref, "comments": comments, "comments_truncated": False}

    def as_read(self, body: str) -> str:
        """The text that a later read gives back for `body`."""
        return self._markdown(self._stored(body))

    @abstractmethod
    async def is_public(self, issue: str) -> bool | None:
        """Whether the issue's repository is public. Never raises."""

    async def update_issue(self, issue: str, body: str | None = None, title: str | None = None) -> dict:
        """Replace the issue's body, its title or both."""
        given = {} if title is None else {"title": title}
        if body is not None:
            given["body"] = self._stored(body)
            self._check_size(issue, body)
        with self._state() as state:
            number, record = self._find(state, issue)
            record.update(given)
        return {"id": self._echo(issue, number), "updated": True, "url": self._url(number)}

    async def add_line(self, issue: str, line: str) -> dict:
        """Append one paragraph to the issue's stored body, or write nothing when it is there."""
        with self._state() as state:
            number, record = self._find(state, issue)
            after = self._with_line(record["body"], line)
            if after is not None:
                record["body"] = after
        return {"id": self._echo(issue, number), "url": self._url(number), "created": after is not None}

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
        """One page of issues, newest first; `text` is looked for in the title and the body."""
        if limit <= 0:
            raise TrackerError(f"limit must be a positive number of issues, got {limit}")
        column = native_status(status) if status is not None else None
        kind = native_type(issue_type) if issue_type is not None else None
        above = self._number(parent) if parent is not None else None
        self._check_read(None)
        with self._state() as state:
            found = [
                number
                for number, record in reversed(state["issues"].items())
                if column in (None, record["status"])
                and kind in (None, record["type"])
                and above in (None, record["parent"])
                and (text or "").strip().lower() in f"{record['title']}\n{self._markdown(record['body'])}".lower()
            ]
            return self._page(state, found, limit, page_token)

    async def set_status(self, issue: str, status: str) -> dict:
        """Move the issue to the column the config names for `status`."""
        native = native_status(status)
        with self._state() as state:
            number, record = self._find(state, issue)
            record["status"] = native
        return {"id": self._echo(issue, number), "status": status, "native": native}

    async def assign(self, issue: str, assignee: str = "@me", unless_taken: bool = False) -> dict:
        """Assign the issue to the acting user."""
        if assignee != "@me":
            raise TrackerError(f"only self-assignment is supported by this adapter; got {assignee!r}, expected '@me'")
        with self._state() as state:
            number, record = self._find(state, issue)
            others = [name for name in record["assignees"] if name != self.user]
            if unless_taken and others:
                return {"id": self._echo(issue, number), "taken_by": others}
            # One tracker has a single assignee and the other a list.
            record["assignees"] = [self.user] if self.flavour == "rich" else [*others, self.user]
        return {"id": self._echo(issue, number), "assignee": self._account()}

    async def link_parent(self, issue: str, parent: str) -> dict:
        """Put the issue under `parent`."""
        with self._state() as state:
            number, record = self._find(state, issue)
            record["parent"] = self._find(state, parent)[0]
        return {"id": self._echo(issue, number), "parent": parent}

    async def add_dependency(self, issue: str, blocked_by: str) -> dict:
        """Record that `blocked_by` blocks the issue."""
        with self._state() as state:
            number, _ = self._find(state, issue)
            self._add_relation(state, jira.BLOCKS, self._find(state, blocked_by)[0], number)
        return {"id": self._echo(issue, number), "blocked_by": blocked_by, "verified": True}

    async def remove_dependency(self, issue: str, blocked_by: str) -> dict:
        """Drop the relation in which `blocked_by` blocks the issue, or write nothing when there is none."""
        with self._state() as state:
            number, _ = self._find(state, issue)
            relation = [jira.BLOCKS, self._find(state, blocked_by)[0], number]
            if removed := relation in state["relations"]:
                state["relations"].remove(relation)
        return {"id": self._echo(issue, number), "blocked_by": blocked_by, "verified": True, "removed": removed}

    @abstractmethod
    async def add_link(self, issue: str, target: str, kind: str) -> dict:
        """Record a relation that does not block, or refuse it where the real adapter does."""

    async def add_label(self, issue: str, label: str) -> dict:
        """Add one label and return them all."""
        with self._state() as state:
            number, record = self._find(state, issue)
            if label not in record["labels"]:
                record["labels"].append(label)
            return {"id": self._echo(issue, number), "labels": record["labels"]}

    async def post_comment(self, issue: str, body: str) -> dict:
        """Add a comment by the acting user. The faults that concern a post act here."""
        stored = self._stored(body)
        self._check_size(issue, body)
        if self._take("fail_post", issue):
            raise self._timeout("POST", issue)
        # Outside the lock, so that the second writer can post.
        if hook := self._take("before_post", issue):
            result = hook.value()
            if inspect.isawaitable(result):
                await result
        delay, cut = self._take("delay", issue), self._take("cut", issue)
        with self._state() as state:
            number, record = self._find(state, issue)
            comment = self._add_comment(state, record, stored)
            comment["hidden_reads"] = delay.value if delay else 0
            comment["cut"] = cut.value if cut else None
        if self._take("lose_reply", issue):
            raise self._timeout("POST", issue)
        return {"id": self._echo(issue, number), **self._posted(number, comment)}

    @abstractmethod
    async def attach_artifact(self, issue: str, path: Path) -> dict:
        """Store `path` as a file of the issue."""

    async def type_convert(self, issue: str, issue_type: str) -> dict:
        """Change the issue's type."""
        native = native_type(issue_type)
        with self._state() as state:
            number, record = self._find(state, issue)
            record["type"] = native
        return {"id": self._echo(issue, number), "type": issue_type, "native": native}

    async def attachment_download(self, issue: str, filename_or_id: str, output_path: Path) -> dict:
        """Write the one file that matches to `output_path`."""
        self._check_read(issue)
        with self._state() as state:
            found = self._attachment(issue, self._find(state, issue)[1]["attachments"], filename_or_id)
            data = self._content(found)
        output_path.write_bytes(data)
        return {
            "issue": issue,
            "filename": found["filename"],
            "id": found["id"],
            "bytes": len(data),
            "path": str(output_path),
        }

    @abstractmethod
    async def attachment_update(self, issue: str, path: Path) -> dict:
        """Replace the issue's file of the same name."""

    @abstractmethod
    async def preflight(self) -> dict:
        """Report the made-up account, in the real adapter's shape."""

    # What differs between the flavours

    @abstractmethod
    def _stored(self, body: str) -> Any:
        """What the tracker keeps of a Markdown body."""

    @abstractmethod
    def _with_line(self, stored: Any, line: str) -> Any:
        """The kept body with the line added, or None when it is there already."""

    @abstractmethod
    def _markdown(self, stored: Any) -> str:
        """What a read makes of a kept body."""

    @abstractmethod
    def _first_status(self) -> str | None: ...

    @abstractmethod
    def _ref(self, number: str) -> str: ...

    @abstractmethod
    def _number(self, ref: str) -> str: ...

    @abstractmethod
    def _echo(self, issue: str, number: str) -> str:
        """The `id` a write reports: one adapter repeats what it was given, the other reads the url."""

    @abstractmethod
    def _url(self, number: str) -> str: ...

    @abstractmethod
    def _account(self) -> str: ...

    @abstractmethod
    def _time(self, moment: datetime) -> str: ...

    @abstractmethod
    def _read_id(self, comment: dict) -> str: ...

    @abstractmethod
    def _posted(self, number: str, comment: dict) -> dict:
        """The `comment_id` and `url` a post reports."""

    @abstractmethod
    def _issue(self, state: dict, issue: str, number: str, thread: list[dict]) -> dict: ...

    @abstractmethod
    def _page(self, state: dict, found: list[str], limit: int, page_token: str | None) -> dict: ...

    @abstractmethod
    def _attachment(self, issue: str, attachments: list[dict], filename_or_id: str) -> dict: ...

    @abstractmethod
    def _content(self, attachment: dict) -> bytes: ...

    @abstractmethod
    def _missing(self, issue: str) -> TrackerError: ...

    @abstractmethod
    def _too_long(self, limit: int) -> TrackerError: ...

    @abstractmethod
    def _timeout(self, method: str, issue: str | None) -> TrackerError: ...

    # Shared parts

    @contextlib.contextmanager
    def _state(self) -> Generator[dict[str, Any]]:
        """The state under the lock; what the block changed is saved unless it raised."""
        path = self.folder / "state.json"
        with locked(path):
            before = path.read_text(encoding="utf-8") if path.exists() else ""
            new = {"flavour": self.flavour, "last_time": None, "last_id": 10_000, "issues": {}, "relations": []}
            state = json.loads(before) if before else new
            yield state
            after = json.dumps(state, indent=1)
            if after != before:
                atomic_write(path, after)

    def _find(self, state: dict, issue: str) -> tuple[str, dict]:
        number = self._number(issue)
        if number not in state["issues"]:
            raise self._missing(issue)
        return number, state["issues"][number]

    def _take(self, kind: str, issue: str | None) -> _Fault | None:
        """The first fault of `kind` that matches, which is then used up unless it is always on."""
        for fault in self._faults:
            matches = fault.issue is None or (issue is not None and self._number(fault.issue) == self._number(issue))
            if fault.kind == kind and matches:
                if not fault.always:
                    self._faults.remove(fault)
                return fault
        return None

    def _check_read(self, issue: str | None) -> None:
        if self._take("fail_read", issue):
            raise self._timeout("GET", issue)

    def _check_size(self, issue: str | None, body: str) -> None:
        fault = self._take("limit", issue)
        limit = min(fault.value, self.body_limit) if fault else self.body_limit
        if len(body) > limit:
            raise self._too_long(limit)

    def _next_id(self, state: dict) -> int:
        state["last_id"] += 1
        return state["last_id"]

    def _stamp(self, state: dict) -> str:
        """The time of a write. Without a given clock it is always later than the last one in this folder."""
        if self._clock:
            now = self._clock().astimezone(UTC)
        else:
            now = datetime.now(UTC).replace(microsecond=0)
            if state["last_time"]:
                now = max(now, datetime.fromisoformat(state["last_time"]) + timedelta(seconds=1))
        state["last_time"] = now.isoformat()
        return self._time(now)

    def _add_comment(self, state: dict, record: dict, stored: Any) -> dict:
        comment = {
            "id": self._next_id(state),
            "author": self.user,
            "created": self._stamp(state),
            "edited": False,
            "body": stored,
            "hidden_reads": 0,
            "cut": None,
        }
        record["comments"].append(comment)
        return comment

    def _visible(self, record: dict) -> list[dict]:
        """The comments this read shows, oldest first. Each hidden one is a read closer to being shown."""
        shown = [comment for comment in record["comments"] if not comment["hidden_reads"]]
        for comment in record["comments"]:
            comment["hidden_reads"] = max(0, comment["hidden_reads"] - 1)
        return shown

    def _text(self, comment: dict) -> str:
        return self._markdown(comment["body"])[: comment["cut"]]

    def _add_relation(self, state: dict, name: str, subject: str, target: str) -> bool:
        """Record one relation, unless it is there already; says which."""
        relation = [name, subject, target]
        if relation in state["relations"]:
            return False
        state["relations"].append(relation)
        return True

    def _children(self, state: dict, number: str) -> list[str]:
        return [child for child, record in state["issues"].items() if record["parent"] == number]

    def _file(self, attachment_id: str) -> Path:
        return self.folder / "attachments" / attachment_id

    def _add_file(self, state: dict, record: dict, attachment_id: str, path: Path) -> dict:
        data = path.read_bytes()
        self._file(attachment_id).write_bytes(data)
        attachment = {
            "id": attachment_id,
            "filename": path.name,
            "size": len(data),
            "created": self._stamp(state),
            "author": self.user,
        }
        record["attachments"].append(attachment)
        return attachment


class RichStandIn(StandIn):
    """Answers as the Jira adapter does: bodies are kept as rich text, and a read gives the newest page."""

    flavour = "rich"
    name = jira.JiraAdapter.name
    body_limit = jira.JiraAdapter.body_limit

    async def is_public(self, issue: str) -> bool | None:
        """False without a look at the issue, in the real adapter's own words."""
        return await jira.JiraAdapter().is_public(issue)

    async def add_link(self, issue: str, target: str, kind: str) -> dict:
        """Record the relation under the link type the config names for `kind`."""
        if kind not in LINK_KINDS:
            raise TrackerError(f"unknown link kind {kind!r}; expected one of {', '.join(LINK_KINDS)}")
        name = jira._link_types()[kind]
        with self._state() as state:
            created = self._add_relation(state, name, self._find(state, issue)[0], self._find(state, target)[0])
        return {"id": issue, "target": target, "kind": kind, "verified": True, "created": created}

    async def attach_artifact(self, issue: str, path: Path) -> dict:
        """Store `path` beside any file of the same name."""
        jira._checked_source(path)
        with self._state() as state:
            record = self._find(state, issue)[1]
            return self._uploaded(issue, self._add_file(state, record, str(self._next_id(state)), path))

    async def attachment_update(self, issue: str, path: Path) -> dict:
        """Store `path` and drop every older file of the same name."""
        jira._checked_source(path)
        with self._state() as state:
            record = self._find(state, issue)[1]
            old = [found for found in record["attachments"] if found["filename"] == path.name]
            uploaded = self._uploaded(issue, self._add_file(state, record, str(self._next_id(state)), path))
            for found in old:
                record["attachments"].remove(found)
                self._file(found["id"]).unlink()
        return {**uploaded, "replaced": len(old)}

    async def preflight(self) -> dict:
        """The made-up site, account and project."""
        return {"ok": True, "site": SITE, "account_id": self._account(), "project": PROJECT}

    def _uploaded(self, issue: str, found: dict) -> dict:
        return {"issue": issue, **{key: found[key] for key in ("filename", "id", "size", "created")}}

    def _stored(self, body: str) -> Any:
        return adf.markdown_to_adf(body)

    def _with_line(self, stored: Any, line: str) -> Any:
        return jira._with_line(stored, line)

    def _markdown(self, stored: Any) -> str:
        return adf.adf_to_markdown(stored)

    def _first_status(self) -> str | None:
        return native_status("backlog")

    def _ref(self, number: str) -> str:
        return f"{PROJECT}-{number}"

    def _number(self, ref: str) -> str:
        match = re.fullmatch(rf"{PROJECT}-(\d+)", ref, re.IGNORECASE)
        if match is None:
            raise self._missing(ref)
        return match.group(1)

    def _echo(self, issue: str, number: str) -> str:
        return issue

    def _url(self, number: str) -> str:
        return jira._browse(SITE, self._ref(number))

    def _account(self) -> str:
        return f"account-{self.user}"

    def _time(self, moment: datetime) -> str:
        return moment.isoformat(timespec="milliseconds").replace("+00:00", "+0000")

    def _read_id(self, comment: dict) -> str:
        return str(comment["id"])

    def _posted(self, number: str, comment: dict) -> dict:
        comment_id = str(comment["id"])
        return {"comment_id": comment_id, "url": f"{self._url(number)}?focusedCommentId={comment_id}"}

    def _fields(self, state: dict, number: str) -> dict:
        """The issue as the tracker's own API returns it, so that the real readers can read it."""
        record = state["issues"][number]
        links = []
        for name, subject, target in state["relations"]:
            if number == target:
                links.append({"type": {"name": name}, jira.BLOCKER_SIDE: {"key": self._ref(subject)}})
            if number == subject:
                links.append({"type": {"name": name}, jira.BLOCKED_SIDE: {"key": self._ref(target)}})
        return {
            "summary": record["title"],
            "status": {"name": record["status"]},
            "issuetype": {"name": record["type"]},
            "parent": {"key": self._ref(record["parent"])} if record["parent"] else None,
            "labels": record["labels"],
            "issuelinks": links,
        }

    def _issue(self, state: dict, issue: str, number: str, thread: list[dict]) -> dict:
        fields = self._fields(state, number)
        page = [
            {
                "id": comment["id"],
                "author": {"displayName": comment["author"]},
                "created": comment["created"],
                "updated": EDITED_AT if comment["edited"] else comment["created"],
                "body": self._text(comment),
            }
            for comment in thread[::-1][: jira.COMMENT_PAGE]
        ]
        comments, truncated = jira._comments(issue, {"comments": page, "total": len(thread), "startAt": 0})
        children = self._children(state, number)
        return {
            **jira._summary(SITE, issue, fields),
            "ref": self._ref(number),
            "body": self._markdown(state["issues"][number]["body"]),
            "children": [self._ref(child) for child in children[: jira.RESULT_CEILING]],
            "children_truncated": len(children) > jira.RESULT_CEILING,
            "dependencies": jira._linked(fields["issuelinks"], jira.BLOCKER_SIDE, "issuelinks"),
            "links": jira._links(fields["issuelinks"], "issuelinks"),
            "comments": jira._with_urls(SITE, self._ref(number), comments),
            "comments_truncated": truncated,
        }

    def _page(self, state: dict, found: list[str], limit: int, page_token: str | None) -> dict:
        start = int(page_token or 0)
        end = start + min(limit, jira.RESULT_CEILING)
        issues = [jira._summary(SITE, self._ref(number), self._fields(state, number)) for number in found[start:end]]
        token = str(end) if end < len(found) else None
        return {"issues": issues, "count": len(issues), "is_last": token is None, "next_page_token": token}

    def _attachment(self, issue: str, attachments: list[dict], filename_or_id: str) -> dict:
        return jira._resolve_attachment(attachments, filename_or_id, issue)

    def _content(self, attachment: dict) -> bytes:
        return self._file(attachment["id"]).read_bytes()

    def _missing(self, issue: str) -> TrackerError:
        detail = '{"errorMessages":["Issue does not exist or you do not have permission to see it."]}'
        return jira.JiraStatusError(f"HTTP 404 from GET {SITE}{jira.API}/issue/{issue}: {detail}", jira.NOT_FOUND)

    def _too_long(self, limit: int) -> TrackerError:
        detail = f"The entered text is too long. It exceeds the allowed limit of {limit:,} characters."
        return jira.JiraStatusError(f"HTTP 400 from {SITE}{jira.API}/issue: {detail}", 400)

    def _timeout(self, method: str, issue: str | None) -> TrackerError:
        return TrackerError(f"{method} {SITE}{jira.API}/issue/{issue or ''} timed out after {TIMEOUT_SECONDS}s")


class MarkdownStandIn(StandIn):
    """Answers as the GitHub adapter does: bodies are kept as they are, and a read gives the whole thread."""

    flavour = "markdown"
    name = github.GithubAdapter.name
    body_limit = github.GithubAdapter.body_limit

    async def is_public(self, issue: str) -> bool | None:
        """What `set_public` last said, private at first; None for an unknown issue or a failed read."""
        try:
            self._check_read(issue)
            with self._state() as state:
                self._find(state, issue)
                return state.get("public", False)
        except TrackerError:
            return None

    async def add_link(self, issue: str, target: str, kind: str) -> dict:
        """Refuse every kind, in the real adapter's own words: it does so before it calls anything."""
        return await github.GithubAdapter().add_link(issue, target, kind)

    async def attach_artifact(self, issue: str, path: Path) -> dict:
        """Store `path`, and link it from a comment."""
        github._checked_artifact(path)
        with self._state() as state:
            number, record = self._find(state, issue)
            return self._linked_file(state, number, record, path)

    async def attachment_update(self, issue: str, path: Path) -> dict:
        """Overwrite the file of the same name in place, or attach a first one."""
        text = github._checked_artifact(path)
        with self._state() as state:
            number, record = self._find(state, issue)
            answer = {"issue": issue, "filename": path.name}
            if all(found["filename"] != path.name for found in record["attachments"]):
                fresh = self._linked_file(state, number, record, path)
                url = fresh["gist_url"]
                return {
                    **answer,
                    "id": github._gist_id(url),
                    "gist_url": url,
                    "replaced": 0,
                    "comment_url": fresh["comment_url"],
                }
            found = self._attachment(issue, record["attachments"], path.name)
            atomic_write(self._file(found["id"]), text)
        return {**answer, "id": found["id"], "gist_url": self._gist_url(found), "replaced": 1}

    async def preflight(self) -> dict:
        """The made-up account, with the scopes a board needs."""
        return {
            "tool": "gh",
            "version": "gh version 0.0.0 (stand-in)",
            "authenticated": True,
            "account": self.user,
            "scopes": ["project", "repo"],
        }

    def _linked_file(self, state: dict, number: str, record: dict, path: Path) -> dict:
        found = self._add_file(state, record, f"{self._next_id(state):020x}", path)
        url = self._gist_url(found)
        comment = self._add_comment(state, record, github.ARTIFACT_COMMENT.format(filename=path.name, url=url))
        return {
            "artifact": path.name,
            "id": found["id"],
            "by_link": True,
            "gist_url": url,
            "gist_public": False,
            "comment_url": self._posted(number, comment)["url"],
        }

    def _gist_url(self, found: dict) -> str:
        return f"https://gist.github.com/{found['author']}/{found['id']}"

    def _stored(self, body: str) -> Any:
        return body

    def _with_line(self, stored: Any, line: str) -> Any:
        return github._with_line(stored, line, self.body_limit)

    def _markdown(self, stored: Any) -> str:
        return stored

    def _first_status(self) -> str | None:
        return None  # the real adapter sets a new card's type and leaves its status unset

    def _ref(self, number: str) -> str:
        return self._url(number)

    def _number(self, ref: str) -> str:
        return github._checked_ref(ref).rstrip("/").removeprefix(f"{REPO}/issues/").lstrip("#")

    def _echo(self, issue: str, number: str) -> str:
        return self._url(number)

    def _url(self, number: str) -> str:
        return f"{REPO}/issues/{number}"

    def _account(self) -> str:
        return self.user

    def _time(self, moment: datetime) -> str:
        return moment.strftime("%Y-%m-%dT%H:%M:%SZ")

    def _read_id(self, comment: dict) -> str:
        return f"IC_{comment['id']:x}"

    def _posted(self, number: str, comment: dict) -> dict:
        return {"comment_id": str(comment["id"]), "url": f"{self._url(number)}#issuecomment-{comment['id']}"}

    def _summary(self, state: dict, number: str) -> dict:
        """The issue and its card as the command line returns them, read by the real readers."""
        record = state["issues"][number]
        data = {
            "url": self._url(number),
            "title": record["title"],
            "labels": [{"name": label} for label in record["labels"]],
            "parent": self._node(record["parent"]) if record["parent"] else None,
        }
        card = {"content": {"url": data["url"], "type": "Issue"}, "type": record["type"], "status": record["status"]}
        return github._summary(data, github._normalize_item(card))

    def _node(self, number: str) -> dict:
        return {"number": int(number), "url": self._url(number)}

    def _relation(self, numbers: list[str]) -> tuple[list[str], bool]:
        return github._relation({"nodes": [self._node(n) for n in numbers], "totalCount": len(numbers)})

    def _issue(self, state: dict, issue: str, number: str, thread: list[dict]) -> dict:
        blockers = [subject for _, subject, target in state["relations"] if target == number]
        children, children_truncated = self._relation(self._children(state, number))
        dependencies, dependencies_truncated = self._relation(blockers)
        comments = [
            {
                "id": self._read_id(comment),
                "url": self._posted(number, comment)["url"],
                "author": {"login": comment["author"]},
                "createdAt": comment["created"],
                "includesCreatedEdit": comment["edited"],
                "body": self._text(comment),
            }
            for comment in thread
        ]
        return {
            **self._summary(state, number),
            "ref": self._url(number),
            "body": state["issues"][number]["body"],
            "children": children,
            "children_truncated": children_truncated,
            "dependencies": dependencies,
            "dependencies_truncated": dependencies_truncated,
            "links": {},
            "comments": github._comments({"comments": comments}),
        }

    def _page(self, state: dict, found: list[str], limit: int, page_token: str | None) -> dict:
        issues = [self._summary(state, number) for number in found[:limit]]
        # The real adapter has no cursor, so it reports none and ignores one it is given.
        return {"issues": issues, "count": len(issues), "is_last": len(found) <= limit, "next_page_token": None}

    def _attachment(self, issue: str, attachments: list[dict], filename_or_id: str) -> dict:
        links = [(found["filename"], found["id"], self._gist_url(found)) for found in attachments]
        matches = [link for link in links if link[1] == filename_or_id]
        matches = matches or [link for link in links if link[0] == filename_or_id]
        if len(matches) != 1:
            raise github._not_one_artifact(issue, filename_or_id, matches, links)
        return next(found for found in attachments if found["id"] == matches[0][1])

    def _content(self, attachment: dict) -> bytes:
        # Stripped, because the real adapter trims all that the command line prints.
        data = self._file(attachment["id"]).read_text(encoding="utf-8").strip().encode()
        if not data:
            raise TrackerError(f"gist {attachment['id']} read back empty; treat the download as failed.")
        return data

    def _missing(self, issue: str) -> TrackerError:
        detail = f"GraphQL: Could not resolve to an issue or pull request with the number of {self._number(issue)}."
        failure = github._GhFailure(f"gh issue view {issue} failed: {detail}")
        failure.refused = True
        return failure

    def _too_long(self, limit: int) -> TrackerError:
        failure = github._GhFailure(f"gh issue failed: GraphQL: Body is too long (maximum is {limit} characters)")
        failure.refused = True
        return failure

    def _timeout(self, method: str, issue: str | None) -> TrackerError:
        verb = "comment" if method == "POST" else "view" if issue else "list"
        return TrackerError(f"gh issue {verb} {issue or ''} did not finish within {TIMEOUT_SECONDS}s and was killed")


FLAVOURS: dict[str, type[StandIn]] = {"rich": RichStandIn, "markdown": MarkdownStandIn}


def stand_in(
    folder: Path, flavour: str, user: str = DEFAULT_USER, clock: Callable[[], datetime] | None = None
) -> StandIn:
    """The tracker kept in `folder`, made on first use. `flavour` is `rich` or `markdown`, and stays what it was."""
    return FLAVOURS[flavour](folder, user, clock)


def write_config(repo: Path, flavour: str) -> Path:
    """Make `repo` a git checkout whose Shipyard config fits this flavour, and return it."""
    settings = {"tracker": FLAVOURS[flavour].name, "columns": COLUMNS, "tracker_config": TRACKER_CONFIG[flavour]}
    (repo / ".shipyard").mkdir(parents=True)
    (repo / ".shipyard" / "config.json").write_text(json.dumps(settings), encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(repo)], check=True, stdin=subprocess.DEVNULL, capture_output=True)
    return repo


def serve(folder: Path, flavour: str, user: str) -> None:
    """Run the real `sy` server over stdio on the tracker in `folder`, until the client closes it.

    `HOME` and the repository are a temporary directory for this process, so no config of the user's is read. What
    a tool writes there, such as the file `plan_file` names, is gone when the server ends.
    """
    held = stand_in(folder.resolve(), flavour, user)
    with tempfile.TemporaryDirectory(prefix="shipyard-stand-in-") as home:
        repo = str(write_config(Path(home) / "repo", flavour))
        os.environ.update(HOME=home, SHIPYARD_CONFIG_ROOT=repo, CLAUDE_PROJECT_DIR=repo)
        # Only its presence is checked. Random, because the server redacts the value from every text it posts.
        os.environ[jira.TOKEN_ENV] = secrets.token_hex(16)
        # This checkout's own defaults, not those of an installed plugin the caller may point at.
        os.environ.pop("CLAUDE_PLUGIN_ROOT", None)
        vars(tracker)["adapter"] = lambda: held
        runpy.run_module("sy_tools.server", run_name="__main__", alter_sys=True)


def main() -> None:
    """The command line: `serve` is its one command."""
    parser = argparse.ArgumentParser(description="A tracker kept in a local folder, for tests.")
    command = parser.add_subparsers(required=True).add_parser("serve", help=serve.__doc__)
    command.add_argument("--state", type=Path, required=True)
    command.add_argument("--flavour", choices=sorted(FLAVOURS), required=True)
    command.add_argument("--user", default=DEFAULT_USER)
    args = parser.parse_args()
    serve(args.state, args.flavour, args.user)


def use_config(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, flavour: str) -> None:
    """Make this process resolve a config that fits `flavour`, and none of the developer's own."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(write_config(tmp_path / "repo", flavour)))
    monkeypatch.setenv(jira.TOKEN_ENV, "stand-in-token")
    monkeypatch.setattr(config, "_STATE", None)
    monkeypatch.setattr(config, "_REPO_ROOT", None)
    monkeypatch.setattr(config, "_REPO_ROOT_REFUSAL", None)


async def new_ticket(held: StandIn) -> str:
    """The id of a new task."""
    return (await held.create_issue("task", "A task", "The body."))["id"]


async def bodies(held: StandIn, issue: str) -> list[str]:
    """The thread's bodies, without the last newline that the rich-text round trip gives each one."""
    return [comment["body"].rstrip("\n") for comment in (await held.read_comments(issue))["comments"]]


def answer_of(result: CallToolResult) -> dict[str, Any]:
    """The JSON object that a tool call answered with."""
    assert result.is_error is False, result.content
    content = result.content[0]
    assert isinstance(content, TextContent), content
    return json.loads(content.text)


# ---- tests: what each flavour does with an issue and its thread ----------------------------------

BODY = "Uses some_name.\nSecond line."
BODY_AS_RICH = "Uses some\\_name. Second line.\n"
"""`BODY` after the rich-text round trip: an escaped underscore, a space for the soft break, and a last newline."""

both_flavours = pytest.mark.parametrize("flavour", ["rich", "markdown"])


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def held(tmp_path, monkeypatch, flavour: str) -> StandIn:
    """An empty tracker of the test's flavour, with the config that fits it."""
    use_config(monkeypatch, tmp_path, flavour)
    return stand_in(tmp_path / "state", flavour, "First Person")


@both_flavours
def test_the_whole_protocol_is_there_with_the_real_name_and_limit(held, flavour):
    real = {"rich": jira.JiraAdapter, "markdown": github.GithubAdapter}[flavour]
    assert isinstance(held, tracker.TrackerAdapter)
    assert (held.name, held.body_limit) == (real.name, real.body_limit)


@pytest.mark.anyio
@pytest.mark.parametrize("flavour", ["rich"])
async def test_the_rich_flavour_converts_bodies_and_reads_the_newest_page(held):
    issue = await new_ticket(held)
    posted = [await held.post_comment(issue, f"note {n}") for n in range(50)]
    assert (await held.get_issue(issue))["comments_truncated"] is False
    posted.append(await held.post_comment(issue, BODY))

    read = await held.get_issue(issue)

    assert read["comments_truncated"] is True
    assert [c["id"] for c in read["comments"]] == [p["comment_id"] for p in posted[:0:-1]]
    assert read["comments"][0]["body"] == BODY_AS_RICH
    whole = await held.read_comments(issue)
    assert [c["id"] for c in whole["comments"]] == [p["comment_id"] for p in posted]
    assert whole["comments_truncated"] is False


@pytest.mark.anyio
@pytest.mark.parametrize("flavour", ["markdown"])
async def test_the_markdown_flavour_keeps_bodies_and_reads_the_whole_thread_oldest_first(held):
    issue = await new_ticket(held)
    bodies = [BODY, *(f"note {n}" for n in range(60))]
    posted = [await held.post_comment(issue, body) for body in bodies]

    read = await held.get_issue(issue)

    assert [c["body"] for c in read["comments"]] == bodies
    assert "comments_truncated" not in read
    assert not {c["id"] for c in read["comments"]} & {p["comment_id"] for p in posted}


@pytest.mark.anyio
@both_flavours
async def test_read_comments_gives_the_ids_and_the_reference_of_get_issue(held, flavour):
    issue = await new_ticket(held)
    posted = [await held.post_comment(issue, "first"), await held.as_user("Second Person").post_comment(issue, "two")]

    thread, read = await held.read_comments(issue), await held.get_issue(issue)

    assert thread["issue"] == read["id"] == issue
    assert {(c["id"], c["url"]) for c in thread["comments"]} == {(c["id"], c["url"]) for c in read["comments"]}
    assert [c["url"] for c in thread["comments"]] == [p["url"] for p in posted]
    assert [c["author"] for c in thread["comments"]] == ["First Person", "Second Person"]
    assert [c["edited"] for c in thread["comments"]] == [False, False]
    assert set(thread["comments"][0]) == {"id", "url", "author", "created", "edited", "body"}

    held.edit_comment(issue, posted[1]["comment_id"], "two, by hand")
    for answer in (await held.read_comments(issue), await held.get_issue(issue)):
        assert {c["author"]: c["edited"] for c in answer["comments"]} == {"First Person": False, "Second Person": True}


@pytest.mark.anyio
@pytest.mark.parametrize("flavour", ["rich"])
async def test_a_rich_ticket_named_in_small_letters_is_the_same_ticket(held):
    issue = await new_ticket(held)
    await held.post_comment(issue.lower(), "hello")

    thread, read = await held.read_comments(issue.lower()), await held.get_issue(issue.lower())

    assert (thread["issue"], read["ref"], read["id"]) == (issue, issue, issue.lower())
    assert [c["body"] for c in thread["comments"]] == ["hello\n"]


@pytest.mark.anyio
@pytest.mark.parametrize("flavour", ["markdown"])
@pytest.mark.parametrize("ref", ["1", "#1", "https://github.com/octocat/repo/issues/1"])
async def test_every_spelling_of_a_markdown_ticket_is_the_same_ticket(held, ref):
    await new_ticket(held)
    held.lose_reply(issue="#1")
    with pytest.raises(TrackerError):
        await held.post_comment(ref, "hello")
    assert (await held.read_comments(ref))["issue"] == "https://github.com/octocat/repo/issues/1"
    assert await bodies(held, ref) == ["hello"]


@pytest.mark.anyio
@pytest.mark.parametrize(("flavour", "expected"), [("rich", BODY_AS_RICH), ("markdown", BODY)])
async def test_as_read_is_what_a_later_read_gives(held, expected):
    issue = await new_ticket(held)
    await held.post_comment(issue, BODY)
    await held.update_issue(issue, BODY)
    assert held.as_read(BODY) == expected
    assert (await held.read_comments(issue))["comments"][0]["body"] == expected
    assert (await held.get_issue(issue))["body"] == expected


@pytest.mark.anyio
@pytest.mark.parametrize("flavour", ["rich"])
async def test_words_in_angle_brackets_stay_in_a_rich_body_and_comment(held):
    text = "Use <name> for <PROJ-7>.\n\n<tenant-id>\n"
    issue = (await held.create_issue("task", "A task", text))["id"]
    await held.post_comment(issue, text)

    read = await held.get_issue(issue)

    for body in (read["body"], read["comments"][0]["body"]):
        assert body.replace("\\<", "<") == text


@pytest.mark.anyio
@both_flavours
async def test_a_line_is_added_once_and_the_body_before_it_stays(held):
    issue, line = await new_ticket(held), "Epic: <https://example.com/epic/1>"
    added = [(await held.add_line(issue, line))["created"] for _ in range(2)]
    body = (await held.get_issue(issue))["body"]
    assert added == [True, False]
    assert body.startswith("The body.\n\n") and body.count("Epic: ") == 1


@pytest.mark.anyio
@both_flavours
async def test_get_issue_narrows_to_the_newest_comment_under_a_heading(held):
    issue = await new_ticket(held)
    for body in ("# Plan one", "# Plan two", "chat"):
        await held.post_comment(issue, body)
    read = await held.get_issue(issue, "# Plan", with_newer=True)
    assert [c["body"].strip() for c in read["comments"]] == ["chat", "# Plan two"]
    assert (read["comments_total"], read["comments_matching"]) == (3, 2)


@pytest.mark.anyio
@both_flavours
async def test_get_issue_names_who_else_has_it_unless_the_account_is_not_known(held, flavour):
    issue = await new_ticket(held)
    held.fail_account(issue=issue)
    assert (await held.get_issue(issue))["taken_by"] == [], "nobody is assigned, so nobody asks who this is"

    await held.assign(issue)
    second = held.as_user("Second Person")
    assert (await held.get_issue(issue))["taken_by"] is None
    assert (await held.get_issue(issue))["taken_by"] == []
    assert (await second.get_issue(issue))["taken_by"] == ["First Person"]

    await second.assign(issue)
    assert (await held.get_issue(issue))["taken_by"] == ["Second Person"]
    left = {"rich": [], "markdown": ["First Person"]}[flavour]
    assert (await second.get_issue(issue))["taken_by"] == left


@pytest.mark.anyio
@pytest.mark.parametrize("flavour", ["markdown"])
async def test_a_markdown_tracker_is_public_for_everybody_once_it_is_made_so(held):
    issue = await new_ticket(held)
    assert await held.is_public(issue) is False
    held.set_public()
    assert await held.as_user("Second Person").is_public(issue) is True
    assert await held.is_public("99") is None
    held.fail_reads()
    assert [await held.is_public(issue), await held.is_public(issue)] == [None, True]
    held.set_public(None)
    assert await held.is_public(issue) is None


@pytest.mark.anyio
@pytest.mark.parametrize("flavour", ["rich"])
async def test_a_rich_tracker_is_never_public_and_cannot_be_made_so(held):
    assert await held.is_public(await new_ticket(held)) is False
    with pytest.raises(ValueError, match="no repositories"):
        held.set_public()


@pytest.mark.anyio
@both_flavours
async def test_times_always_increase_unless_a_clock_is_given(held, flavour):
    issue = await new_ticket(held)
    for _ in range(3):
        await held.post_comment(issue, "x")
    times = [c["created"] for c in (await held.read_comments(issue))["comments"]]
    assert times == sorted(set(times))

    fixed = stand_in(held.folder, flavour, clock=lambda: datetime(2030, 1, 2, 3, 4, 5, tzinfo=UTC))
    await fixed.post_comment(issue, "x")
    created = (await held.read_comments(issue))["comments"][-1]["created"]
    assert created == {"rich": "2030-01-02T03:04:05.000+0000", "markdown": "2030-01-02T03:04:05Z"}[flavour]


@pytest.mark.anyio
@both_flavours
async def test_an_issue_reads_back_what_was_written_to_it(held, flavour, tmp_path):
    epic = (await held.create_issue("epic", "An epic"))["id"]
    issue = (await held.create_issue("bug", "A widget", "The body.", epic))["id"]
    blocker = await new_ticket(held)
    await held.set_status(issue, "in-review")
    await held.add_label(issue, "one")
    await held.add_dependency(issue, blocker)
    source = tmp_path / "log.txt"
    source.write_text("old", encoding="utf-8")
    await held.attach_artifact(issue, source)
    source.write_text("new", encoding="utf-8")
    assert (await held.attachment_update(issue, source))["replaced"] == 1

    read = await held.get_issue(issue)
    assert read["body"].strip() == "The body."
    assert [read[key] for key in ("title", "status", "type", "parent", "labels", "dependencies")] == [
        "A widget",
        "in-review",
        "bug",
        epic,
        ["one"],
        [blocker],
    ]
    assert (await held.get_issue(epic))["children"] == [issue]
    assert (await held.get_issue(blocker))["dependencies"] == []
    await held.update_issue(issue, title="A renamed widget")
    assert (await held.remove_dependency(issue, blocker))["removed"] is True
    assert (await held.remove_dependency(issue, blocker))["removed"] is False
    read = await held.get_issue(issue)
    assert (read["title"], read["body"].strip(), read["dependencies"]) == ("A renamed widget", "The body.", [])
    found = await held.find_issues(status="in-review", issue_type="bug", parent=epic, text="WIDGET")
    assert [item["id"] for item in found["issues"]] == [issue]
    assert (await held.find_issues(status="done"))["issues"] == []
    await held.attachment_download(issue, "log.txt", tmp_path / "copy.txt")
    assert (tmp_path / "copy.txt").read_text(encoding="utf-8") == "new"


@pytest.mark.anyio
@pytest.mark.parametrize("flavour", ["rich"])
async def test_a_rich_search_pages_by_its_token(held):
    made = [await new_ticket(held) for _ in range(3)]
    first = await held.find_issues(limit=2)
    rest = await held.find_issues(limit=2, page_token=first["next_page_token"])
    assert [item["id"] for page in (first, rest) for item in page["issues"]] == made[::-1]
    assert (first["is_last"], rest["is_last"]) == (False, True)


@both_flavours
def test_a_folder_keeps_the_flavour_it_was_made_with(held, flavour):
    other = next(name for name in FLAVOURS if name != flavour)
    with pytest.raises(ValueError, match=flavour):
        stand_in(held.folder, other)


if __name__ == "__main__":
    main()
