"""Jira REST, spoken by a long-lived server process. This is the implementation, not a wrapper.

Every canonical verb of `skills/tracker/CONTRACT.md` is served from here. All of them return a dict
or raise `TrackerError`, never print and never `SystemExit`: inside the MCP server stdout carries
JSON-RPC frames, and an exit would end a process that still has other calls to serve. The verbs are
`async` over httpx2 so an upload waiting on Jira does not block an unrelated tool call.

Account identifiers come from resolved config; the credential is read from the environment only,
is put into the `Authorization` header and nowhere else, and never appears in a URL, in a
returned dict, or in an exception message.
"""

from __future__ import annotations

import base64
import hashlib
import json
import mimetypes
import os
from pathlib import Path
import re
import secrets
from urllib.parse import quote

import httpx2

from ... import config
from .. import (
    LINK_KINDS,
    TIMEOUT_SECONDS,
    TrackerError,
    about_comments,
    canonical_type,
    native_status,
    native_type,
    paragraphs,
    status_fields,
)
from . import adf

TOKEN_ENV = "ACLI_TOKEN"
# The sy server reads its environment once, from the Claude Code process that started it.
TOKEN_CAUSES = f"a wrong or revoked {TOKEN_ENV} or a wrong tracker_config.email causes this"
TOKEN_RESTART = (
    f"The sy server holds the {TOKEN_ENV} Claude Code started with, so after exporting or rotating it since, "
    "restart Claude Code: /mcp reconnect does not refresh it"
)
API = "/rest/api/3"

SUMMARY_FIELDS = ("summary", "status", "issuetype", "parent", "labels")
"""The fields behind every key `find-issues` reports per item, and the same keys inside `get-issue`.

One tuple rather than two lists because the two verbs are required to agree: an item from a search
must carry the same keys, canonicalised the same way, as the corresponding read.
"""

ISSUE_FIELDS = (*SUMMARY_FIELDS, "description", "subtasks", "issuelinks", "assignee")
"""Exactly what a full read needs. Named explicitly instead of `*all`, which fetches every custom
field on the board — kilobytes of noise per issue that nothing above this seam looks at."""

BLOCKS = "Blocks"
"""The Jira link type behind the canonical `add-dependency` relation."""

LINK_TYPES = {"relates": "Relates", "duplicates": "Duplicate", "clones": "Cloners", "causes": "Problem/Incident"}
"""The default Jira link type behind each `add-link` kind; `tracker_config.link_types` overrides any of them."""

BLOCKER_SIDE = "inwardIssue"
BLOCKED_SIDE = "outwardIssue"
"""Which end of a `Blocks` link each role occupies, in both the write and the read: the blocker is the
inward end and the issue it blocks is the outward end.

Named rather than inlined because the two are trivially swappable and a swap is silent: it inverts
every dependency the server reports while every call still succeeds, and a suite that reads direction
only through these names passes either way. Measure them, don't derive them: Jira's own prose is not
safe here — the `issueLink` POST docs call `outwardIssue` the "from" issue and the admin docs describe
the outward description as "how a work item affects other work items", which compose to blocker =
`outwardIssue`, the pre-fix (wrong) assignment this file shipped with; that composition is plausibly how
it got inverted in the first place. Instead take a link whose direction is known independently (created
by hand in the Jira UI, say) and `GET /issue/<KEY>` on both ends: per `_linked`'s docstring below, the
field a counterpart appears under (`inwardIssue`/`outwardIssue`) is that counterpart's own posted role,
so whichever end the known blocker appears under is `BLOCKER_SIDE`. Read the slot names, not link
descriptions: a description is admin-editable prose, which is what this docstring refuses to depend on."""

COMMENT_PAGE = 50
"""How many comments one read returns, newest first: a bound truncates the oldest rather than the
most recent, which is the useful half of a long ship log."""

THREAD_PAGE = 100
THREAD_PAGES = 50
"""How many comments `read_comments` asks for at a time, and how many such pages it reads at most."""

FORBIDDEN_IN_FILENAME = ('"', "\\", "\r", "\n")
"""Characters an attachment's name may not contain, because the multipart header is built by hand:
a quote closes `filename="..."` early, a backslash can escape into the quoted string, and a CR or
LF starts a header line of the caller's choosing."""

RESULT_CEILING = 200
"""The hard cap on a search's `maxResults`, whatever a caller asks for. An unbounded search on a
busy project is a large response assembled in memory for a caller that wanted a page."""

LEAF_TYPES = ("task", "bug")
"""The canonical types whose children Jira's `subtasks` field really does report.

Membership is tested positively rather than by asking whether the type *is* an Epic, because
`canonical_type` passes a native name it does not map through unchanged: an issue at a hierarchy
level above Epic, at a custom level, or carrying no `issuetype` at all is not `"epic"` either, and
excluding only `"epic"` sent every one of them to `subtasks` — empty for all of them — so a
decomposed parent read as childless, with no error and no truncation flag to make that look wrong.

Getting this wrong in the safe direction costs one search on an issue that has no children to find.
Getting it wrong in the other direction is silent, and `children: []` is what the duplicate-work and
decomposition checks above this seam read as "nothing has been planned here yet".
"""

NOT_FOUND = 404
"""The one status that means a configured project key names nothing this account can read."""

NOT_A_REFUSAL = (408, 425, 429)
"""The 4xx answers that say "not now" rather than "no"."""
_MEDIA_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


_ACCOUNT_IDS: dict[str, str] = {}
"""The account id that `myself` gave for each site and credential, under a hash of the two, so that a changed
credential is asked about again and none is kept here. It serves `taken_by`; a write asks Jira itself."""


class JiraStatusError(TrackerError):
    """A `TrackerError` for a call Jira actually answered, carrying the status it answered with.

    `_project_key` has to tell a 404 from a stall before it blames the configured project key, so the
    status rides on the exception rather than being parsed back out of its message.
    """

    def __init__(self, message: str, status: int) -> None:
        super().__init__(message)
        self.status = status
        self.refused = 400 <= status < 500 and status not in NOT_A_REFUSAL


