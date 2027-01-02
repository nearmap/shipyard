"""A pull request's comments as a place that `record_save` can save a record in, and what no record there may hold.

A pull request is on the code host, whichever tracker holds its ticket, and it can be public where the ticket is not.
So its store reads and posts through the code host alone, and asks it whether the repository of this very pull request
is a public one. Where that is so, or is not known, a save leaves out who the record is for and what it came from.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Any

from anyio import to_thread

from .. import cleaning, config, record_save, records
from . import comment

_PUBLIC = {"public": True, "private": False, "internal": False}
"""Whether each visibility the code host has is a public one. An internal repository is open to one company alone."""


MAY_LEAVE_OUT = "On a pull request that is or may be public, the post leaves out who it is for and its `sources`."
"""What a check says, as it asks the code host nothing."""


class Store:
    """The comments of one pull request, for one save. It adds the session marker and takes it out of what it reads."""

    body_limit: int = comment.BODY_LIMIT - len(comment.signed("", "0" * 36))

    def __init__(self, session: str = "") -> None:
        self._session = session
        self._thread: dict[str, Any] = {}
        """The last thread that could be read."""
        self._posted: dict[str, str] = {}
        """The text of each comment this store posted, by its id."""

    async def read_comments(self, issue: str) -> dict[str, Any]:
        """As `TrackerAdapter.read_comments`, for the pull request at the URL `issue`, and as `record_save.Store`."""
        self._thread = await to_thread.run_sync(_read, issue)
        return self._thread

    def as_read(self, body: str) -> str:
        """What `read_comments` gives for a comment posted as `body`."""
        return _unsigned(comment.signed(body, "0" * 8 + "-0000" * 3 + "-" + "0" * 12))

    async def post_comment(self, issue: str, body: str) -> dict[str, Any]:
        """Post `body` with the marker. The read that comes after every save says whether it stands whole."""
        at = comment.checked(issue, self._session)
        endpoint = f"repos/{at['owner']}/{at['repo']}/issues/{at['n']}/comments"
        payload = {"body": comment.signed(body, self._session)}
        made = await to_thread.run_sync(comment.call, at["host"], endpoint, payload)
        name = str(made["id"])
        self._posted[name] = body
        return {"id": self._thread.get("issue", issue), "comment_id": name, "url": str(made["html_url"])}

    def left_out(self, comment_id: str) -> str | None:
        """What to say of the comment `comment_id` when it names nobody and nothing, as it may be public; else None."""
        if not self._thread or self._thread["public"] is False:
            return None
        bodies = {entry["id"]: entry["body"] for entry in self._thread["comments"]} | self._posted
        read = records.parse(bodies.get(comment_id, ""))
        if read is None or read.record is None or read.record.for_ or read.record.sources:
            return None
        why = "The repository is public" if self._thread["public"] else "Whether the repository is public is not known"
        return f"{why}, so the comment does not say who it is for, and has none of its `sources`."


def _read(pr_url: str) -> dict[str, Any]:
    at = comment.checked_url(pr_url)
    base = f"repos/{at['owner']}/{at['repo']}"
    pull = comment.call(at["host"], f"{base}/pulls/{at['n']}")
    on = str(pull["html_url"])
    # Its own name for the pull request, however the caller spelled it: the kept copy and the lock go by it.
    if not comment.PR_URL.fullmatch(on):
        named = records.shown(on, records.LONG)
        raise comment.CommentError(f"the code host names the pull request {named}, which is no URL of one")
    held = comment.listed(at["host"], f"{base}/issues/{at['n']}/comments?per_page=100")
    return {
        "issue": on,
        "comments": [_comment(entry) for entry in held],
        "comments_truncated": False,
        "public": is_public(pull),
    }


def is_public(pull: Mapping[str, Any]) -> bool | None:
    """Whether the repository of `pull`, as the code host gives it, is a public one; None when that is not known."""
    repo = (pull.get("base") or {}).get("repo") or {}
    return _PUBLIC.get(str(repo.get("visibility")))


def _comment(entry: Any) -> dict[str, Any]:
    if not isinstance(entry, dict) or "id" not in entry:
        raise comment.CommentError("a comment of the pull request came back in a shape that cannot be read")
    created, updated = entry.get("created_at"), entry.get("updated_at")
    return {
        "id": str(entry["id"]),
        "url": str(entry.get("html_url") or ""),
        "author": str((entry.get("user") or {}).get("login") or ""),
        "created": str(created or ""),
        "edited": updated != created if created and updated else None,
        "body": _unsigned(str(entry.get("body") or "")),
    }


def _unsigned(body: str) -> str:
    own = comment.MARKER_RE.search(body)
    return f"{body[: own.start()].rstrip()}\n" if own else body


# --- What no record on a pull request may hold -----------------------------------------------------------------------


def faults(request: record_save.Request) -> list[str]:
    """As `faults_in`, for each text of `request`."""
    return faults_in(record_save.texts(request))


def faults_in(texts: Iterable[tuple[str, str]]) -> list[str]:
    """Each of `texts`, by its field, with what must never be public: other words mend each of them.

    What may be meant so is no fault, or a finished review could not be told: `warnings` names it.
    """
    places = _this_machine()

    def without_paths(text: str) -> str:
        return cleaning.clean(text, places)[0]

    said = []
    for name, text in texts:
        if at := record_save.marked(name, text, cleaning.LOCAL_PATH, without_paths):
            said.append(
                f"{at[0]}: names a path of this machine, `{at[1]}`: give it relative to the repository or as a URL, "
                "or in words"
            )
        if at := record_save.marked(name, text, cleaning.CREDENTIAL, cleaning.without_known_credentials):
            said.append(
                f"{at[0]}: holds what looks like a credential, `{at[1]}`: say it in words, and if it is a real one, "
                "tell the person where it stood"
            )
        if comment.ANY_MARKER.search(text):
            said.append(f"{name}: holds a shipyard:agent marker, which only the tool writes")
    return said


def warnings(request: record_save.Request, clean: Callable[[str], str]) -> list[str]:
    """What in `request`, its texts through `clean`, may be a credential and may be meant so."""
    found = (
        record_save.marked(name, clean(text), cleaning.CREDENTIAL, cleaning.without_named_values)
        for name, text in record_save.texts(request)
    )
    return [
        f"{at[0]}: `{at[1]}` may stand for a credential. If it is one, tell the person: it has to be replaced, "
        "and taken out here."
        for at in found
        if at
    ]


def _this_machine() -> cleaning.Places:
    folders = [config.resolved_root(), config.main_checkout(), Path.home()]
    folders += [Path(str(config.get(key))) for key in ("scratch.dir", "worktree.root")]
    spelled = {str(way) for folder in folders for way in (folder, folder.resolve()) if len(way.parts) > 1}
    return cleaning.Places(private=tuple(sorted(spelled)))