class JiraAdapter:
    """The canonical tracker verbs, implemented against the Jira Cloud REST API."""

    name = "jira"
    # Characters, a margin under the Cloud limit that Atlassian's JCMA migration KB states for both description
    # and comments (citing JRACLOUD-59124); the jira.text.field.character.limit property behind it is tunable
    # in Data Center only (JRACLOUD-63007); JRACLOUD-68949 corroborates the description-field limit. Its unit
    # is undocumented under ADF, and Jira has refused a plan a few hundred Markdown characters under it.
    body_limit: int = 30_000

    def __init__(self) -> None:
        self._account_id: str | None = None

    async def create_issue(self, issue_type: str, title: str, body: str = "", parent: str | None = None) -> dict:
        """Create an issue of a canonical type in the configured project; `parent` makes it a child.

        Jira enforces its own hierarchy: a type that cannot be parented to `parent`'s type comes back
        as a `TrackerError` carrying Jira's own 400 detail naming the field.
        """
        project = _project()
        native = native_type(issue_type)
        base, auth = _credentials()
        # `reporter` is required by Jira's `createmeta` but deliberately omitted: Jira then defaults it
        # to the authenticated account, where sending it lets a shared config file decide whose issue.
        fields: dict[str, object] = {
            "project": {"key": project},
            "issuetype": {"name": native},
            "summary": title,
            "description": adf.markdown_to_adf(body),
        }
        if parent:
            fields["parent"] = {"key": parent}
        created = await _send_json("POST", f"{base}{API}/issue", auth, {"fields": fields}, expect=(200, 201))
        key = _field(created, "key")
        if not key:
            raise TrackerError(f"create in {project} returned no issue key; treat the issue as not created")
        return {"id": key, "url": _browse(base, key), "type": issue_type, "title": title, "parent": parent}

    async def get_issue(self, issue: str, latest_comment_heading: str | None = None, with_newer: bool = False) -> dict:
        """Read one issue and its comments, with rich text as Markdown and statuses canonicalised.

        Three calls at most: the field read scoped to `ISSUE_FIELDS`, a bounded newest-first comment
        read, and a child search on anything that is not a `LEAF_TYPES` type. The first read of an assigned
        issue in this process adds the one `_taken_by` makes. `comments_truncated` and
        `children_truncated` report whether either bound cut anything off — a clipped page and a
        genuinely quiet issue read identically otherwise.
        """
        base, auth = _credentials()
        key, fields = await _read_issue(base, auth, issue, ISSUE_FIELDS)
        children, children_truncated = await self._children(issue, fields)
        _, thread = await request(
            "GET", f"{base}{API}/issue/{issue}/comment?maxResults={COMMENT_PAGE}&orderBy=-created", auth
        )
        comments, truncated = _comments(issue, thread)
        comments = _with_urls(base, key or issue, comments)
        return {
            **_summary(base, issue, fields),
            "ref": key,
            "body": adf.adf_to_markdown(fields.get("description")),
            "children": children,
            "children_truncated": children_truncated,
            "dependencies": _linked(fields.get("issuelinks"), BLOCKER_SIDE, "issuelinks"),
            "links": _links(fields.get("issuelinks"), "issuelinks"),
            "comments": comments,
            "comments_truncated": truncated,
            "taken_by": await self._taken_by(base, auth, fields),
            **about_comments(comments, key or issue, latest_comment_heading, with_newer, cut=truncated),
        }

    async def read_comments(self, issue: str) -> dict:
        """The whole thread, oldest first, under the key Jira itself gives the issue."""
        base, auth = _credentials()
        # Jira answers for `proj-7` and for the key from before a move, so only its answer names the issue.
        key, _ = await _read_issue(base, auth, issue, ("summary",))
        if not key:
            raise TrackerError(f"read of {issue} returned no issue key, so whose comments these are is unknown")
        comments, truncated = await _thread(base, auth, key)
        return {
            "issue": key,
            "comments": _with_urls(base, key, comments),
            "comments_truncated": truncated,
        }

    def as_read(self, body: str) -> str:
        """`body` through this adapter's own conversion to rich text and back."""
        return adf.adf_to_markdown(adf.markdown_to_adf(body))

    async def is_public(self, issue: str) -> bool | None:
        """False: a Jira issue is in no repository. It says nothing of a project open to anonymous readers."""
        return False

    async def update_issue(self, issue: str, body: str | None = None, title: str | None = None) -> dict:
        """Replace `issue`'s description with `body`, converted to Jira rich text, its summary with `title`, or both."""
        base, auth = _credentials()
        fields: dict[str, object] = {} if title is None else {"summary": title}
        if body is not None:
            fields["description"] = adf.markdown_to_adf(body)
        await _send_json("PUT", f"{base}{API}/issue/{issue}", auth, {"fields": fields})
        return {"id": issue, "updated": True, "url": _browse(base, issue)}

    async def add_line(self, issue: str, line: str) -> dict:
        """Append `line` to `issue`'s stored description as one paragraph, then compare every earlier node.

        The stored document goes back as it was read, never through Markdown: that conversion drops the id of an
        image, colours and much else that a person put there.
        """
        base, auth = _credentials()
        result = {"id": issue, "url": _browse(base, issue)}
        before = _description(issue, await _read_fields(base, auth, issue, ("description",)))
        after = _with_line(before, line)
        if after is None:
            return {**result, "created": False}
        await _send_json("PUT", f"{base}{API}/issue/{issue}", auth, {"fields": {"description": after}})
        unsure = f"The line may be on {issue} now, and the history of the issue has the former description"
        try:
            stored = _description(issue, await _read_fields(base, auth, issue, ("description",)))["content"]
        except TrackerError as exc:
            raise TrackerError(f"the write to {issue} could not be read back. {unsure}. {exc}") from exc
        count = len(before["content"])
        if stored[:count] != before["content"]:
            raise TrackerError(f"{issue} reads back with other text changed than the added line. {unsure}")
        if not paragraphs.has(stored[count:], after["content"][-1]):
            raise TrackerError(f"the line is not at the end of {issue} as it reads back. {unsure}")
        return {**result, "created": True}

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
        """One page of issues in the configured project matching the given filters.

        Paging is by opaque token and reports no total: exactly one page is fetched, and a caller that
        wants more asks again with the returned `next_page_token` rather than having this verb walk the
        whole board.
        """
        return await self._search(
            _project(),
            status=status,
            issue_type=issue_type,
            parent=parent,
            text=text,
            limit=limit,
            page_token=page_token,
        )

    async def _search(
        self,
        project: str | None = None,
        *,
        status: str | None = None,
        issue_type: str | None = None,
        parent: str | None = None,
        text: str | None = None,
        limit: int = 50,
        page_token: str | None = None,
    ) -> dict:
        """One page of issues matching the given filters: the search both readers share.

        `project` is optional because the two callers scope differently: `find-issues` is about the
        configured board, while `get-issue`'s child search scopes by `parent = <key>` alone.
        `page_token` is Jira's own `nextPageToken`.
        """
        if limit <= 0:
            raise TrackerError(f"limit must be a positive number of issues, got {limit}")
        clauses = [f"project = {_jql(project)}"] if project else []
        if status:
            clauses.append(f"status = {_jql(native_status(status))}")
        if issue_type:
            clauses.append(f"issuetype = {_jql(native_type(issue_type))}")
        if parent:
            clauses.append(f"parent = {_jql(parent)}")
        if text:
            clauses.append(f"text ~ {_jql(text)}")
        if not (project or parent):
            raise TrackerError(
                "a search scoped by neither project nor parent is not bounded to a single issue or "
                "board; Jira's search API rejects an unbounded query outright, and this adapter does "
                "not treat a status/type/text filter as bounding on its own, since it does not scope "
                "to one board or one issue's children — refusing before the request"
            )
        base, auth = _credentials()
        payload: dict[str, object] = {
            "jql": " AND ".join(clauses),
            "maxResults": min(limit, RESULT_CEILING),
            "fields": list(SUMMARY_FIELDS),
        }
        # Sent only when a caller supplies one: the endpoint reads this key's presence, not its value,
        # so a first-page request carrying an empty token is not the same request as one carrying none.
        if page_token:
            payload["nextPageToken"] = page_token
        # The classic `GET /search` endpoint is gone (410), so the JQL is POSTed to `/search/jql`.
        page = await _send_json("POST", f"{base}{API}/search/jql", auth, payload, expect=(200,))
        entries = page.get("issues") if isinstance(page, dict) else None
        if not isinstance(page, dict) or not isinstance(entries, list):
            raise TrackerError(f"search returned no issues list; got {_shape(page)}")
        items = []
        for entry in entries:
            fields = entry.get("fields") if isinstance(entry, dict) else None
            if not isinstance(fields, dict):
                raise TrackerError(f"a search result carried no fields block; got {_shape(entry)}")
            key = _str_field(entry, "key")
            if not key:
                raise TrackerError(f"a search result carried no issue key; got {_shape(entry)}")
            items.append(_summary(base, key, fields))
        return {
            "issues": items,
            "count": len(items),
            # Derived from `nextPageToken`, not the spec's own `isLast`: both were present in every live
            # response, and paging on one source of truth cannot disagree with itself.
            "is_last": not _field(page, "nextPageToken"),
            "next_page_token": _field(page, "nextPageToken"),
        }

    async def set_status(self, issue: str, status: str) -> dict:
        """Move `issue` to the column this repo uses for a canonical status, verified by reading back.

        An issue already in the target column is left there and reported as moved, since many workflows
        have no self-transition. Otherwise, when nothing reachable matches, this fails listing the reachable
        targets rather than retrying blind: a workflow gap has to be seen, not absorbed.
        """
        target = native_status(status)
        base, auth = _credentials()
        _, listing = await request("GET", f"{base}{API}/issue/{issue}/transitions", auth)
        available = listing.get("transitions") if isinstance(listing, dict) else None
        if not isinstance(available, list):
            raise TrackerError(f"no transitions are available on {issue}; got {_shape(listing)}")
        wanted = target.strip().lower()
        # Keyed on each transition's `to.name`, never the transition's own `name`: they often coincide,
        # but they are different fields and matching the wrong one moves the issue to the wrong column.
        reachable = {_field(t.get("to"), "name") or "?": _field(t, "id") for t in available if isinstance(t, dict)}
        matched = next((tid for name, tid in reachable.items() if name.strip().lower() == wanted), None)
        if not matched:
            current = _field((await _read_fields(base, auth, issue, ("status",))).get("status"), "name")
            if (current or "").strip().lower() == wanted:
                return {"id": issue, "status": status, "native": current}
            raise TrackerError(
                f"no transition from {issue}'s current status reaches {target!r}; "
                f"reachable targets: {', '.join(sorted(reachable)) or 'none'}"
            )
        await _send_json("POST", f"{base}{API}/issue/{issue}/transitions", auth, {"transition": {"id": matched}})
        moved = _field((await _read_fields(base, auth, issue, ("status",))).get("status"), "name")
        if (moved or "").strip().lower() != wanted:
            raise TrackerError(
                f"{issue} still reads {moved!r} after transition {matched} toward {target!r}; treat the move as failed"
            )
        return {"id": issue, "status": status, "native": moved}

    async def assign(self, issue: str, assignee: str = "@me", unless_taken: bool = False) -> dict:
        """Assign `issue` to the authenticated account; any other assignee is refused, not coerced."""
        if assignee != "@me":
            raise TrackerError(f"only self-assignment is supported by this adapter; got {assignee!r}, expected '@me'")
        base, auth = _credentials()
        account_id = await self._account(base, auth)
        if unless_taken:
            owner = (await _read_fields(base, auth, issue, ("assignee",))).get("assignee")
            if owner and _field(owner, "accountId") != account_id:
                return {"id": issue, "taken_by": [_field(owner, "displayName") or _field(owner, "accountId") or "?"]}
        await _send_json("PUT", f"{base}{API}/issue/{issue}/assignee", auth, {"accountId": account_id})
        return {"id": issue, "assignee": account_id}

    async def link_parent(self, issue: str, parent: str) -> dict:
        """Set `issue`'s parent, which on Jira is a field write rather than a link."""
        base, auth = _credentials()
        await _send_json("PUT", f"{base}{API}/issue/{issue}", auth, {"fields": {"parent": {"key": parent}}})
        return {"id": issue, "parent": parent}

    async def add_dependency(self, issue: str, blocked_by: str) -> dict:
        """Record that `blocked_by` blocks `issue`, then re-read to prove the link arrived.

        A reversed dependency reads as entirely plausible and misleads every later decomposition, so a
        link the read-back cannot find is a failure here rather than a warning. `verified: True` claims
        exactly that much: the link is on the blocker and readable. It cannot claim `BLOCKER_SIDE` and
        `BLOCKED_SIDE` name the ends Jira's way, since a write read back through the same two constants
        confirms either assignment of them.
        """
        base, auth = _credentials()
        # BLOCKER_SIDE/BLOCKED_SIDE: see their docstring for which slot is which and why it's measured.
        payload = {
            "type": {"name": BLOCKS},
            BLOCKER_SIDE: {"key": blocked_by},
            BLOCKED_SIDE: {"key": issue},
        }
        await _send_json("POST", f"{base}{API}/issueLink", auth, payload, expect=(200, 201, 204))
        links = (await _read_fields(base, auth, blocked_by, ("issuelinks",))).get("issuelinks")
        # `strict=False`: the POST has already landed, so drift in some unrelated pre-existing link must
        # not fail a write that succeeded and invite a retry that duplicates it. Field drift still raises.
        if issue not in _linked(links, BLOCKED_SIDE, "issuelinks", strict=False):
            raise TrackerError(
                f"direction not confirmed after creating the link: reading {blocked_by} shows no "
                f"readable {BLOCKS} link naming {issue} as the blocked issue. Refusing to report the "
                "dependency; check and fix by hand"
            )
        return {"id": issue, "blocked_by": blocked_by, "verified": True}

    async def remove_dependency(self, issue: str, blocked_by: str) -> dict:
        """Delete each `Blocks` link in which `blocked_by` blocks `issue`, then re-read to prove that none is left.

        Read on `issue`, where the blocker is the counterpart under `BLOCKER_SIDE`, so the reverse link never matches.
        """
        base, auth = _credentials()
        links = (await _read_fields(base, auth, issue, ("issuelinks",))).get("issuelinks")
        found = _blocking_link_ids(links, blocked_by, "issuelinks")
        for link_id in found:
            status, _ = await request("DELETE", f"{base}{API}/issueLink/{link_id}", auth)
            if status not in (200, 204):
                raise TrackerError(f"expected HTTP 200/204 deleting link {link_id} from {issue}, got {status}")
        if found:
            links = (await _read_fields(base, auth, issue, ("issuelinks",))).get("issuelinks")
            if _blocking_link_ids(links, blocked_by, "issuelinks"):
                raise TrackerError(f"{blocked_by} still blocks {issue} after the delete; check and fix by hand")
        return {"id": issue, "blocked_by": blocked_by, "verified": True, "removed": bool(found)}

    async def add_link(self, issue: str, target: str, kind: str) -> dict:
        """Record `issue` `kind` `target` as a link of the configured type, then re-read to prove it arrived.

        The type is checked against the site before the write, and an identical link already on `target`
        is reported with `created: False` rather than posted again.
        """
        if kind not in LINK_KINDS:
            raise TrackerError(f"unknown link kind {kind!r}; expected one of {', '.join(LINK_KINDS)}")
        name = _link_types()[kind]
        base, auth = _credentials()
        _, listing = await request("GET", f"{base}{API}/issueLinkType", auth)
        site_names = _type_names(listing)
        if name.lower() not in {n.lower() for n in site_names}:
            raise TrackerError(
                f"link kind {kind!r} maps to the Jira link type {name!r}, which this site does not have. Set "
                f"tracker_config.link_types.{kind} to one of the site's types: {', '.join(site_names) or 'none'}"
            )
        result = {"id": issue, "target": target, "kind": kind, "verified": True}
        existing = (await _read_fields(base, auth, target, ("issuelinks",))).get("issuelinks")
        if issue in _linked(existing, BLOCKER_SIDE, "issuelinks", link_type=name):
            return {**result, "created": False}
        payload = {"type": {"name": name}, BLOCKER_SIDE: {"key": issue}, BLOCKED_SIDE: {"key": target}}
        await _send_json("POST", f"{base}{API}/issueLink", auth, payload, expect=(200, 201, 204))
        links = (await _read_fields(base, auth, target, ("issuelinks",))).get("issuelinks")
        if issue not in _linked(links, BLOCKER_SIDE, "issuelinks", strict=False, link_type=name):
            raise TrackerError(
                f"link not confirmed after creating it: reading {target} shows no readable {name} link "
                f"naming {issue} as the subject. Refusing to report the link; check and fix by hand"
            )
        return {**result, "created": True}

    async def add_label(self, issue: str, label: str) -> dict:
        """Add `label` to `issue`, preserving the labels already there.

        Jira has no append: the field is replaced wholesale, so the current set is read and written
        back with `label` unioned in.
        """
        base, auth = _credentials()
        current = (await _read_fields(base, auth, issue, ("labels",))).get("labels") or []
        # Aborted rather than coerced: coercing an unreadable labels field into a list deletes labels.
        if not isinstance(current, list) or not all(isinstance(x, str) for x in current):
            raise TrackerError(
                f"{issue} returned a labels field that is not a list of strings; refusing to write it "
                "back and lose the labels it does have"
            )
        intended = current if label in current else [*current, label]
        await _send_json("PUT", f"{base}{API}/issue/{issue}", auth, {"fields": {"labels": intended}})
        return {"id": issue, "labels": intended}

    async def post_comment(self, issue: str, body: str) -> dict:
        """Comment on `issue` with `body` converted from Markdown to Jira rich text."""
        base, auth = _credentials()
        # Converted here rather than client-side: the node classes a Markdown-ish client drops silently —
        # bullet lists and fenced code — are exactly the ones a ship log is made of.
        created = await _send_json(
            "POST", f"{base}{API}/issue/{issue}/comment", auth, {"body": adf.markdown_to_adf(body)}, expect=(200, 201)
        )
        comment_id = _field(created, "id")
        if not comment_id:
            raise TrackerError(f"comment on {issue} returned no id; treat the comment as not posted")
        return {"id": issue, "comment_id": comment_id, "url": _comment_url(base, issue, comment_id)}

    async def attach_artifact(self, issue: str, path: Path) -> dict:
        """Upload `path` to `issue` and return the response evidence confirming the write."""
        base, auth = _credentials()
        return await _upload(base, auth, issue, path)

    async def type_convert(self, issue: str, issue_type: str) -> dict:
        """Change `issue`'s type to a canonical type, verified by reading the type back.

        A Jira workflow can accept the field write and leave the type where it was, so an unverified
        conversion fails naming the type the issue still carries: a caller told an issue is now an Epic
        will decompose it as one.
        """
        native = native_type(issue_type)
        base, auth = _credentials()
        await _send_json("PUT", f"{base}{API}/issue/{issue}", auth, {"fields": {"issuetype": {"name": native}}})
        actual = _field((await _read_fields(base, auth, issue, ("issuetype",))).get("issuetype"), "name")
        if (actual or "").strip().lower() != native.strip().lower():
            raise TrackerError(
                f"{issue} still reads type {actual or 'unset'!r} rather than {native!r} after the write; the "
                "workflow may restrict this conversion. Treat the change as failed"
            )
        return {"id": issue, "type": issue_type, "native": actual}

    async def attachment_download(self, issue: str, filename_or_id: str, output_path: Path) -> dict:
        """Write the one attachment on `issue` matching `filename_or_id` to `output_path`."""
        base, auth = _credentials()
        found = _resolve_attachment(await _get_attachments(base, auth, issue), filename_or_id, issue)
        content_url = found.get("content")
        # A failure, not an empty file: a zero-byte artifact on disk reads exactly like one never uploaded.
        if not isinstance(content_url, str) or not content_url:
            raise TrackerError(
                f"attachment {_field(found, 'id') or '?'} on {issue} carries no content URL, so there is "
                "nothing to download; treat the read as failed rather than writing an empty file"
            )
        # Jira's own `content` URL, not a path built here: it 302s to media storage, which `binary=True`
        # is what allows this one call to follow.
        _, data = await request("GET", content_url, auth, binary=True)
        if not isinstance(data, bytes):
            raise TrackerError(f"the download of {filename_or_id!r} from {issue} returned no bytes to write")
        try:
            output_path.write_bytes(data)
        except OSError as exc:
            # Wrapped like every other failure in this verb: an unwritable destination is a failed read to
            # the caller, and a bare OSError crosses the seam as something no caller of a tracker verb handles.
            raise TrackerError(
                f"the download of {filename_or_id!r} from {issue} could not be written to {output_path}: {exc}"
            ) from None
        return {
            "issue": issue,
            "filename": _field(found, "filename"),
            "id": _field(found, "id"),
            "bytes": len(data),
            "path": str(output_path),
        }

    async def attachment_update(self, issue: str, path: Path) -> dict:
        """Replace every attachment on `issue` named `path.name` with `path`, verifying each step.

        Jira has no attachment replace: an upload under a name already on the issue adds a second
        attachment beside it, and the two are then told apart only by an id nobody above this seam holds.
        """
        base, auth = _credentials()
        # Every refusal made before the upload: a missing or unnameable source, or a namesake with no id
        # to delete it by, discovered after a delete would leave the issue with nothing at all.
        _checked_source(path)
        existing = [a for a in await _get_attachments(base, auth, issue) if a.get("filename") == path.name]
        superseded = []
        for found in existing:
            attachment_id = _field(found, "id")
            if not attachment_id:
                raise TrackerError(
                    f"an attachment named {path.name!r} on {issue} carries no id, so it cannot be deleted and "
                    "the upload would sit beside it; refusing rather than leaving two files with one name"
                )
            superseded.append(attachment_id)
        # Upload before delete is load-bearing: deleting first loses the artifact outright when the upload
        # then fails, where a failed delete only leaves two files — visible, recoverable, and reported.
        uploaded = await _upload(base, auth, issue, path)
        for attachment_id in superseded:
            await _delete_attachment(base, auth, issue, attachment_id)
        return {**uploaded, "replaced": len(superseded)}

    async def _children(self, issue: str, fields: dict) -> tuple[list[str], bool]:
        """`issue`'s children, and whether that list is one page short of all of them.

        Jira's `subtasks` field is sub-task-level only and comes back empty on every Epic whatever is
        parented beneath it, so it is trusted only for a `LEAF_TYPES` type. Everything else takes the
        same `parent = <key>` search `find-issues` serves, one page, with the bound reported. That split
        is only exhaustive because the execution model `skills/tracker/jira/ADAPTER.md` documents is flat:
        one tracking Epic with every executable Task and Bug directly under it.
        """
        if canonical_type(_field(fields.get("issuetype"), "name")) in LEAF_TYPES:
            return _keys(fields.get("subtasks"), "subtasks"), False
        # Scoped by `parent = <key>` alone: a key prefix survives a move between projects and Advanced
        # Roadmaps parents across them, so a project clause subtracts real children (Jira 200s no match).
        page = await self._search(parent=issue, limit=RESULT_CEILING)
        return [str(item["id"]) for item in page["issues"]], not page["is_last"]

    async def preflight(self) -> dict:
        """Prove the configured account, credential and project are all usable, reporting no secret value.

        Each of the three can be present and still be wrong — a credential can be revoked, a project key
        can name a board this account cannot see — so each is read rather than checked for presence. All
        three, because `skills/tracker/jira/ADAPTER.md`'s contract for this verb covers all three.
        """
        base, auth = _credentials()
        project = _project()
        account_id = await self._account(base, auth)
        key = await _project_key(base, auth, project)
        _link_types()
        return {"ok": True, "site": base, "account_id": account_id, "project": key}

    async def _account(self, base: str, auth: str) -> str:
        """The authenticated account's id, read from `myself` once per adapter instance."""
        # Per-instance, not a module global: `tracker.adapter()` builds a fresh adapter per call, so a
        # rotated credential expires this naturally. `myself` is the cheapest authenticated read Jira has.
        if self._account_id is None:
            _, item = await request("GET", f"{base}{API}/myself", auth)
            account_id = _field(item, "accountId")
            if not account_id:
                raise TrackerError(
                    f"read of {base}{API}/myself returned no account; the credential in "
                    f"{TOKEN_ENV} may be revoked or belong to another site"
                )
            self._account_id = account_id
        return self._account_id

    async def _taken_by(self, base: str, auth: str, fields: dict) -> list[str] | None:
        """The assignee in a read issue's `fields` unless it is this account, or None where that is not known."""
        # Jira sends null for nobody and leaves the field out where this account may not see it.
        if "assignee" not in fields:
            return None
        owner = fields["assignee"]
        if owner is None:
            return []
        account_id = _field(owner, "accountId")
        if account_id is None:
            return None
        key = hashlib.sha256(f"{base} {auth}".encode()).hexdigest()
        try:
            if key not in _ACCOUNT_IDS:
                _ACCOUNT_IDS[key] = await self._account(base, auth)
        except Exception:  # an issue that was read must not be lost because this account could not be
            return None
        return [] if account_id == _ACCOUNT_IDS[key] else [_field(owner, "displayName") or account_id]


async def request(
    method: str,
    url: str,
    auth: str,
    data: bytes | None = None,
    headers: dict[str, str] | None = None,
    *,
    transport: httpx2.AsyncBaseTransport | None = None,
    binary: bool = False,
) -> tuple[int, object]:
    """One authenticated REST call, returning `(status, parsed body or None)`.

    `transport` is the seam a test drives this mapping through without a network; production callers
    leave it None. `binary` serves the one call that fetches an attachment's bytes and changes two
    things together because that call needs both: the body comes back unparsed, and redirects are
    followed — an attachment's `content` URL answers a 302 to media storage, which is not `is_success`.
    """
    sent = {"Authorization": auth, "Accept": "application/json"}
    sent.update(headers or {})
    try:
        # Timeout on the client bounds every phase — connect, write, read, pool — not just the write; the
        # redirect is credential-safe because httpx2 drops `Authorization` once it leaves the origin.
        async with httpx2.AsyncClient(timeout=TIMEOUT_SECONDS, transport=transport, follow_redirects=binary) as client:
            # `content=`, never form-encoded: the multipart boundary is hand-built and must reach Jira
            # byte-for-byte.
            resp = await client.request(method, url, content=data, headers=sent)
            if not resp.is_success:
                hint = f"; {TOKEN_CAUSES}. {TOKEN_RESTART}" if resp.status_code == 401 else ""
                raise JiraStatusError(
                    f"HTTP {resp.status_code} from {method} {url}: {resp.text[:2000]}{hint}", resp.status_code
                )
            if binary:
                return resp.status_code, resp.content
            return resp.status_code, json.loads(resp.content) if resp.content else None
    # Ordered, not interchangeable: `TimeoutException` subclasses `RequestError`, so catching the family
    # first would rename every stall an unreachable host.
    except httpx2.TimeoutException as exc:
        raise TrackerError(f"{method} {url} timed out after {TIMEOUT_SECONDS}s") from exc
    except httpx2.RequestError as exc:
        raise TrackerError(f"could not reach {url}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise TrackerError(f"{method} {url} returned a 2xx response whose body is not JSON") from exc


async def _send_json(
    method: str,
    url: str,
    auth: str,
    payload: dict,
    *,
    expect: tuple[int, ...] = (204,),
) -> object:
    """One JSON-bodied call whose status is asserted, returning the parsed body (often None).

    `expect` is per call site rather than "any 2xx": Jira answers a write with either a 204 and no body
    or a 201 and an echo, and an unexpected status means the write did not land as the caller reports.
    """
    status, body = await request(method, url, auth, json.dumps(payload).encode(), {"Content-Type": "application/json"})
    if status not in expect:
        raise TrackerError(f"expected HTTP {'/'.join(str(x) for x in expect)} from {method} {url}, got {status}")
    return body


async def _read_fields(base: str, auth: str, issue: str, names: tuple[str, ...]) -> dict:
    """The named `fields` block of one issue, or a `TrackerError` naming the shape that came back."""
    return (await _read_issue(base, auth, issue, names))[1]


async def _read_issue(base: str, auth: str, issue: str, names: tuple[str, ...]) -> tuple[str | None, dict]:
    """One issue's own key as Jira gives it, None where the answer has none, and its named `fields` block."""
    _, item = await request("GET", f"{base}{API}/issue/{issue}?fields={','.join(names)}", auth)
    fields = item.get("fields") if isinstance(item, dict) else None
    if not isinstance(fields, dict):
        raise TrackerError(f"read of {issue} returned no fields block; got {_shape(item)}")
    return _str_field(item, "key"), fields


def _description(issue: str, fields: dict) -> dict:
    """The stored description as Jira keeps it; an empty one is a document without content."""
    # Jira gives null for an empty description and leaves the field out when this account cannot see it.
    if "description" in fields and fields["description"] is None:
        return {"type": "doc", "version": 1, "content": []}
    stored = fields.get("description")
    if not isinstance(stored, dict) or stored.get("type") != "doc" or not isinstance(stored.get("content"), list):
        raise TrackerError(f"the description of {issue} is not a document this adapter can add to: {_shape(stored)}")
    return stored


def _with_line(document: dict, line: str) -> dict | None:
    """`document` with `line` as its last paragraph, or None when a top-level paragraph reads the same already."""
    added = paragraphs.only_paragraph(adf.markdown_to_adf(line)["content"], line)
    if paragraphs.has(document["content"], added):
        return None
    return {**document, "content": [*document["content"], added]}


async def _thread(base: str, auth: str, key: str) -> tuple[list[dict], bool]:
    """Every comment of `key`, oldest first, and whether one may be missing.

    Oldest first, so that a comment posted between two pages lands on a later page. A short page alone does
    not end the read, since a server may cap a page below what was asked: Jira's `total` must agree, and
    where it is not sent the read goes on to a page with nothing new.
    """
    items: list[dict] = []
    seen: set[str] = set()
    start = most = 0
    shrunk = False
    for _ in range(THREAD_PAGES):
        url = f"{base}{API}/issue/{key}/comment?startAt={start}&maxResults={THREAD_PAGE}&orderBy=created"
        _, thread = await request("GET", url, auth)
        page, _ = _comments(key, thread)
        before = len(items)
        for comment in page:
            if comment["id"] not in seen:
                items.append(comment)
            if comment["id"]:
                seen.add(comment["id"])
        nothing_new = len(items) == before
        total = _count(thread, "total")
        if total is None:
            if nothing_new:
                # The same comments again for a later position: this server does not page, so more may exist.
                return items, bool(page)
        else:
            # A comment deleted between two pages moves the rest up, and the next page then skips one.
            shrunk = shrunk or total < most
            most = max(most, total)
            if nothing_new or (len(page) < THREAD_PAGE and len(items) >= total):
                return items, shrunk or len(items) < total
        start += len(page)
    return items, True


async def _upload(base: str, auth: str, issue: str, path: Path) -> dict:
    """One verified multipart upload of `path` to `issue`, and the evidence it landed."""
    filename = _checked_source(path)
    boundary = "----shipyard-" + secrets.token_hex(16)
    content_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    # One shared copy of the hand-built boundary: a second would be a second place to omit the refusal.
    payload = b"".join(
        [
            f"--{boundary}\r\n".encode(),
            f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'.encode(),
            f"Content-Type: {content_type}\r\n\r\n".encode(),
            path.read_bytes(),
            b"\r\n",
            f"--{boundary}--\r\n".encode(),
        ]
    )
    _, result = await request(
        "POST",
        f"{base}{API}/issue/{issue}/attachments",
        auth,
        payload,
        {
            "X-Atlassian-Token": "no-check",
            "Content-Type": f"multipart/form-data; boundary={boundary}",
        },
    )
    confirmed = _confirmation(result, filename)
    if confirmed is None:
        raise TrackerError(f"upload response did not confirm {filename!r} on {issue}; treat the attachment as failed")
    attachment_id = _field(confirmed, "id")
    if not attachment_id:
        raise TrackerError(
            f"upload of {filename!r} on {issue} came back without an attachment id; there is nothing "
            "to point at later, so treat the attachment as failed rather than reported"
        )
    return {
        "issue": issue,
        "filename": filename,
        "id": attachment_id,
        "size": confirmed.get("size"),
        "created": confirmed.get("created"),
    }


def _checked_source(path: Path) -> str:
    """`path.name`, refusing before any request the two things an upload cannot recover from."""
    # Checked, not escaped: refusing four characters is one comparison, escaping them correctly is a
    # multipart quoting implementation. CR and LF are both legal in a POSIX filename.
    if any(ch in path.name for ch in FORBIDDEN_IN_FILENAME):
        raise TrackerError(
            "attachment filename may not contain a quote, backslash, carriage return or newline: "
            "those would break the multipart header this upload builds by hand. Rename the file and retry"
        )
    if not path.is_file():
        raise TrackerError(f"attachment not found: {path}")
    return path.name


async def _get_attachments(base: str, auth: str, issue: str) -> list[dict]:
    """Every attachment currently on `issue`, or a failure naming the shape that came back."""
    found = (await _read_fields(base, auth, issue, ("attachment",))).get("attachment")
    # A failure, not an empty list: both callers read absence as an answer — "no attachment by that name"
    # for an issue that has one, or an unparseable field taken as proof a delete landed.
    if not isinstance(found, list) or not all(isinstance(a, dict) for a in found):
        raise TrackerError(
            f"read of {issue}'s attachments returned {_shape(found)}, not a list of attachments; the issue's "
            "attachments are unknown and must not be reported as none"
        )
    return found


def _resolve_attachment(attachments: list[dict], filename_or_id: str, issue: str) -> dict:
    """The one attachment `filename_or_id` names, by attachment id or by exact filename."""
    # Jira lets one issue carry several attachments with one name, so a filename is not a key and picking
    # either of two uploads of one transcript is arbitrary — hence the id in the same argument, tried first.
    by_id = [a for a in attachments if _field(a, "id") == filename_or_id]
    matches = by_id if len(by_id) == 1 else [a for a in attachments if a.get("filename") == filename_or_id]
    if len(matches) == 1:
        return matches[0]
    listing = ", ".join(
        f"id={_field(a, 'id')} filename={a.get('filename')!r} created={_field(a, 'created')}"
        for a in (matches or attachments)
    )
    media = " A comment's 📎 id is a media id, not an attachment id: match the comment's time to `created`." * (
        _MEDIA_ID.fullmatch(filename_or_id) is not None
    )
    raise TrackerError(
        f"{len(matches)} attachments on {issue} match {filename_or_id!r}; expected exactly one, so pass an "
        f"attachment id to name the one you mean.{media} Candidates: {listing or 'none'}"
    )


async def _delete_attachment(base: str, auth: str, issue: str, attachment_id: str) -> None:
    """Delete one attachment and prove it is gone by re-reading the issue's own attachment field."""
    status, _ = await request("DELETE", _attachment_url(base, attachment_id), auth)
    if status != 204:
        raise TrackerError(
            f"expected HTTP 204 deleting attachment {attachment_id} from {issue}, got {status}; treat the "
            "deletion as failed"
        )
    # The 204 only says Jira accepted the call; only this read says the file is off the issue.
    if any(_field(a, "id") == attachment_id for a in await _get_attachments(base, auth, issue)):
        raise TrackerError(
            f"attachment {attachment_id} is still on {issue} after the delete reported success; treat the "
            "deletion as failed rather than reported"
        )


def _attachment_url(base: str, attachment_id: str) -> str:
    """One attachment's own endpoint: attachments are addressed by id, not through their issue."""
    return f"{base}{API}/attachment/{attachment_id}"


def _summary(base: str, key: str, fields: dict) -> dict:
    """The keys `find-issues` reports per item, which `get-issue` also returns verbatim.

    Built once so the two verbs cannot drift into naming the same issue's keys differently, or into
    canonicalising one side and leaving the other native.
    """
    labels = fields.get("labels")
    # Refused, not filtered: filtering iterated a bare string into its characters, dropped an object
    # entry, and let a number raise a bare `TypeError`. Jira omits the field on an unlabelled issue.
    if labels is not None and (not isinstance(labels, list) or not all(isinstance(x, str) for x in labels)):
        raise TrackerError(
            f"{key} returned a labels field that is not a list of strings but {_shape(labels)}; refusing "
            "to report labels this read cannot parse, since a filtered list reads as the issue's real ones"
        )
    return {
        "id": key,
        "title": str(fields.get("summary") or ""),
        **status_fields(_field(fields.get("status"), "name")),
        "type": canonical_type(_field(fields.get("issuetype"), "name")),
        "parent": _field(fields.get("parent"), "key"),
        "labels": labels or [],
        "url": _browse(base, key),
    }


def _comments(issue: str, thread: object) -> tuple[list[dict], bool]:
    """One issue's comments plus whether the page left any out, in the order Jira returned them."""
    entries = thread.get("comments") if isinstance(thread, dict) else None
    if not isinstance(entries, list):
        raise TrackerError(f"comment read of {issue} returned no comments list; got {_shape(thread)}")
    items: list[dict] = []
    for index, entry in enumerate(entries):
        # Raised, not skipped: a dropped comment left the thread short while `total` and `startAt` still
        # agreed the page was complete.
        if not isinstance(entry, dict):
            raise TrackerError(
                f"comment {index} of {issue} is not a comment object but {_shape(entry)}, so the thread "
                "cannot be read whole; it must not come back one comment short of what the page reports"
            )
        created, updated = _field(entry, "created"), _field(entry, "updated")
        items.append(
            {
                "id": _field(entry, "id") or "",
                "author": _author(entry.get("author"), issue, index),
                "created": created or "",
                "edited": created != updated if created and updated else None,
                "body": adf.adf_to_markdown(entry.get("body")),
            }
        )
    # Jira does not always send `total`, so the fallback signal is a page that came back full — reported
    # as possibly truncated rather than assumed complete.
    total = _count(thread, "total")
    if total is not None:
        return items, (_count(thread, "startAt") or 0) + len(entries) < total
    return items, len(entries) >= COMMENT_PAGE


def _count(page: object, key: str) -> int | None:
    """One of a page's own counters, or None where Jira did not send a number."""
    value = page.get(key) if isinstance(page, dict) else None
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _author(author: object, issue: str, index: int) -> str:
    """One comment author's display name, refusing a shape this adapter cannot read."""
    # Jira omits the author of a deleted account, so absent stays honestly empty — as in github's `_login`.
    if author is None:
        return ""
    # Refused here rather than by tightening `_field`, whose tolerance every other caller needs for a
    # legitimately absent nested object: under it a string-shaped author read back as `""`.
    if not isinstance(author, dict):
        raise TrackerError(
            f"comment {index} of {issue} has an author that is not an author object but {_shape(author)}, "
            "so this thread cannot be read; an unreadable author must not report as an absent one"
        )
    return _field(author, "displayName") or ""


def _linked(links: object, side: str, field: str, *, strict: bool = True, link_type: str = BLOCKS) -> list[str]:
    """The issues linked by `link_type` (default `Blocks`) sitting on one absolute side of a read issue's links.

    A read carries only the *counterpart* of each link, under the field naming that counterpart's
    absolute role — the same roles the write posts, not roles relative to the issue being read. So on a
    read of X, a counterpart under `inwardIssue` blocks X and one under `outwardIssue` is blocked by X.

    An absent field means no links; a field present but not a list is a failure, since `dependencies` is
    what a caller reads to decide whether an issue is blocked and a shape this cannot parse must not come
    back as "nothing is blocking it". `strict=False` keeps every field-level answer and downgrades only
    the per-entry raises to a skip, for a write's post-write verification.
    """
    return [
        key
        for type_name, entry_side, key in _link_entries(links, field, strict=strict)
        if type_name.lower() == link_type.lower() and entry_side == side
    ]


def _blocking_link_ids(links: object, blocker: str, field: str) -> list[str]:
    """The id of each `Blocks` link in which `blocker` blocks the issue that `links` were read on.

    Any entry that cannot be read raises, also one that names its blocker by id alone: it could be the link, and a
    caller deletes what this returns or reports that there is nothing to delete.
    """
    _link_entries(links, field, strict=True)
    found = []
    for index, link in enumerate(links if isinstance(links, list) else []):
        if str(_str_field(link.get("type"), "name")).lower() != BLOCKS.lower() or link.get(BLOCKER_SIDE) is None:
            continue
        key, link_id = _str_field(link[BLOCKER_SIDE], "key"), _str_field(link, "id")
        if not key or not link_id:
            raise TrackerError(
                f"entry {index} of the {field} field is a {BLOCKS} link without its own id or its blocker's key, so "
                "whether it is the one to remove is unknown; check and fix by hand"
            )
        if key.upper() == blocker.strip().upper():
            found.append(link_id)
    return found


def _links(links: object, field: str) -> dict[str, list[dict]]:
    """Every non-`Blocks` link on a read issue, grouped under its `add-link` kind or else its Jira type name.

    Each entry reads relative to the issue read: `to` is "this issue <kind> `issue`", `from` is
    "`issue` <kind> this issue". Parsed as strictly as `dependencies`.
    """
    kinds = {name.lower(): kind for kind, name in _link_types().items()}
    grouped: dict[str, list[dict]] = {}
    for type_name, side, key in _link_entries(links, field, strict=True):
        if type_name.lower() == BLOCKS.lower():
            continue
        direction = "to" if side == BLOCKED_SIDE else "from"
        grouped.setdefault(kinds.get(type_name.lower(), type_name), []).append({"issue": key, "direction": direction})
    return grouped


def _link_entries(links: object, field: str, *, strict: bool) -> list[tuple[str, str, str]]:
    """`(type name, side, counterpart key)` for every readable link in an `issuelinks` field.

    A link entry, type, or counterpart this cannot read raises under `strict`, since a short list reads
    as an issue with fewer relations; `strict=False` skips such an entry instead.
    """
    if links is None:
        return []
    if not isinstance(links, list):
        raise TrackerError(
            f"the {field} field read back as {_shape(links)}, not a list of links, so the relations on "
            "this issue are unknown and it must not be reported as having none"
        )
    found = []
    for index, link in enumerate(links):
        if not isinstance(link, dict):
            if not strict:
                continue
            raise TrackerError(
                f"entry {index} of the {field} field is not a link object but {_shape(link)}, so the "
                "relations on this issue are unknown and it must not be reported as having none"
            )
        # Jira's REST v3 spec marks `type` required on an `IssueLink` without guaranteeing a `name` inside
        # it, so "no name to compare" is a distinct answer from "compared, and it is some other type".
        type_name = _str_field(link.get("type"), "name")
        if type_name is None:
            if not strict:
                continue
            raise TrackerError(
                f"entry {index} of the {field} field has an unreadable link type ({_shape(link.get('type'))}), "
                "so which relation it records is unknown and it must not be reported as unrelated"
            )
        # Which side is which is worth re-deriving rather than assuming, since getting it backwards is
        # silent and inverts every dependency: a link posted as "BLOCKER blocks BLOCKED" reads back on
        # BLOCKED with BLOCKER under `inwardIssue`.
        for side in (BLOCKER_SIDE, BLOCKED_SIDE):
            counterpart = link.get(side)
            if counterpart is None:
                continue  # this direction does not apply to this link, which is not a fault
            # Spec v3 documents `key` here as "Required if `id` isn't provided", so a counterpart carrying
            # neither is drift, and neither relation list has a truncation channel to signal a dropped link.
            key = _str_field(counterpart, "key")
            if key:
                found.append((type_name, side, key))
                continue
            if _str_field(counterpart, "id"):
                continue  # spec-legal and addressable, just not by the key a caller reads
            if not strict:
                continue
            raise TrackerError(
                f"entry {index} of the {field} field has a {side} that names no issue "
                f"({_shape(counterpart)}), so a {type_name} link on this issue cannot be read and it must not "
                "be reported as absent"
            )
    return found


def _link_types() -> dict[str, str]:
    """Each `add-link` kind's Jira link type: `LINK_TYPES` with `tracker_config.link_types` merged over it.

    A malformed override fails rather than falling back to a default, which would record a different relation.
    """
    try:
        # The resolved tree, because `config.get` flattens a dict into leaf keys.
        tracker_config = config.resolve()[0].get("tracker_config") or {}
    except config.ConfigError as exc:
        raise TrackerError(f"tracker_config.link_types could not be resolved: {exc}") from exc
    overrides = tracker_config.get("link_types") if isinstance(tracker_config, dict) else None
    if overrides is None:
        return dict(LINK_TYPES)
    if not isinstance(overrides, dict):
        raise TrackerError(
            f"tracker_config.link_types must be an object mapping kind to link type, got {_shape(overrides)}"
        )
    for kind, name in overrides.items():
        if kind == "blocks":
            raise TrackerError(
                "tracker_config.link_types.blocks is not a kind: blocking is add-dependency, which always "
                f"uses {BLOCKS}. Remove the key"
            )
        if kind not in LINK_KINDS:
            raise TrackerError(
                f"tracker_config.link_types.{kind} names no link kind; the kinds are {', '.join(LINK_KINDS)}"
            )
        if not isinstance(name, str) or not name.strip():
            raise TrackerError(f"tracker_config.link_types.{kind} must be a non-empty string naming a Jira link type")
    merged = {**LINK_TYPES, **{kind: name.strip() for kind, name in overrides.items()}}
    lowered = [name.lower() for name in merged.values()]
    if BLOCKS.lower() in lowered or len(set(lowered)) != len(lowered):
        raise TrackerError(
            f"tracker_config.link_types must give each kind its own link type other than {BLOCKS}; resolved to {merged}"
        )
    return merged


def _type_names(listing: object) -> list[str]:
    """The link type names a `GET /issueLinkType` response lists, or a failure naming its shape."""
    types = listing.get("issueLinkTypes") if isinstance(listing, dict) else None
    if not isinstance(types, list):
        raise TrackerError(f"listing the site's link types returned {_shape(listing)}, not issueLinkTypes")
    names = [_str_field(entry, "name") for entry in types]
    if None in names:
        raise TrackerError("listing the site's link types returned an entry with no readable name")
    return [name for name in names if name]


def _keys(value: object, field: str) -> list[str]:
    """Every issue key in a list-of-issues field. An entry carrying none fails the read.

    Absent is empty — Jira omits a relation field an issue has none of — but a field, or an entry, this
    cannot parse raises: a short or unparseable child list reads as a bare, undecomposed issue, and
    `children_truncated` has no way to signal that a real child went missing from it.
    """
    if value is None:
        return []
    if not isinstance(value, list):
        raise TrackerError(
            f"the {field} field read back as {_shape(value)}, not a list of issues, so the related "
            "issues on this issue are unknown and it must not be reported as having none"
        )
    keys: list[str] = []
    for index, entry in enumerate(value):
        key = _str_field(entry, "key")
        if not key:
            raise TrackerError(
                f"entry {index} of the {field} field carries no issue key, only {_shape(entry)}, so this "
                "list cannot be read whole; it must not come back one issue short of what Jira returned"
            )
        keys.append(key)
    return keys


def _field(value: object, key: str) -> str | None:
    """One string member of a nested object, or None when the object or the member is absent.

    Every relational Jira field is a nested object whose presence is optional (`parent` is missing
    rather than null on an orphan), so reaching into one is a guard, not an index.
    """
    if not isinstance(value, dict):
        return None
    member = value.get(key)
    return str(member) if member else None


def _str_field(value: object, key: str) -> str | None:
    """One member of a nested object that must really be a non-empty string, or None.

    `_field`'s coercion is right where a member is only displayed (`str()` on a Jira `id` arriving as a
    number is the id) and wrong where one is *acted on*: under it `{"key": {"a": 1}}` put the string
    `"{'a': 1}"` into `dependencies` as an issue key, and any truthy `id` shape silently dropped a real
    `Blocks` link. Jira's REST v3 spec types both as strings, so anything else reads here as absent.
    """
    if not isinstance(value, dict):
        return None
    member = value.get(key)
    return member if isinstance(member, str) and member else None


def _jql(value: str) -> str:
    """One JQL string literal, escaped so a value cannot terminate its own clause."""
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _browse(base: str, issue: str) -> str:
    """The human-facing URL for an issue — what a caller pastes into a PR or a comment."""
    return f"{base}/browse/{issue}"


def _comment_url(base: str, issue: str, comment_id: str) -> str:
    """The deep link to one comment of an issue."""
    return f"{_browse(base, issue)}?focusedCommentId={comment_id}"


def _with_urls(base: str, issue: str, comments: list[dict]) -> list[dict]:
    return [{**c, "url": _comment_url(base, issue, c["id"]) if c["id"] else ""} for c in comments]


def _shape(value: object) -> str:
    """A response's shape for a failure message: its keys or its type, never its content."""
    if isinstance(value, dict):
        return f"an object with keys {sorted(str(k) for k in value)}"
    return type(value).__name__


def _project() -> str:
    """The configured project key, which creation and search cannot be scoped without."""
    project = _identifier("tracker_config.project")
    if not project:
        raise TrackerError("tracker_config.project is unset; set it in .shipyard/config.json, e.g. the board's key")
    return project


async def _project_key(base: str, auth: str, project: str) -> str:
    """The configured project's own key, read back from Jira, or a failure naming the configured value.

    Nothing else here notices a wrong project key: Jira answers a JQL search naming a project that does
    not exist, or that this account cannot see, with zero issues rather than an error, so a mistyped key
    reads as an empty board and only surfaces much later, as a 400 inside a create. Reading the project
    404s loudly instead, which is what makes `skills/tracker/jira/ADAPTER.md`'s preflight contract — one
    failure naming which configured value is wrong — true of the project as well as of the credential.
    """
    try:
        _, item = await request("GET", f"{base}{API}/project/{quote(project, safe='')}", auth)
    except JiraStatusError as exc:
        # Only a 404 is rewritten into a verdict about the key: relabelling every `TrackerError` blamed the
        # configuration for a timeout, a revoked credential or a 500.
        if exc.status != NOT_FOUND:
            raise
        raise TrackerError(
            f"tracker_config.project is set to {project!r}, which this account could not read: {exc} "
            "Check the key against the projects this account can see; a wrong key is invisible to every "
            "search, which answers zero issues rather than failing"
        ) from exc
    key = _field(item, "key") or ""
    # Compared, not merely fetched: this endpoint also resolves a project by numeric id, so a response
    # arriving under a different key is not the project the configuration names.
    if key.strip() != project.strip():
        raise TrackerError(
            f"reading tracker_config.project {project!r} came back as project {key or 'nothing'!r}, so the "
            "configured value does not name that project's key; treat the configuration as wrong"
        )
    return key


def _credentials() -> tuple[str, str]:
    """Base URL and the `Authorization` header value: config identifiers plus the env-held secret.

    A site carrying userinfo is rejected, so this module's promise that no credential reaches a URL holds
    for the configured value too and not only for the env-held token.
    """
    email = _identifier("tracker_config.email")
    site = _identifier("tracker_config.site")
    token = os.environ.get(TOKEN_ENV)
    if not email:
        raise TrackerError("tracker_config.email is unset; set it in .shipyard/config.json")
    if not site:
        raise TrackerError("tracker_config.site is unset; set it in .shipyard/config.json, e.g. yourorg.atlassian.net")
    if not token:
        raise TrackerError(
            f"{TOKEN_ENV} is unset in the environment; it is a secret and never lives in a config file. {TOKEN_RESTART}"
        )
    base = (site if site.startswith("http") else f"https://{site}").rstrip("/")
    if "@" in base.partition("://")[2].partition("/")[0]:
        raise TrackerError(
            "tracker_config.site must be a bare host such as yourorg.atlassian.net, with no "
            "user:password@ part: an embedded credential would ride in every request URL, in the "
            "browse links this returns and in any failure message quoting them"
        )
    return base, "Basic " + base64.b64encode(f"{email}:{token}".encode()).decode()


def _identifier(key: str) -> str:
    """One non-secret config identifier, as a string, empty when absent."""
    try:
        value = config.get(key, default="")
    except config.ConfigError as exc:
        raise TrackerError(f"{key} could not be resolved: {exc}") from exc
    return str(value or "")


def _confirmation(result: object, filename: str) -> dict | None:
    """The uploaded attachment Jira echoes back for `filename`, or None when it confirmed nothing."""
    if not isinstance(result, list):
        return None
    return next((x for x in result if isinstance(x, dict) and x.get("filename") == filename), None)
