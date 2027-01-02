"""Offline tests for the Jira adapter and its in-process rich-text conversion: no network, no
real credential.

The fake token is planted in the environment the same way the real one lives there, and the
`Authorization` header is the single surface it is allowed to appear on. The transport tests go
through a real `httpx2.MockTransport` rather than a stub of `request`, so the adapter's own
exception mapping and its own timeout are what get exercised.
"""

from __future__ import annotations

import base64
from functools import partial
import importlib.util
import json
from pathlib import Path
import random
import re
import subprocess
from typing import Any

import httpx2
from marklas.md.renderer import block as renderer
import pytest

from sy_tools import config, records, report_ledger, server
from sy_tools.server import _AGENT_DETAIL_CLOSE, _AGENT_DETAIL_OPEN, ToolError, _agent_half, _validate_body_size
from sy_tools.tests.test_records import BAIL, HOSTILE, SPEC
from sy_tools.tests.test_records import BAIL_ID as SAVED_BAIL_ID
from sy_tools.tests.test_report_ledger import FIRST
from sy_tools.tests.test_server import (
    BAIL_AGENT,
    BAIL_HUMAN,
    BAIL_ID,
    BAIL_RECORD,
    HTML_LINES,
    KEPT_LINES,
    LOSSY_LINES,
    PLAN_AGENT,
    PLAN_AGENT_READ_BACK,
    PLAN_HUMAN,
    PLAN_HUMAN_READ_BACK,
    SHIP_PLAN_AGENT,
    SHIP_PLAN_HUMAN,
    SUPERSEDED_READ_BACK,
    bail_record,
    check_two_uploads_of_one_filename,
    resolves_bail_lines,
    written_half,
)
from sy_tools.tracker import TIMEOUT_SECONDS, TrackerError
from sy_tools.tracker.jira import adapter, adf

FAKE_TOKEN = "ATATT3xFfGF0-fake-adapter-fixture-6b21d0e9a7c4"
FAKE_EMAIL = "shipyard-bot@example.com"
FAKE_SITE = "example.atlassian.net"
FAKE_PROJECT = "PROJ"
BASE = f"https://{FAKE_SITE}/rest/api/3"
MYSELF = f"{BASE}/myself"
ARTIFACT_NAME = "PROJ-1-ship-transcript.txt"
ARTIFACT_BYTES = b"transcript body\n"

COLUMNS = {
    "columns.backlog": "Created",
    "columns.ready": "Ready for Build",
    "columns.in_progress": "In Progress",
    "columns.in_review": "In Review",
    "columns.done": "Closed",
}
"""Column names that differ from the canonical tokens, so a test cannot pass by echoing the token."""


@pytest.fixture(scope="module")
def anyio_backend() -> str:
    """asyncio only: that is the loop the MCP server runs the adapter on."""
    return "asyncio"


@pytest.fixture(autouse=True)
def _no_account_kept_from_another_test() -> None:
    """Forget who this account is, which the adapter keeps for the life of the process."""
    adapter._ACCOUNT_IDS.clear()


@pytest.fixture
def credentials(monkeypatch) -> None:
    """Resolved identifiers and the planted credential, exactly where each really lives."""
    values = {
        "tracker_config.email": FAKE_EMAIL,
        "tracker_config.site": FAKE_SITE,
        "tracker_config.project": FAKE_PROJECT,
        **COLUMNS,
    }
    monkeypatch.setattr(adapter.config, "get", lambda path, *, default=None: values.get(path, default))
    _link_config(monkeypatch, None)
    monkeypatch.setenv(adapter.TOKEN_ENV, FAKE_TOKEN)


def _link_config(monkeypatch, link_types: object) -> None:
    """Resolve `tracker_config.link_types` to `link_types`, or leave it unset when None."""
    tracker_config = {} if link_types is None else {"link_types": link_types}
    monkeypatch.setattr(adapter.config, "resolve", lambda: ({"tracker_config": tracker_config}, {}))


@pytest.fixture
def artifact(tmp_path) -> Path:
    path = tmp_path / ARTIFACT_NAME
    path.write_bytes(ARTIFACT_BYTES)
    return path


def _transport(monkeypatch, *responses: object) -> list[dict]:
    """Replace the module's request helper with a recorder answering `responses` in order.

    One response answers every call; several are handed out in order and the last one repeats, which is
    what the read-write-verify verbs need. A `(status, body)` pair sets the status too, since Jira answers
    most writes 204 with no body. An exception is raised rather than returned: `request` maps a non-2xx, a
    stall and an unreachable host alike onto `TrackerError`, so a verb whose safety depends on *which* call
    failed can only be exercised by failing one. `binary` is recorded because it is the one flag that
    changes how the transport reads a response.
    """
    calls: list[dict] = []
    queue = list(responses) or [None]

    async def fake_request(method, url, auth, data=None, headers=None, *, transport=None, binary=False):
        calls.append(
            {
                "method": method,
                "url": url,
                "auth": auth,
                "data": data,
                "headers": headers or {},
                "binary": binary,
            }
        )
        answer = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(answer, BaseException):
            raise answer
        return answer if isinstance(answer, tuple) else (200, answer)

    monkeypatch.setattr(adapter, "request", fake_request)
    return calls


def _routed(monkeypatch, *matched: tuple[str, object]) -> list[dict]:
    """Like `_transport`, but answering each call by the first URL fragment that matches it, in order.

    For a test about a call the adapter should have made: under a positional queue, skipping one call hands
    the next its predecessor's response and the verb fails on a shape mismatch rather than on the assertion.
    """
    calls: list[dict] = []

    async def fake_request(method, url, auth, data=None, headers=None, *, transport=None, binary=False):
        calls.append(
            {
                "method": method,
                "url": url,
                "auth": auth,
                "data": data,
                "headers": headers or {},
                "binary": binary,
            }
        )
        for fragment, answer in matched:
            if fragment in url:
                return (200, answer)
        raise AssertionError(f"no canned response for {method} {url}")

    monkeypatch.setattr(adapter, "request", fake_request)
    return calls


def _attachment(attachment_id: str = "10501", filename: str = ARTIFACT_NAME, content: str | None = None) -> dict:
    """One attachment as Jira's `attachment` field reports it, trimmed to the keys the adapter reads."""
    return {
        "id": attachment_id,
        "filename": filename,
        "created": "2026-07-30T00:00:00.000+0000",
        "size": len(ARTIFACT_BYTES),
        "content": f"{BASE}/attachment/content/{attachment_id}" if content is None else content,
    }


def _attachments(*entries: dict) -> dict:
    """A `GET /issue/{key}?fields=attachment` response carrying exactly `entries`."""
    return {"fields": {"attachment": list(entries)}}


def _sent(call: dict) -> dict:
    """The JSON body a recorded call actually put on the wire."""
    assert call["headers"].get("Content-Type") == "application/json", f"a JSON write needs the header: {call}"
    return json.loads(call["data"])


@pytest.mark.anyio
async def test_attach_artifact_posts_a_verified_multipart_upload(credentials, artifact, monkeypatch, capsys):
    echoed = [{"id": "10501", "filename": artifact.name, "size": 16, "created": "2026-07-30T00:00:00.000+0000"}]
    calls = _transport(monkeypatch, echoed)

    evidence = await adapter.JiraAdapter().attach_artifact("PROJ-1", artifact)

    assert len(calls) == 1, f"one upload call expected, got {calls}"
    call = calls[0]
    assert call["method"] == "POST"
    assert call["url"] == f"https://{FAKE_SITE}/rest/api/3/issue/PROJ-1/attachments", call["url"]
    assert call["headers"]["X-Atlassian-Token"] == "no-check", "Jira rejects the upload without the XSRF opt-out"
    content_type = call["headers"]["Content-Type"]
    boundary = content_type.partition("boundary=")[2]
    assert content_type.startswith("multipart/form-data; boundary=") and boundary, content_type
    body = call["data"]
    assert body.startswith(f"--{boundary}\r\n".encode()), body[:80]
    assert f'filename="{artifact.name}"'.encode() in body
    assert b"\r\n\r\ntranscript body\n\r\n" in body, "the file bytes must follow the blank line verbatim"
    assert body.endswith(f"--{boundary}--\r\n".encode()), body[-80:]
    assert evidence == {
        "issue": "PROJ-1",
        "filename": artifact.name,
        "id": "10501",
        "size": 16,
        "created": "2026-07-30T00:00:00.000+0000",
    }
    assert capsys.readouterr().out == "", "nothing in the adapter may write to stdout: it carries JSON-RPC frames"


@pytest.mark.anyio
async def test_a_response_that_does_not_confirm_the_filename_fails(credentials, artifact, monkeypatch):
    _transport(monkeypatch, [{"id": "9", "filename": "something-else.txt"}])
    with pytest.raises(TrackerError, match="did not confirm"):
        await adapter.JiraAdapter().attach_artifact("PROJ-1", artifact)


@pytest.mark.anyio
async def test_a_confirmation_without_an_id_is_not_reported_as_attached(credentials, artifact, monkeypatch):
    """An id-less echo leaves nothing to link to later, so it is a failed upload, not an empty id."""
    _transport(monkeypatch, [{"filename": artifact.name, "size": 16}])
    with pytest.raises(TrackerError, match="without an attachment id"):
        await adapter.JiraAdapter().attach_artifact("PROJ-1", artifact)


@pytest.mark.anyio
@pytest.mark.parametrize(
    "name",
    ['quote".txt', "carriage\rreturn.txt", "new\nline.txt", "back\\slash.txt"],
    ids=["quote", "cr", "lf", "backslash"],
)
async def test_a_filename_that_could_forge_multipart_headers_is_refused(credentials, monkeypatch, tmp_path, name):
    """The multipart header is hand-built, so these four characters are header injection, not names.

    All four are legal in a POSIX filename: a quote closes `filename="..."` early, a backslash escapes into
    the quoted string, and a CR or LF starts a header line — or a whole extra part — nobody asked to send.
    """
    hostile = tmp_path / name
    hostile.write_bytes(b"payload")
    calls = _transport(monkeypatch, [{"id": "1", "filename": name}])

    with pytest.raises(TrackerError, match="quote, backslash, carriage return or newline"):
        await adapter.JiraAdapter().attach_artifact("PROJ-1", hostile)
    assert calls == [], "the name must be refused before anything is put on the wire"


@pytest.mark.anyio
async def test_the_credential_appears_only_in_the_authorization_header(credentials, artifact, monkeypatch, capsys):
    calls = _transport(monkeypatch, [{"id": "10501", "filename": artifact.name}])
    evidence = await adapter.JiraAdapter().attach_artifact("PROJ-1", artifact)
    call = calls[0]

    assert FAKE_TOKEN not in json.dumps(evidence), "the returned evidence must never carry the credential"
    argv_shaped = [call["method"], call["url"], *(f"{k}: {v}" for k, v in call["headers"].items())]
    assert not any(FAKE_TOKEN in part for part in argv_shaped), "the credential must never be argv-visible"
    assert FAKE_TOKEN.encode() not in call["data"], "the credential must never ride in the request body"
    assert capsys.readouterr().out == "", "the credential must never reach stdout"

    assert call["auth"].startswith("Basic "), call["auth"]
    decoded = base64.b64decode(call["auth"].removeprefix("Basic ")).decode()
    assert decoded == f"{FAKE_EMAIL}:{FAKE_TOKEN}", "the header is the one legitimate carrier"

    _transport(monkeypatch, [{"id": "9", "filename": "other.txt"}])
    with pytest.raises(TrackerError) as failure:
        await adapter.JiraAdapter().attach_artifact("PROJ-1", artifact)
    assert FAKE_TOKEN not in str(failure.value), "a failure message must not leak the credential either"


@pytest.mark.anyio
@pytest.mark.parametrize(
    "raised",
    # both families: `TimeoutException` subclasses `RequestError`, so a mapping that caught the family
    # first would still pass a timeout-only test
    [
        httpx2.ReadTimeout("timed out reading the response"),
        httpx2.ConnectError("connection refused"),
    ],
    ids=["read-stall", "connect-stall"],
)
async def test_a_stalled_call_is_bounded_and_becomes_a_tracker_error(raised):
    """No REST call may hang unbounded, and no transport failure may escape as an httpx2 exception."""
    bounds: list[dict] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        # read off the request the client actually handed the transport, never off the constant
        bounds.append(dict(request.extensions["timeout"]))
        raise raised

    with pytest.raises(TrackerError) as failure:
        await adapter.request("GET", MYSELF, "Basic x", transport=httpx2.MockTransport(handler))

    expected = {"connect": TIMEOUT_SECONDS, "read": TIMEOUT_SECONDS, "write": TIMEOUT_SECONDS, "pool": TIMEOUT_SECONDS}
    assert bounds == [expected], f"every phase of the call must be bounded, got {bounds}"
    assert FAKE_SITE in str(failure.value), "the failure must name the call that stalled"


@pytest.mark.anyio
async def test_a_non_json_2xx_body_becomes_a_tracker_error():
    """A proxy or SSO wall can answer 200 with HTML; that must map, not escape as a JSONDecodeError."""

    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(200, content=b"<html>sign in</html>")

    with pytest.raises(TrackerError, match="not JSON"):
        await adapter.request("GET", MYSELF, "Basic x", transport=httpx2.MockTransport(handler))


@pytest.mark.anyio
async def test_a_rejected_call_becomes_a_tracker_error_naming_the_status():
    """A non-2xx is a failure, reported with its status and Jira's own detail — and no credential."""

    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(403, json={"errorMessages": ["You do not have permission to attach files"]})

    auth = "Basic " + base64.b64encode(f"{FAKE_EMAIL}:{FAKE_TOKEN}".encode()).decode()
    with pytest.raises(TrackerError) as failure:
        await adapter.request("POST", MYSELF, auth, b"body", transport=httpx2.MockTransport(handler))

    message = str(failure.value)
    assert "HTTP 403" in message, message
    assert "You do not have permission" in message, "Jira's own detail is what makes the failure actionable"
    assert FAKE_TOKEN not in message, "a rejection message must not leak the credential it was rejected with"
    assert "restart Claude Code" not in message, "only a 401 is about the held token"


@pytest.mark.anyio
async def test_a_401_says_the_server_holds_the_token_it_started_with():
    """A token exported after start never reaches the server, so a 401 must name the restart, not a reconnect."""

    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(401, json={"errorMessages": ["Unauthorized"]})

    auth = "Basic " + base64.b64encode(f"{FAKE_EMAIL}:{FAKE_TOKEN}".encode()).decode()
    with pytest.raises(TrackerError) as failure:
        await adapter.request("GET", MYSELF, auth, transport=httpx2.MockTransport(handler))

    message = str(failure.value)
    assert "restart Claude Code" in message, message
    assert "tracker_config.email" in message, f"a wrong email is the other cause of a 401: {message}"
    assert FAKE_TOKEN not in message, "the hint must never echo the credential"


def test_a_jira_body_of_30000_characters_writes_and_one_more_is_refused_whole():
    """Jira refused a plan a few hundred characters under its stated 32,767, so the refusal sits at 30,000."""
    assert adapter.JiraAdapter.body_limit == 30_000, "the limit ADAPTER.md states"
    _validate_body_size("x" * 30_000, adapter.JiraAdapter.body_limit)
    with pytest.raises(ToolError, match="this body is 30001 characters and the limit is 30000"):
        _validate_body_size("x" * 30_001, adapter.JiraAdapter.body_limit)


@pytest.mark.anyio
async def test_missing_inputs_name_what_is_missing(credentials, artifact, monkeypatch):
    _transport(monkeypatch, [{"id": "1", "filename": artifact.name}])
    monkeypatch.delenv(adapter.TOKEN_ENV)
    with pytest.raises(TrackerError) as missing_token:
        await adapter.JiraAdapter().attach_artifact("PROJ-1", artifact)
    assert adapter.TOKEN_ENV in str(missing_token.value)
    assert "config" in str(missing_token.value), "the message must say where the secret does not belong"
    assert "restart Claude Code" in str(missing_token.value), "a token exported after start needs a restart"
    assert "revoked" not in str(missing_token.value), "an unset token has no revoked or wrong-email cause"

    monkeypatch.setenv(adapter.TOKEN_ENV, FAKE_TOKEN)
    monkeypatch.setattr(adapter.config, "get", lambda path, *, default=None: default)
    with pytest.raises(TrackerError, match=r"tracker_config\.email"):
        await adapter.JiraAdapter().preflight()


@pytest.mark.anyio
@pytest.mark.parametrize(
    "site",
    [f"someone:s3cret@{FAKE_SITE}", f"https://someone:s3cret@{FAKE_SITE}"],
    ids=["bare", "with-scheme"],
)
async def test_a_site_carrying_userinfo_is_refused_without_echoing_it(monkeypatch, artifact, site):
    """A `user:pass@host` site would ride in every request URL, every browse link and every failure.

    Refused where the site is first turned into a base URL, so no verb can build one at all.
    """
    values = {"tracker_config.email": FAKE_EMAIL, "tracker_config.site": site, "tracker_config.project": FAKE_PROJECT}
    monkeypatch.setattr(adapter.config, "get", lambda path, *, default=None: values.get(path, default))
    monkeypatch.setenv(adapter.TOKEN_ENV, FAKE_TOKEN)
    calls = _transport(monkeypatch, MYSELF_BODY)

    with pytest.raises(TrackerError) as failure:
        await adapter.JiraAdapter().preflight()

    message = str(failure.value)
    assert "user:password@" in message, f"the failure must say what is wrong with the site: {message}"
    assert "s3cret" not in message, "the rejection must not repeat the credential embedded in the site"
    assert calls == [], "a site that cannot be trusted in a URL must fail before any call is made"


# ---- the canonical verbs -------------------------------------------------------------------------
#
# The response fixtures below are the shapes the real API returns, measured against a live instance and
# trimmed to the fields the adapter reads. Shapes are all the measurement covers: which end of a link
# carries which role is a separate claim, asserted per test rather than vouched for by this banner.

ADF_BODY = {
    "type": "doc",
    "version": 1,
    "content": [{"type": "paragraph", "content": [{"type": "text", "text": "Body line."}]}],
}

ISSUE: dict[str, Any] = {
    "id": "10001",
    "key": "PROJ-7",
    "fields": {
        "summary": "Ship the thing",
        "description": ADF_BODY,
        "status": {"name": "In Review"},
        "issuetype": {"name": "Task"},
        "parent": {"key": "PROJ-1", "fields": {"summary": "The epic"}},
        # `subtasks` carries only genuine Sub-tasks of a Task; an Epic's children never appear here
        "subtasks": [{"key": "PROJ-8"}, {"key": "PROJ-9"}],
        # a counterpart under `inwardIssue` blocks this issue, one under `outwardIssue` is an issue this
        # issue blocks, so PROJ-6 is upstream of PROJ-7 here and PROJ-5 is downstream of it
        "issuelinks": [
            {"type": {"name": "Blocks"}, "outwardIssue": {"key": "PROJ-5"}},
            {"type": {"name": "Blocks"}, "inwardIssue": {"key": "PROJ-6"}},
            {"type": {"name": "Relates"}, "outwardIssue": {"key": "PROJ-4"}},
        ],
        "labels": ["decomposed", "shipyard"],
        "assignee": None,
    },
}
"""One issue as `GET /issue/{id}?fields=...` returns it: its blocker is `PROJ-6`, and it blocks `PROJ-5`."""

THREAD: dict[str, Any] = {
    "comments": [
        {
            "id": "20001",
            "author": {"displayName": "Ship Bot"},
            "created": "2026-07-30T00:00:00.000+0000",
            "body": ADF_BODY,
        }
    ],
    "maxResults": 50,
    "startAt": 0,
    "total": 1,
}

SEARCH_PAGE = {
    "isLast": False,
    "nextPageToken": "eyJzdGFydEF0Ijo1MH0",
    "issues": [
        {
            "id": "10001",
            "key": "PROJ-7",
            "fields": {k: ISSUE["fields"][k] for k in ("summary", "status", "issuetype", "parent", "labels")},
        }
    ],
}
"""A `POST /search/jql` page: no `total` and no `startAt` exist on this endpoint, so nothing may read them."""

TRANSITIONS = {
    "transitions": [
        {"id": "31", "name": "Start work", "to": {"name": "in progress"}},
        {"id": "6", "name": "In Progress", "to": {"name": "In Review"}},
    ]
}
"""Deliberately adversarial: transition 6 is *named* for the column transition 31 actually reaches."""

STATUS_READ = {"fields": {"status": {"name": "In Progress"}}}
LABELS_READ = {"fields": {"labels": ["decomposed"]}}
LINK_CONFIRMED = {"fields": {"issuelinks": [{"type": {"name": "Blocks"}, "outwardIssue": {"key": "PROJ-7"}}]}}
"""Read back from the BLOCKER: the issue it blocks arrives as the link's outward end."""
MYSELF_BODY = {"accountId": "5f8a1c2d3e4f", "displayName": "Ship Bot"}
PROJECT_BODY = {"id": "10000", "key": FAKE_PROJECT, "name": "Shipyard"}
"""A `GET /project/{key}` response for the configured project, trimmed to what preflight reads."""


@pytest.mark.anyio
async def test_preflight_reads_the_account_and_the_configured_project(credentials, monkeypatch):
    """Both identifiers are read, not merely present, so a wrong project key is reported here.

    Jira answers a JQL search naming an unknown or invisible project with zero issues rather than an error,
    so no other verb reports it: `find-issues` says "nothing to pick up" about a board that has work on it.
    """
    calls = _transport(monkeypatch, MYSELF_BODY, PROJECT_BODY)

    facts = await adapter.JiraAdapter().preflight()

    assert [(c["method"], c["url"]) for c in calls] == [("GET", MYSELF), ("GET", f"{BASE}/project/{FAKE_PROJECT}")], (
        f"preflight must read the account and the project, and nothing else: {calls}"
    )
    assert facts == {
        "ok": True,
        "site": f"https://{FAKE_SITE}",
        "account_id": MYSELF_BODY["accountId"],
        "project": FAKE_PROJECT,
    }, facts


@pytest.mark.anyio
async def test_preflight_fails_on_a_malformed_link_types_override(credentials, monkeypatch):
    _link_config(monkeypatch, {"typo": "X"})
    _transport(monkeypatch, MYSELF_BODY, PROJECT_BODY)

    with pytest.raises(TrackerError, match=r"link_types\.typo names no link kind"):
        await adapter.JiraAdapter().preflight()


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        (
            adapter.JiraStatusError("HTTP 404 from GET /project/PROJ: No project could be found with key 'PROJ'", 404),
            "could not read",
        ),
        ({"id": "10000", "key": "OTHER", "name": "Somebody else's board"}, "came back as project 'OTHER'"),
    ],
    ids=["not-found", "resolved-to-another-project"],
)
async def test_preflight_fails_naming_the_project_it_could_not_confirm(credentials, monkeypatch, answer, expected):
    """The claim `skills/tracker/jira/ADAPTER.md` makes is that preflight names which value is wrong.

    A 404 is the mistyped or invisible key; a key that comes back as another project is the endpoint
    resolving a numeric id, which is not the value the configuration named either.
    """
    _transport(monkeypatch, MYSELF_BODY, answer)

    with pytest.raises(TrackerError) as failure:
        await adapter.JiraAdapter().preflight()

    message = str(failure.value)
    assert "tracker_config.project" in message, f"the failure must name the setting to fix: {message}"
    assert FAKE_PROJECT in message and expected in message, f"the failure must name the project key: {message}"
    assert FAKE_TOKEN not in message, "a preflight failure must not leak the credential it authenticated with"


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("failure", "detail", "blamed"),
    [
        (adapter.JiraStatusError(f"HTTP 404 from GET {BASE}/project/PROJ: no such project", 404), "HTTP 404", True),
        (TrackerError(f"GET {BASE}/project/PROJ timed out after {TIMEOUT_SECONDS}s"), "timed out", False),
        (TrackerError(f"could not reach {BASE}/project/PROJ: [Errno 8] nodename not provided"), "reach", False),
        (adapter.JiraStatusError(f"HTTP 503 from GET {BASE}/project/PROJ: gateway", 503), "HTTP 503", False),
    ],
    ids=["not-found", "timeout", "unreachable-host", "server-error"],
)
async def test_preflight_blames_the_project_key_only_when_jira_answered_not_found(
    credentials, monkeypatch, failure, detail, blamed
):
    """A stall and a mistyped key both fail the project read, and only one of them is a bad key.

    `request` raises one exception class for a status, a stall and an unreachable host alike, so catching
    `TrackerError` here diagnosed every one of them as a wrong project key while the real fault vanished.
    """
    _transport(monkeypatch, MYSELF_BODY, failure)

    with pytest.raises(TrackerError) as raised:
        await adapter.JiraAdapter().preflight()

    message = str(raised.value)
    assert detail in message, f"the real cause must survive whatever this verb adds to it: {message}"
    assert ("Check the key" in message) is blamed, (
        f"only a not-found answer may be reported as a wrong project key: {message}"
    )
    assert (raised.value is failure) is not blamed, (
        "a fault this verb cannot diagnose must reach the caller as itself, not as a rewritten copy"
    )


@pytest.mark.anyio
@pytest.mark.parametrize("parent", [None, "PROJ-1"], ids=["standalone", "child"])
async def test_create_issue_posts_a_typed_issue_without_a_reporter(credentials, monkeypatch, parent):
    """`reporter` is required by createmeta yet must not be sent: Jira defaults it to this account."""
    calls = _transport(monkeypatch, (201, {"id": "10001", "key": "PROJ-7"}))

    created = await adapter.JiraAdapter().create_issue("task", "Ship the thing", "Body line.", parent)

    assert [(c["method"], c["url"]) for c in calls] == [("POST", f"{BASE}/issue")], calls
    fields = _sent(calls[0])["fields"]
    assert "reporter" not in fields, "sending reporter lets a shared config decide who reported an issue"
    assert fields["project"] == {"key": FAKE_PROJECT}
    assert fields["issuetype"] == {"name": "Task"}, f"the canonical token must map to a native type: {fields}"
    assert fields["summary"] == "Ship the thing"
    assert fields["description"]["type"] == "doc", f"the body must be sent as rich text: {fields['description']}"
    assert fields.get("parent") == ({"key": parent} if parent else None), f"parent sent wrongly: {fields}"
    assert created == {
        "id": "PROJ-7",
        "url": f"https://{FAKE_SITE}/browse/PROJ-7",
        "type": "task",
        "title": "Ship the thing",
        "parent": parent,
    }


@pytest.mark.anyio
async def test_create_issue_refuses_an_unknown_type_before_it_calls(credentials, monkeypatch):
    calls = _transport(monkeypatch, (201, {"key": "PROJ-7"}))
    with pytest.raises(TrackerError, match="unknown canonical type"):
        await adapter.JiraAdapter().create_issue("story", "Ship the thing")
    assert calls == [], "an unmappable type must fail before anything is created"


@pytest.mark.anyio
async def test_a_create_that_returns_no_key_is_not_reported_as_created(credentials, monkeypatch):
    _transport(monkeypatch, (201, {"self": "https://example/rest/api/3/issue/10001"}))
    with pytest.raises(TrackerError, match="no issue key"):
        await adapter.JiraAdapter().create_issue("task", "Ship the thing")


@pytest.mark.anyio
async def test_get_issue_reads_canonical_fields_markdown_and_only_the_blockers(credentials, monkeypatch):
    """`dependencies` is what blocks this issue: the counterpart arriving as the link's INWARD end.

    A read carries only the counterpart, and the field it arrives under names that counterpart's absolute
    role. Reporting the wrong end inverts every dependency downstream while every call still succeeds, so
    the fixture carries one link each way and only one of them may come back.
    """
    calls = _transport(monkeypatch, ISSUE, THREAD)

    full = await adapter.JiraAdapter().get_issue("PROJ-7")

    assert [c["method"] for c in calls] == ["GET", "GET"], calls
    assert calls[0]["url"].startswith(f"{BASE}/issue/PROJ-7?fields="), calls[0]["url"]
    assert "*all" not in calls[0]["url"], "a read must name its fields, not pull every custom field"
    assert calls[1]["url"].startswith(f"{BASE}/issue/PROJ-7/comment?maxResults="), calls[1]["url"]
    assert set(full) == {
        "id",
        "ref",
        "title",
        "body",
        "status",
        "type",
        "parent",
        "children",
        "children_truncated",
        "labels",
        "dependencies",
        "links",
        "url",
        "comments",
        "comments_truncated",
        "taken_by",
    }, (
        "the content keys are the cross-adapter contract; the `*_truncated` flags are per-adapter, each "
        f"naming a list that tracker's own API can silently clip — github reports `dependencies_truncated` "
        f"and no `comments_truncated`, because its comment read has no page cap to breach: {sorted(full)}"
    )
    assert full["comments_truncated"] is False, "a thread Jira reports as complete must not read as clipped"
    assert (full["status"], full["type"]) == ("in-review", "task"), f"natives were not canonicalised: {full}"
    assert full["parent"] == "PROJ-1", f"the parent key was not extracted: {full['parent']}"
    assert full["children"] == ["PROJ-8", "PROJ-9"]
    assert full["dependencies"] == ["PROJ-6"], (
        f"dependencies must be this issue's blockers only, got {full['dependencies']}: PROJ-5 is an issue this "
        "issue blocks and PROJ-4 is not a Blocks link at all"
    )
    assert full["labels"] == ["decomposed", "shipyard"]
    assert full["body"].strip() == "Body line.", f"the rich-text body was not converted: {full['body']!r}"
    comment = full["comments"][0]
    assert len(full["comments"]) == 1 and {k: comment[k] for k in ("id", "url", "author", "created")} == {
        "id": "20001",
        "url": "https://example.atlassian.net/browse/PROJ-7?focusedCommentId=20001",
        "author": "Ship Bot",
        "created": "2026-07-30T00:00:00.000+0000",
    }, f"the comment shape is part of the frozen contract: {full['comments']}"
    assert comment["body"].strip() == "Body line.", "comment bodies cross this seam as Markdown"


@pytest.mark.anyio
@pytest.mark.parametrize("asked", ["proj-7", "OLD-3"], ids=["lower-case", "the-key-before-a-move"])
async def test_every_name_of_an_issue_reads_as_the_key_jira_gives_it(credentials, monkeypatch, asked):
    _transport(monkeypatch, ISSUE, THREAD, ISSUE, THREAD)

    full = await adapter.JiraAdapter().get_issue(asked)
    read = await adapter.JiraAdapter().read_comments(asked)

    assert (full["id"], full["ref"], read["issue"]) == (asked, "PROJ-7", "PROJ-7")


def _assigned(owner: object) -> dict:
    """`ISSUE` with `owner` as its assignee."""
    return {**ISSUE, "fields": {**ISSUE["fields"], "assignee": owner}}


SOMEBODY = {"accountId": "someone-else", "displayName": "Sam Other"}


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("owner", "taken_by"),
    [
        (SOMEBODY, ["Sam Other"]),
        ({"accountId": "someone-else"}, ["someone-else"]),
        ({"accountId": "5f8a1c2d3e4f", "displayName": "Renamed Bot"}, []),
        ({"displayName": "Sam Other"}, None),
    ],
    ids=["somebody", "without-a-name", "this-account", "without-an-account"],
)
async def test_get_issue_names_the_assignee_unless_it_is_this_account(credentials, monkeypatch, owner, taken_by):
    _transport(monkeypatch, _assigned(owner), THREAD, MYSELF_BODY)
    assert (await adapter.JiraAdapter().get_issue("PROJ-7"))["taken_by"] == taken_by


@pytest.mark.anyio
async def test_get_issue_asks_for_no_account_while_nobody_is_assigned(credentials, monkeypatch):
    hidden = {**ISSUE, "fields": {key: value for key, value in ISSUE["fields"].items() if key != "assignee"}}
    calls = _transport(monkeypatch, ISSUE, THREAD, hidden, THREAD)

    answers = [await adapter.JiraAdapter().get_issue("PROJ-7") for _ in range(2)]

    assert [answer["taken_by"] for answer in answers] == [[], None], "a field Jira leaves out is not known"
    assert "assignee" in calls[0]["url"].partition("fields=")[2].split(","), calls[0]["url"]
    assert MYSELF not in [call["url"] for call in calls]


@pytest.mark.anyio
@pytest.mark.parametrize(
    "failure",
    [adapter.JiraStatusError("HTTP 503", 503), {}, ValueError("not utf-8")],
    ids=["refused", "no-account", "another-error"],
)
async def test_an_account_that_cannot_be_read_costs_get_issue_only_taken_by(credentials, monkeypatch, failure):
    """The failure is not kept, and the first account that can be read is, until the credential changes."""
    read = [_assigned(SOMEBODY), THREAD]
    calls = _transport(monkeypatch, *read, failure, *read, MYSELF_BODY, *read, *read, {"accountId": "someone-else"})

    answers = [await adapter.JiraAdapter().get_issue("PROJ-7") for _ in range(3)]
    monkeypatch.setenv(adapter.TOKEN_ENV, "another-fake-token")
    answers.append(await adapter.JiraAdapter().get_issue("PROJ-7"))

    assert [answer["taken_by"] for answer in answers] == [None, ["Sam Other"], ["Sam Other"], []]
    assert answers[0]["title"] == "Ship the thing"
    assert [call["url"] for call in calls].count(MYSELF) == 3
    assert FAKE_TOKEN not in str(adapter._ACCOUNT_IDS), "what is kept must not hold the credential"


@pytest.mark.anyio
async def test_no_jira_issue_is_in_a_public_repository_and_no_call_is_made_to_say_so(credentials, monkeypatch):
    calls = _transport(monkeypatch)
    assert await adapter.JiraAdapter().is_public("PROJ-7") is False
    assert calls == []


def _said(*numbers: int, **page: Any) -> dict:
    """A page of comments numbered in the order they were posted, plus the counters Jira sends with it."""
    comments = [{"id": str(n), "created": "2026-07-30T00:00:00.000+0000", "body": None} for n in numbers]
    return {"comments": comments, **page}


def _starts(calls: list[dict]) -> list[str]:
    """The `startAt` of each comment read, after the one read of the issue."""
    return [call["url"].partition("startAt=")[2].partition("&")[0] for call in calls[1:]]


@pytest.mark.anyio
async def test_read_comments_gives_the_whole_shape(credentials, monkeypatch):
    stored = {**THREAD["comments"][0], "updated": "2026-07-31T00:00:00.000+0000"}
    bare = {"id": "20002", "author": None, "created": "2026-08-01T00:00:00.000+0000", "body": None}
    calls = _transport(monkeypatch, ISSUE, {"comments": [stored, bare], "startAt": 0, "total": 2})

    read = await adapter.JiraAdapter().read_comments("PROJ-7")

    assert [c["url"] for c in calls] == [
        "https://example.atlassian.net/rest/api/3/issue/PROJ-7?fields=summary",
        "https://example.atlassian.net/rest/api/3/issue/PROJ-7/comment?startAt=0&maxResults=100&orderBy=created",
    ]
    read["comments"][0]["body"] = read["comments"][0]["body"].strip()
    assert read == {
        "issue": "PROJ-7",
        "comments": [
            {
                "id": "20001",
                "url": "https://example.atlassian.net/browse/PROJ-7?focusedCommentId=20001",
                "author": "Ship Bot",
                "created": "2026-07-30T00:00:00.000+0000",
                "edited": True,
                "body": "Body line.",
            },
            {
                "id": "20002",
                "url": "https://example.atlassian.net/browse/PROJ-7?focusedCommentId=20002",
                "author": "",
                "created": "2026-08-01T00:00:00.000+0000",
                "edited": None,
                "body": "",
            },
        ],
        "comments_truncated": False,
    }


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("pages", "count", "starts", "truncated"),
    [
        ([_said(*range(100), total=100), _said(total=100)], 100, ["0", "100"], False),
        # one comment is posted while the first page is on its way
        ([_said(*range(100), total=130), _said(*range(100, 131), total=131)], 131, ["0", "100"], False),
        ([_said(*range(100), total=130), _said(*range(99, 130), total=130)], 130, ["0", "100"], False),
        # one is deleted, so the second page starts one comment too late
        ([_said(*range(100), total=130), _said(*range(101, 130), total=129)], 129, ["0", "100"], True),
        # the server gives 50 at most, with and without a total
        ([_said(*range(50), total=70), _said(*range(50, 70), total=70)], 70, ["0", "50"], False),
        ([_said(*range(50)), _said(*range(50, 70)), _said()], 70, ["0", "50", "70"], False),
        ([_said(*range(230), total=230), _said(total=230)], 230, ["0", "230"], False),
        ([_said(1, 2, total=5), _said(total=5)], 2, ["0", "2"], True),
        ([_said(total=0)], 0, ["0"], False),
        # the server ignores `startAt`: the same page again
        ([_said(*range(100), total=250)], 100, ["0", "100"], True),
        ([_said(*range(100))], 100, ["0", "100"], True),
    ],
    ids=[
        "exactly-one-full-page",
        "one-arrives",
        "one-repeats",
        "one-is-deleted",
        "smaller-pages",
        "smaller-pages-no-total",
        "all-at-once",
        "fewer-than-counted",
        "none",
        "no-paging",
        "no-paging-no-total",
    ],
)
async def test_read_comments_reads_every_page_and_says_when_one_may_be_missing(
    credentials, monkeypatch, pages, count, starts, truncated
):
    calls = _transport(monkeypatch, ISSUE, *pages)

    read = await adapter.JiraAdapter().read_comments("PROJ-7")

    ids = [int(c["id"]) for c in read["comments"]]
    assert len(ids) == count and ids == sorted(set(ids)), "each comment once, oldest first"
    assert (_starts(calls), read["comments_truncated"]) == (starts, truncated)


@pytest.mark.anyio
async def test_read_comments_stops_after_fifty_pages(credentials, monkeypatch):
    pages = [_said(*range(n * 100, n * 100 + 100), total=9000) for n in range(60)]
    calls = _transport(monkeypatch, ISSUE, *pages)

    read = await adapter.JiraAdapter().read_comments("PROJ-7")

    assert (len(calls), len(read["comments"]), read["comments_truncated"]) == (51, 5000, True)


@pytest.mark.anyio
async def test_comments_without_an_id_are_not_taken_for_repeats(credentials, monkeypatch):
    _transport(monkeypatch, ISSUE, {"comments": [{"body": None}, {"body": None}], "total": 2})
    read = await adapter.JiraAdapter().read_comments("PROJ-7")
    assert [(c["id"], c["url"]) for c in read["comments"]] == [("", ""), ("", "")]


@pytest.mark.anyio
@pytest.mark.parametrize(
    "answers",
    [
        [{"fields": {}}, THREAD],
        [ISSUE, {"comments": {"nodes": []}}],
        [ISSUE, []],
        [ISSUE, _said(*range(100), total=130), {"total": 130}],
    ],
    ids=["no-key", "comments-not-a-list", "page-not-an-object", "second-page-without-comments"],
)
async def test_read_comments_fails_on_an_answer_it_cannot_read(credentials, monkeypatch, answers):
    _transport(monkeypatch, *answers)
    with pytest.raises(TrackerError):
        await adapter.JiraAdapter().read_comments("PROJ-7")


def test_as_read_is_the_text_after_both_conversions():
    """A bare underscore comes back escaped, a link target in `<>`, joined lines as one; code stays as it is."""
    body = '# Plan for some_name\n\nsee [it](https://example.com/a)\nand `some_name`\n\n```json\n{"a_b": 1}\n```\n'
    assert adapter.JiraAdapter().as_read(body).strip() == (
        '# Plan for some\\_name\n\nsee [it](<https://example.com/a>) and `some_name`\n\n```json\n{"a_b": 1}\n```'
    )


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("status", "refused"),
    [
        (400, True),
        (401, True),
        (403, True),
        (404, True),
        (413, True),
        (408, False),
        (425, False),
        (429, False),
        (302, False),
        (500, False),
        (503, False),
    ],
)
async def test_only_a_definite_4xx_is_a_refusal(status, refused):
    transport = httpx2.MockTransport(lambda request: httpx2.Response(status, json={}))
    with pytest.raises(TrackerError) as failure:
        await adapter.request("POST", MYSELF, "Basic x", b"{}", transport=transport)
    assert failure.value.refused is refused


@pytest.mark.anyio
async def test_a_lost_answer_is_not_a_refusal():
    def handler(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ReadTimeout("timed out reading the response")

    with pytest.raises(TrackerError) as failure:
        await adapter.request("POST", MYSELF, "Basic x", b"{}", transport=httpx2.MockTransport(handler))
    assert failure.value.refused is False


@pytest.mark.anyio
async def test_get_issue_with_a_heading_returns_only_the_newest_comment_under_it(credentials, monkeypatch):
    """Jira returns the thread newest first, so the first match is the newest one."""
    bodies = ["a newer note", "# MVP ledger\n\nnew", "a note", "# MVP ledger\n\nold"]
    thread = {
        "comments": [
            {"id": str(i), "author": {"displayName": "Bot"}, "created": "", "body": adf.markdown_to_adf(b)}
            for i, b in enumerate(bodies)
        ],
        "startAt": 0,
        "total": 4,
    }
    _transport(monkeypatch, ISSUE, thread, ISSUE, thread)

    read = await adapter.JiraAdapter().get_issue("PROJ-7", latest_comment_heading="# MVP ledger")
    newer = await adapter.JiraAdapter().get_issue("PROJ-7", latest_comment_heading="# MVP ledger", with_newer=True)

    assert [c["id"] for c in read["comments"]] == ["1"], read["comments"]
    assert (read["comments_total"], read["comments_matching"]) == (4, 2), read
    assert [c["id"] for c in newer["comments"]] == ["0", "1"], "newest first, ending at the match"


@pytest.mark.anyio
async def test_a_saved_record_reads_back_through_the_rich_text_and_get_issue_lists_it(
    credentials, monkeypatch, tmp_path
):
    """The first call finds its comment not listed yet; the second sees it, and posts nothing."""
    monkeypatch.setattr(config, "scratch_dir", lambda _name: tmp_path)
    # `credentials` replaces `config.resolve`, which sets the root: else this is the root an earlier test left.
    monkeypatch.setattr(config, "resolved_root", lambda: tmp_path)
    monkeypatch.setattr(server.tracker, "adapter", adapter.JiraAdapter)
    empty = {"comments": [], "startAt": 0, "total": 0}
    call = ("proj-7", "Why.", "1. Edit `app.py`.", {"kind": "spec", "fields": SPEC, "approved_by": "Ana"})
    calls = _transport(monkeypatch, ISSUE, empty, (201, {"id": "10001"}), ISSUE, empty)
    assert (await server.post_comment(*call))["state"] == "unconfirmed"
    posted = next(_sent(sent)["body"] for sent in calls if sent["method"] == "POST")
    stored = {"id": "10001", "author": {"displayName": "Ana"}, "created": "", "body": posted}
    page = {"comments": [stored], "startAt": 0, "total": 1}

    _transport(monkeypatch, ISSUE, page)
    again = await server.post_comment(*call)
    _transport(monkeypatch, ISSUE, page)
    read = await adapter.JiraAdapter().get_issue("proj-7", latest_comment_heading="# Something else")

    assert (again["state"], again["already_saved"]) == ("checked", True), again
    assert (read["comments"], read["records"]) == ([], ["spec v1: checked, comment 10001 by Ana"])


@pytest.mark.anyio
async def test_a_ledger_snapshot_survives_the_rich_text_round_trip(credentials, monkeypatch, tmp_path):
    monkeypatch.setattr(config, "scratch_dir", lambda _name: tmp_path)
    monkeypatch.setattr(config, "resolved_root", lambda: tmp_path)
    monkeypatch.setattr(server.tracker, "adapter", adapter.JiraAdapter)
    empty = {"comments": [], "startAt": 0, "total": 0}
    calls = _transport(monkeypatch, ISSUE, empty, (201, {"id": "1"}), ISSUE, empty)
    await server.report_ledger("PROJ-7", "The *brief*, in `code`.\n\n````md\n```bash\nls\n```\n````", FIRST)
    stored = {"id": "1", "author": None, "created": "", "body": _sent(calls[2])["body"]}

    page = {"comments": [stored], "startAt": 0, "total": 1}
    calls = _transport(monkeypatch, ISSUE, page, (201, {"id": "2"}), ISSUE, page)
    result = await server.report_ledger("PROJ-7", "The plan.", {"phase": "PLAN"})

    posted = report_ledger.snapshot(adf.adf_to_markdown(_sent(calls[2])["body"]))
    assert result["comment_id"] == "2" and posted is not None, result
    assert posted.model_dump(by_alias=True) == {"schema": "shipyard.report_ledger.v1", **FIRST, "phase": "PLAN"}


@pytest.mark.anyio
async def test_get_issue_survives_an_issue_with_no_body_no_children_and_no_comments(credentials, monkeypatch):
    """Jira returns `description: null` for an empty body; that is an empty string, not a failure."""
    bare = {
        "fields": {
            "summary": "Bare",
            "description": None,
            "status": {"name": "Backlog"},
            "issuetype": {"name": "Bug"},
        }
    }
    _transport(monkeypatch, bare, {"comments": []})

    full = await adapter.JiraAdapter().get_issue("PROJ-7")

    assert full["body"] == "", f"a missing description must read as empty text: {full['body']!r}"
    assert (full["parent"], full["children"], full["dependencies"], full["labels"]) == (None, [], [], [])
    assert full["comments"] == []
    assert full["ref"] is None, "an answer without a key must not pass the asked one off as Jira's"
    assert full["status"] == "Backlog", "a column this repo does not map must pass through, not vanish"
    assert full["type"] == "bug"


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("thread", "truncated"),
    # the two signals Jira offers: `startAt` plus the page short of `total`, and a `total` missing
    # entirely where a page that came back full is all there is to go on
    [
        (THREAD, False),
        ({**THREAD, "total": 120}, True),
        ({"comments": [{"id": str(n)} for n in range(adapter.COMMENT_PAGE)]}, True),
    ],
    ids=["complete", "counted-short", "full-page-with-no-total"],
)
async def test_get_issue_says_whether_the_comment_page_left_anything_out(credentials, monkeypatch, thread, truncated):
    """A clipped thread reads exactly like a quiet issue, so the bound has to be visible."""
    _transport(monkeypatch, ISSUE, thread)

    full = await adapter.JiraAdapter().get_issue("PROJ-7")

    assert full["comments_truncated"] is truncated, (
        f"a page of {len(thread['comments'])} against total={thread.get('total')!r} must read as "
        f"truncated={truncated}: {full['comments_truncated']}"
    )
    assert len(full["comments"]) == len(thread["comments"]), "every comment on the page must still be returned"


@pytest.mark.anyio
@pytest.mark.parametrize("malformed", ["a bare string", ["nested"], None], ids=["string", "list", "null"])
async def test_a_comment_entry_of_the_wrong_shape_fails_rather_than_vanishing(credentials, monkeypatch, malformed):
    """Skipping the entry returned a short thread that `total` and `startAt` still called complete."""
    thread = {"comments": [THREAD["comments"][0], malformed], "startAt": 0, "total": 2}
    _transport(monkeypatch, ISSUE, thread)

    with pytest.raises(TrackerError) as failure:
        await adapter.JiraAdapter().get_issue("PROJ-7")

    message = str(failure.value)
    assert "comment 1 of PROJ-7" in message, f"the failure must say which entry it could not read: {message}"
    assert "nested" not in message and "a bare string" not in message, (
        f"a shape failure names shapes, never the payload it could not parse: {message}"
    )
    assert FAKE_TOKEN not in message, "and never the credential"


EPIC: dict[str, Any] = {
    "id": "10000",
    "key": "PROJ-1",
    "fields": {
        "summary": "The epic",
        "description": ADF_BODY,
        "status": {"name": "In Progress"},
        "issuetype": {"name": "Epic"},
        # `subtasks` is the sub-task-level relation, so Jira answers it empty on every Epic
        "subtasks": [],
        "issuelinks": [],
        "labels": ["decomposed"],
    },
}

EPIC_CHILDREN = {
    "issues": [
        {
            "key": "PROJ-8",
            "fields": {
                "summary": "First task",
                "status": {"name": "Ready for Build"},
                "issuetype": {"name": "Task"},
                "parent": {"key": "PROJ-1"},
                "labels": [],
            },
        },
        {
            "key": "PROJ-9",
            "fields": {
                "summary": "A bug",
                "status": {"name": "Closed"},
                "issuetype": {"name": "Bug"},
                "parent": {"key": "PROJ-1"},
                "labels": [],
            },
        },
    ],
}
"""The `parent = "PROJ-1"` search page an Epic's children actually come back on."""


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("page", "truncated"),
    [(EPIC_CHILDREN, False), ({**EPIC_CHILDREN, "nextPageToken": "eyJzdGFydEF0Ijo1MH0"}, True)],
    ids=["complete", "clipped"],
)
async def test_get_issue_finds_an_epics_children_through_the_parent_search(credentials, monkeypatch, page, truncated):
    """`subtasks` is empty on every Epic, so reading children from it reported a decomposed Epic as bare.

    The duplicate-work and decomposition checks above this seam read that as "nothing has been planned
    here yet", on the one issue type Shipyard hangs all execution off.
    """
    calls = _transport(monkeypatch, EPIC, page, THREAD)

    full = await adapter.JiraAdapter().get_issue("PROJ-1")

    assert [(c["method"], c["url"]) for c in calls] == [
        ("GET", f"{BASE}/issue/PROJ-1?fields={','.join(adapter.ISSUE_FIELDS)}"),
        ("POST", f"{BASE}/search/jql"),
        ("GET", f"{BASE}/issue/PROJ-1/comment?maxResults={adapter.COMMENT_PAGE}&orderBy=-created"),
    ], f"an Epic's children need the parent search, which subtasks cannot answer: {calls}"
    assert _sent(calls[1])["jql"] == 'parent = "PROJ-1"', _sent(calls[1])["jql"]
    assert full["children"] == ["PROJ-8", "PROJ-9"], f"the Epic's Tasks are its children: {full['children']}"
    assert full["children_truncated"] is truncated, (
        f"a child page carrying a next token is not the whole set: {full['children_truncated']}"
    )


@pytest.mark.anyio
async def test_get_issue_reads_a_non_epics_children_from_subtasks_without_a_search(credentials, monkeypatch):
    """Only a known leaf type skips the search: a Task's children are the Sub-tasks the field carried."""
    calls = _transport(monkeypatch, ISSUE, THREAD)

    full = await adapter.JiraAdapter().get_issue("PROJ-7")

    assert [c["method"] for c in calls] == ["GET", "GET"], f"a Task read must not cost a search: {calls}"
    assert (full["children"], full["children_truncated"]) == (["PROJ-8", "PROJ-9"], False), full


@pytest.mark.anyio
@pytest.mark.parametrize(
    "issuetype",
    [{"name": "Initiative"}, {"name": "Deliverable"}, None],
    ids=["above-epic", "custom-level", "missing"],
)
async def test_get_issue_searches_for_the_children_of_any_type_that_is_not_a_known_leaf(
    credentials, monkeypatch, issuetype
):
    """`canonical_type` passes an unmapped native name straight through, so "is not an Epic" is not a test.

    Every type here failed that test, was read from `subtasks` — empty on all of them — and came back as a
    decomposed parent reported childless, with nothing saying the emptiness was manufactured here.
    """
    unplaceable = {"key": "PROJ-1", "fields": {**EPIC["fields"], "issuetype": issuetype, "subtasks": []}}
    calls = _routed(monkeypatch, ("/comment", THREAD), ("/search/jql", EPIC_CHILDREN), ("/issue/", unplaceable))

    full = await adapter.JiraAdapter().get_issue("PROJ-1")

    assert full["children"] == ["PROJ-8", "PROJ-9"], (
        f"a type this adapter cannot place in the hierarchy must be searched, not read off the `subtasks` "
        f"field that answers empty for every one of them: {full['children']}"
    )
    assert [c["method"] for c in calls] == ["GET", "POST", "GET"], f"the search is the call that finds them: {calls}"


OTHER_PROJECT_CHILDREN = {
    "issues": [
        {
            "key": "OTHER-8",
            "fields": {
                "summary": "A task on another board",
                "status": {"name": "Closed"},
                "issuetype": {"name": "Task"},
                "parent": {"key": "OTHER-1"},
                "labels": [],
            },
        }
    ],
}
"""The child page for an Epic outside the configured project — the read that used to come back empty."""


@pytest.mark.anyio
async def test_get_issue_reads_the_children_of_an_epic_outside_the_configured_project(credentials, monkeypatch):
    """`get-issue` reads any key; only `find-issues` is about the configured board.

    Following a `dependencies` link routinely lands on an Epic in another project, and a child search
    scoped to `tracker_config.project` regardless named a project the key does not belong to. Jira answers
    such a search with zero issues rather than an error, so nothing else could notice.
    """
    epic = {"key": "OTHER-1", "fields": EPIC["fields"]}
    calls = _routed(monkeypatch, ("/comment", THREAD), ("/search/jql", OTHER_PROJECT_CHILDREN), ("/issue/", epic))

    full = await adapter.JiraAdapter().get_issue("OTHER-1")

    assert _sent(calls[1])["jql"] == 'parent = "OTHER-1"', (
        f"the child search must not be scoped to {FAKE_PROJECT}: {_sent(calls[1])['jql']}"
    )
    assert full["children"] == ["OTHER-8"], f"a cross-project Epic's children must still be read: {full['children']}"


MIGRATED_CHILDREN = {
    "issues": [
        {
            "key": "NEW-4",
            "fields": {
                "summary": "A child on the board the parent moved to",
                "status": {"name": "In Progress"},
                "issuetype": {"name": "Task"},
                "parent": {"key": "MOVED-1"},
                "labels": [],
            },
        }
    ],
}
"""Children whose keys share no prefix with their own parent — a moved Epic, or a cross-project hierarchy."""


@pytest.mark.anyio
async def test_get_issue_reads_children_whose_project_differs_from_the_parents_key_prefix(credentials, monkeypatch):
    """`parent = <key>` names one issue, so a project clause on top of it can only subtract real children.

    A key prefix is not a project: an issue moved between projects keeps the prefix it was created with, and
    Advanced Roadmaps parents children across projects outright. A `project =` clause derived from the
    prefix therefore excluded the children the search exists to find, indistinguishable from none existing.
    """
    epic = {"key": "MOVED-1", "fields": EPIC["fields"]}
    calls = _routed(monkeypatch, ("/comment", THREAD), ("/search/jql", MIGRATED_CHILDREN), ("/issue/", epic))

    full = await adapter.JiraAdapter().get_issue("MOVED-1")

    assert _sent(calls[1])["jql"] == 'parent = "MOVED-1"', (
        f"the parent clause is already fully selective; nothing else may narrow it: {_sent(calls[1])['jql']}"
    )
    assert full["children"] == ["NEW-4"], (
        f"a child in neither the parent's key prefix nor {FAKE_PROJECT} is still its child: {full['children']}"
    )


@pytest.mark.anyio
async def test_a_read_whose_shape_is_wrong_fails_without_quoting_the_credential(credentials, monkeypatch):
    _transport(monkeypatch, {"errorMessages": ["not found"]})
    with pytest.raises(TrackerError) as failure:
        await adapter.JiraAdapter().get_issue("PROJ-7")
    assert "no fields block" in str(failure.value), failure.value
    assert FAKE_TOKEN not in str(failure.value), "a shape failure must not leak the credential"


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("issuelinks", {"0": {"type": {"name": "Blocks"}, "outwardIssue": {"key": "PROJ-5"}}}),
        ("issuelinks", "PROJ-5"),
        ("subtasks", {"0": {"key": "PROJ-8"}}),
        ("subtasks", "PROJ-8"),
    ],
    ids=["links-as-object", "links-as-string", "subtasks-as-object", "subtasks-as-string"],
)
async def test_a_relational_field_that_is_not_a_list_fails_instead_of_reading_as_empty(
    credentials, monkeypatch, field, value
):
    """`dependencies: []` is what a caller reads as "not blocked", and `children: []` as "not decomposed".

    A field of the wrong shape produced both, indistinguishable from an issue that really has no relations.
    """
    drifted = {**ISSUE, "fields": {**ISSUE["fields"], field: value}}
    _transport(monkeypatch, drifted, THREAD)

    with pytest.raises(TrackerError) as failure:
        await adapter.JiraAdapter().get_issue("PROJ-7")

    message = str(failure.value)
    assert field in message and "not a list" in message, f"the failure must name the field: {message}"
    assert "PROJ-5" not in message and "PROJ-8" not in message, f"and not the payload: {message}"
    assert FAKE_TOKEN not in message, "and never the credential"


@pytest.mark.anyio
@pytest.mark.parametrize("value", [None, "absent"], ids=["null", "absent"])
async def test_a_relational_field_jira_omits_still_reads_as_no_relations(credentials, monkeypatch, value):
    """The distinction the refusal above exists for: absent honestly means none, and must not raise."""
    fields = {k: v for k, v in ISSUE["fields"].items() if k not in ("issuelinks", "subtasks")}
    if value is None:
        fields |= {"issuelinks": None, "subtasks": None}
    _transport(monkeypatch, {**ISSUE, "fields": fields}, THREAD)

    full = await adapter.JiraAdapter().get_issue("PROJ-7")

    assert (full["dependencies"], full["children"]) == ([], []), full


@pytest.mark.anyio
@pytest.mark.parametrize(
    "labels",
    ["needs-spec", [{"name": "needs-spec"}, "ok"], 5],
    ids=["string-not-a-list", "object-entry", "number"],
)
async def test_a_labels_field_that_is_not_a_list_of_strings_fails_the_read(credentials, monkeypatch, labels):
    """Filtering the field to the strings in it invented labels, dropped labels, or crashed outright.

    A bare string was iterated into its own characters, an object entry vanished from a list that still
    looked plausible, and a number raised a `TypeError` past every `TrackerError` this module promises.
    `add_label` refuses this shape rather than writing it back, so the read that feeds it must too.
    """
    drifted = {**ISSUE, "fields": {**ISSUE["fields"], "labels": labels}}
    _transport(monkeypatch, drifted, THREAD)

    with pytest.raises(TrackerError) as failure:
        await adapter.JiraAdapter().get_issue("PROJ-7")

    message = str(failure.value)
    assert "labels" in message and "not a list of strings" in message, message
    assert "needs-spec" not in message and FAKE_TOKEN not in message, f"shapes only: {message}"


@pytest.mark.anyio
@pytest.mark.parametrize(
    "entry",
    # `nested-key`: `_field` coerced a non-string `key` into a truthy `"{'nested': 1}"`, so the guard
    # passed and a fabricated key naming no real issue landed in `children`
    [{"id": "10099"}, "PROJ-9", None, {"key": {"nested": 1}}],
    ids=["object-with-no-key", "bare-string", "null", "nested-key"],
)
async def test_a_child_entry_carrying_no_key_fails_instead_of_being_dropped(credentials, monkeypatch, entry):
    """A skipped entry returned a shorter list while `children_truncated` still reported `False`."""
    drifted = {**ISSUE, "fields": {**ISSUE["fields"], "subtasks": [{"key": "PROJ-8"}, entry]}}
    _transport(monkeypatch, drifted, THREAD)

    with pytest.raises(TrackerError) as failure:
        await adapter.JiraAdapter().get_issue("PROJ-7")

    message = str(failure.value)
    assert "subtasks" in message and "entry 1" in message, message
    assert "PROJ-8" not in message and "PROJ-9" not in message, f"shapes only: {message}"


@pytest.mark.anyio
async def test_a_malformed_link_entry_fails_while_another_link_type_is_still_filtered(credentials, monkeypatch):
    """One silent `continue` covered two different things, and only one of them is correct.

    Skipping a well-formed link of some other type is what this parse is for; skipping an entry it
    cannot read at all reported "nothing is blocking this issue", which is what a caller acts on.
    """
    for entry in ("PROJ-5", None):
        drifted = {**ISSUE, "fields": {**ISSUE["fields"], "issuelinks": [entry]}}
        _transport(monkeypatch, drifted, THREAD)
        with pytest.raises(TrackerError) as failure:
            await adapter.JiraAdapter().get_issue("PROJ-7")
        assert "issuelinks" in str(failure.value) and "entry 0" in str(failure.value), failure.value

    other_type = {"type": {"name": "Relates"}, "outwardIssue": {"key": "PROJ-4"}}
    _transport(monkeypatch, {**ISSUE, "fields": {**ISSUE["fields"], "issuelinks": [other_type]}}, THREAD)

    full = await adapter.JiraAdapter().get_issue("PROJ-7")

    assert full["dependencies"] == [], f"a non-blocking link is filtered, not a failure: {full}"


@pytest.mark.anyio
@pytest.mark.parametrize(
    "link_type",
    ["notanobject", {}, {"name": None}, {"name": {"nested": 1}}, None],
    ids=["string", "empty", "null-name", "nested-name", "absent"],
)
async def test_a_link_whose_type_cannot_be_read_is_not_reported_as_a_non_blocking_link(
    credentials, monkeypatch, link_type
):
    """ "No type name to compare" and "compared, and it is not Blocks" are different answers.

    Jira's own spec marks `type` required on an `IssueLink` without guaranteeing a `name` inside it, so
    `(_field(link.get("type"), "name") or "").lower() != BLOCKS` filtered a drifted type shape out as if the
    link had been read and found irrelevant: `dependencies: []` for an issue that may well be blocked.
    `nested-name` is the truthiness half — a non-string `name` coerced into a truthy string lost the
    comparison instead of failing it, which is why `_str_field` reads the name now.
    """
    entry = {"type": link_type, "outwardIssue": {"key": "PROJ-5"}}
    _transport(monkeypatch, {**ISSUE, "fields": {**ISSUE["fields"], "issuelinks": [entry]}}, THREAD)

    with pytest.raises(TrackerError) as failure:
        await adapter.JiraAdapter().get_issue("PROJ-7")

    message = str(failure.value)
    assert "issuelinks" in message and "entry 0" in message and "link type" in message, message
    assert FAKE_TOKEN not in message, f"shapes only: {message}"


@pytest.mark.anyio
async def test_a_blocks_link_whose_counterpart_side_is_absent_is_not_a_failure(credentials, monkeypatch):
    """A read carries one side of each link, so the other direction being empty is honest, not drift.

    A Blocks link arrives under exactly one of the two sides `_linked` is asked for, so raising on an absent
    side would fail every real read. An `id`-only counterpart is legitimate too: Jira's spec documents `key`
    as required only when `id` is not given, so that object is addressable, just not by the key this returns.
    """
    for entry, expected in (
        ({"type": {"name": "Blocks"}, "outwardIssue": {"key": "PROJ-5"}}, []),
        ({"type": {"name": "Blocks"}, "inwardIssue": {"key": "PROJ-6"}}, ["PROJ-6"]),
        ({"type": {"name": "Blocks"}, "inwardIssue": {"id": "10099"}}, []),
    ):
        _transport(monkeypatch, {**ISSUE, "fields": {**ISSUE["fields"], "issuelinks": [entry]}}, THREAD)

        full = await adapter.JiraAdapter().get_issue("PROJ-7")

        assert full["dependencies"] == expected, f"{entry} read as {full['dependencies']}"


@pytest.mark.anyio
@pytest.mark.parametrize(
    "counterpart",
    [{}, {"summary": "Ship the thing"}, "PROJ-5", 5, [], {"key": {"nested": 1}}, {"id": {"nested": 1}}],
    ids=["empty", "no-addressable-field", "string", "number", "list", "nested-key", "nested-id"],
)
async def test_a_blocks_link_whose_counterpart_names_no_issue_is_not_reported_as_unrelated(
    credentials, monkeypatch, counterpart
):
    """A counterpart that is present and unaddressable is drift, not the absent side above.

    Jira's REST v3 spec documents `key` on this object as required when `id` is not provided, so a
    counterpart carrying neither is drift — but `if key:` collapsed it into the absent side's silent
    `continue`, answering `dependencies: []` with no truncation channel on `get_issue` to signal the drop.
    The nested shapes are the truthiness half: `str(member) if member else None` rested addressability on a
    value being non-empty rather than on it being the string the spec types it as, so `_str_field` reads both
    members now.
    """
    entry = {"type": {"name": "Blocks"}, "inwardIssue": counterpart}
    _transport(monkeypatch, {**ISSUE, "fields": {**ISSUE["fields"], "issuelinks": [entry]}}, THREAD)

    with pytest.raises(TrackerError) as failure:
        await adapter.JiraAdapter().get_issue("PROJ-7")

    message = str(failure.value)
    assert "issuelinks" in message and "entry 0" in message and "inwardIssue" in message, message
    assert FAKE_TOKEN not in message, f"shapes only: {message}"


@pytest.mark.anyio
async def test_a_dependency_read_back_through_a_drifted_field_is_not_reported_as_verified(credentials, monkeypatch):
    """The read-back that proves a link's direction goes through the same parse, so it fails too.

    Reading the links as empty here reported a dependency as verified that was never seen, which is
    worse than the unverified link the check exists to catch.
    """
    _transport(monkeypatch, (204, None), {"fields": {"issuelinks": {"0": {"key": "PROJ-7"}}}})

    with pytest.raises(TrackerError, match="issuelinks"):
        await adapter.JiraAdapter().add_dependency("PROJ-7", "PROJ-5")


@pytest.mark.anyio
async def test_update_issue_writes_a_converted_description(credentials, monkeypatch):
    calls = _transport(monkeypatch, (204, None))

    result = await adapter.JiraAdapter().update_issue("PROJ-7", "- alpha\n- beta\n")

    assert (calls[0]["method"], calls[0]["url"]) == ("PUT", f"{BASE}/issue/PROJ-7"), calls
    description = _sent(calls[0])["fields"]["description"]
    assert [n["type"] for n in description["content"]] == ["bulletList"], f"the list was dropped: {description}"
    assert result == {"id": "PROJ-7", "updated": True, "url": f"https://{FAKE_SITE}/browse/PROJ-7"}


@pytest.mark.anyio
async def test_update_issue_sends_only_the_fields_it_was_given(credentials, monkeypatch):
    calls = _transport(monkeypatch, (204, None), (204, None))

    result = await adapter.JiraAdapter().update_issue("PROJ-7", title="A new name")
    await adapter.JiraAdapter().update_issue("PROJ-7", "body", "Both")

    assert _sent(calls[0]) == {"fields": {"summary": "A new name"}}, "the stored description stays"
    assert result == {"id": "PROJ-7", "updated": True, "url": f"https://{FAKE_SITE}/browse/PROJ-7"}
    assert _sent(calls[1])["fields"] == {"summary": "Both", "description": adf.markdown_to_adf("body")}


def _text(text: str, *marks: dict) -> dict:
    return {"type": "text", "text": text, **({"marks": list(marks)} if marks else {})}


def _paragraph(*content: dict) -> dict:
    return {"type": "paragraph", "content": list(content)}


ROOM = "https://example.com/room/1"
ROOM_LINE = f"Room: <{ROOM}> meta epic; cut no tasks here"
ROOM_NODE = _paragraph(
    _text("Room: "),
    _text(ROOM, {"type": "link", "attrs": {"href": ROOM}}),
    _text(" meta epic; cut no tasks here"),
)
BY_A_PERSON = [
    {"type": "heading", "attrs": {"level": 2}, "content": [_text("Purpose")]},
    {"type": "panel", "attrs": {"panelType": "warning"}, "content": [_paragraph(_text("Ask first"))]},
    {
        "type": "mediaSingle",
        "attrs": {"layout": "center"},
        "content": [{"type": "media", "attrs": {"type": "file", "id": "11111111-2222-4333-8444-555555555555"}}],
    },
    _paragraph(
        {"type": "mention", "attrs": {"id": "0a1b2c3d4e5f", "text": "@Ana", "accessLevel": ""}},
        _text(" owns "),
        _text("this", {"type": "textColor", "attrs": {"color": "#ff5630"}}),
        {"type": "status", "attrs": {"text": "AT RISK", "color": "red"}},
        {"type": "hardBreak"},
        {"type": "emoji", "attrs": {"shortName": ":warning:"}},
    ),
    {
        "type": "table",
        "attrs": {"isNumberColumnEnabled": False, "layout": "default"},
        "content": [
            {
                "type": "tableRow",
                "content": [
                    {"type": "tableHeader", "attrs": {"background": "#deebff"}, "content": [_paragraph(_text("H"))]},
                    {"type": "tableCell", "attrs": {}, "content": [_paragraph(_text("c"))]},
                ],
            }
        ],
    },
    {"type": "expand", "attrs": {"title": "More"}, "content": [_paragraph(_text("some_name * here"))]},
]
"""A description in shapes that Jira stores and that do not survive the way through Markdown and back."""


def _described(*nodes: dict) -> dict:
    return {"fields": {"description": {"type": "doc", "version": 1, "content": list(nodes)}}}


@pytest.mark.anyio
async def test_add_line_sends_every_stored_node_as_it_was_read_and_one_paragraph(credentials, monkeypatch):
    stored = _described(*BY_A_PERSON)
    assert adf.markdown_to_adf(adf.adf_to_markdown(stored["fields"]["description"]))["content"] != BY_A_PERSON, (
        "a description that Markdown can carry proves nothing here"
    )
    calls = _transport(monkeypatch, stored, (204, None), _described(*BY_A_PERSON, ROOM_NODE))

    result = await adapter.JiraAdapter().add_line("PROJ-7", ROOM_LINE)

    assert [call["method"] for call in calls] == ["GET", "PUT", "GET"]
    assert _sent(calls[1]) == _described(*BY_A_PERSON, ROOM_NODE)
    assert result == {"id": "PROJ-7", "url": f"https://{FAKE_SITE}/browse/PROJ-7", "created": True}


@pytest.mark.anyio
@pytest.mark.parametrize(
    "there",
    [
        ROOM_NODE,
        _paragraph(_text(f"Room: {ROOM} meta epic;  cut no tasks here ")),
        _paragraph(
            _text("Room:", {"type": "strong"}),
            _text(" "),
            {"type": "inlineCard", "attrs": {"url": ROOM}},
            _text(" meta epic; cut no tasks here"),
        ),
        _paragraph(_text(f"Room: {ROOM} meta epic;"), {"type": "hardBreak"}, _text("cut no tasks here")),
        _paragraph(*ROOM_NODE["content"], {"type": "hardBreak"}),
    ],
    ids=[
        "as-it-was-written",
        "a-bare-address",
        "the-link-made-a-card-by-the-editor",
        "a-line-break-for-a-space",
        "a-line-break-at-the-end",
    ],
)
async def test_add_line_writes_nothing_when_a_paragraph_reads_the_same(credentials, monkeypatch, there):
    calls = _transport(monkeypatch, _described(there, *BY_A_PERSON))

    result = await adapter.JiraAdapter().add_line("PROJ-7", ROOM_LINE)

    assert [call["method"] for call in calls] == ["GET"]
    assert result["created"] is False


@pytest.mark.anyio
async def test_add_line_does_not_take_another_link_or_a_line_inside_a_panel_for_the_line(credentials, monkeypatch):
    other = _paragraph(
        _text("Room: "),
        _text(ROOM, {"type": "link", "attrs": {"href": "https://example.com/room/2"}}),
        _text(" meta epic; cut no tasks here"),
    )
    nodes = (other, {"type": "panel", "attrs": {"panelType": "info"}, "content": [ROOM_NODE]})
    _transport(monkeypatch, _described(*nodes), (204, None), _described(*nodes, ROOM_NODE))

    assert (await adapter.JiraAdapter().add_line("PROJ-7", ROOM_LINE))["created"] is True


@pytest.mark.anyio
async def test_add_line_starts_an_empty_description(credentials, monkeypatch):
    calls = _transport(monkeypatch, {"fields": {"description": None}}, (204, None), _described(ROOM_NODE))

    assert (await adapter.JiraAdapter().add_line("PROJ-7", ROOM_LINE))["created"] is True
    assert _sent(calls[1]) == _described(ROOM_NODE)


@pytest.mark.anyio
@pytest.mark.parametrize(
    "fields",
    [{}, {"description": "old text"}, {"description": {"type": "doc", "version": 1}}],
    ids=["not-shown-to-this-account", "plain-text", "no-content"],
)
async def test_add_line_refuses_a_description_it_cannot_add_to(credentials, monkeypatch, fields):
    calls = _transport(monkeypatch, {"fields": fields})

    with pytest.raises(TrackerError, match="not a document"):
        await adapter.JiraAdapter().add_line("PROJ-7", ROOM_LINE)
    assert [call["method"] for call in calls] == ["GET"]


@pytest.mark.anyio
@pytest.mark.parametrize("line", ["# heading", "- item", "    code", "---", "[a]: https://x.example"])
async def test_add_line_refuses_a_line_that_is_no_paragraph(credentials, monkeypatch, line):
    calls = _transport(monkeypatch, _described(*BY_A_PERSON))

    with pytest.raises(TrackerError, match="not one paragraph"):
        await adapter.JiraAdapter().add_line("PROJ-7", line)
    assert [call["method"] for call in calls] == ["GET"]


@pytest.mark.anyio
@pytest.mark.parametrize("line", LOSSY_LINES)
async def test_add_line_refuses_a_line_that_loses_a_part_before_any_write(credentials, monkeypatch, line):
    calls = _transport(monkeypatch, _described(*BY_A_PERSON))

    with pytest.raises(TrackerError, match="would not show all of this line"):
        await adapter.JiraAdapter().add_line("PROJ-7", line)
    assert [call["method"] for call in calls] == ["GET"]


@pytest.mark.anyio
@pytest.mark.parametrize(("line", "shown"), KEPT_LINES)
async def test_add_line_writes_a_line_that_keeps_every_part(credentials, monkeypatch, line, shown):
    added = adf.markdown_to_adf(line)["content"]
    calls = _transport(monkeypatch, _described(*BY_A_PERSON), (204, None), _described(*BY_A_PERSON, *added))

    assert (await adapter.JiraAdapter().add_line("PROJ-7", line))["created"] is True
    written = _sent(calls[1])["fields"]["description"]["content"][-1]["content"]
    assert "".join(part["text"] for part in written) == shown


@pytest.mark.anyio
@pytest.mark.parametrize("line", [*HTML_LINES, "<!-- hidden -->"])
async def test_add_line_writes_html_as_text_that_reads_back(credentials, monkeypatch, line):
    node = _paragraph(_text(line))
    calls = _transport(monkeypatch, _described(*BY_A_PERSON), (204, None), _described(*BY_A_PERSON, node))

    assert (await adapter.JiraAdapter().add_line("PROJ-7", line))["created"] is True
    sent = _sent(calls[1])
    assert sent == _described(*BY_A_PERSON, node)
    read = adf.adf_to_markdown(sent["fields"]["description"])
    assert read.replace("\\<", "<").endswith(f"\n\n{line}\n"), read


@pytest.mark.anyio
@pytest.mark.parametrize(
    "read_back",
    [
        _described(*BY_A_PERSON),
        _described(*BY_A_PERSON[:-1], ROOM_NODE),
        _described({**BY_A_PERSON[0], "attrs": {"level": 3}}, *BY_A_PERSON[1:], ROOM_NODE),
        TrackerError("timed out"),
    ],
    ids=["the-line-is-missing", "a-node-is-gone", "an-earlier-node-differs", "no-answer"],
)
async def test_add_line_says_that_the_line_may_be_there_when_the_read_back_is_wrong(
    credentials, monkeypatch, read_back
):
    _transport(monkeypatch, _described(*BY_A_PERSON), (204, None), read_back)

    with pytest.raises(TrackerError, match=r"line may be on PROJ-7 now, and the history .* former description"):
        await adapter.JiraAdapter().add_line("PROJ-7", ROOM_LINE)


@pytest.mark.anyio
async def test_find_issues_searches_the_supported_endpoint_with_scoped_jql(credentials, monkeypatch):
    """`GET /search` is 410 Gone, and `/search/jql` reports no total — only `isLast` plus a token."""
    calls = _transport(monkeypatch, SEARCH_PAGE)

    page = await adapter.JiraAdapter().find_issues(status="in-review", issue_type="task", parent="PROJ-1", limit=5)

    assert (calls[0]["method"], calls[0]["url"]) == ("POST", f"{BASE}/search/jql"), calls
    body = _sent(calls[0])
    assert body["jql"] == 'project = "PROJ" AND status = "In Review" AND issuetype = "Task" AND parent = "PROJ-1"', (
        f"filters must be native and project-scoped: {body['jql']!r}"
    )
    assert body["maxResults"] == 5 and body["fields"] == list(adapter.SUMMARY_FIELDS), body
    assert page == {
        "issues": [
            {
                "id": "PROJ-7",
                "title": "Ship the thing",
                "status": "in-review",
                "type": "task",
                "parent": "PROJ-1",
                "labels": ["decomposed", "shipyard"],
                "url": f"https://{FAKE_SITE}/browse/PROJ-7",
            }
        ],
        "count": 1,
        "is_last": False,
        "next_page_token": "eyJzdGFydEF0Ijo1MH0",
    }, f"the page must carry the canonicalised issues plus paging from nextPageToken: {page}"


@pytest.mark.anyio
async def test_find_issues_reads_exhaustion_from_the_token_not_from_isLast(credentials, monkeypatch):
    """`/search/jql` does not guarantee `isLast`, so a page with a next token is never the last one.

    Treating an absent `isLast` as "done" silently reports one page as the whole result set, which is
    exactly how a decomposition ends up planned against a truncated board.
    """
    _transport(monkeypatch, {"issues": [], "nextPageToken": "eyJzdGFydEF0Ijo1MH0"})
    page = await adapter.JiraAdapter().find_issues()
    assert page["is_last"] is False, f"a page carrying a next token is not the last page: {page}"

    _transport(monkeypatch, {"issues": []})
    exhausted = await adapter.JiraAdapter().find_issues()
    assert exhausted["is_last"] is True and exhausted["next_page_token"] is None, exhausted


@pytest.mark.anyio
async def test_find_issues_sends_a_returned_cursor_back_and_omits_it_on_a_first_page(credentials, monkeypatch):
    """The token was advertised but could not be sent back, so the cursor this verb reports was unusable.

    A first-page request must carry no `nextPageToken` key at all: the endpoint reads the field's
    presence, so an empty token is a different request from no token.
    """
    calls = _transport(monkeypatch, SEARCH_PAGE)
    first = await adapter.JiraAdapter().find_issues()
    assert "nextPageToken" not in _sent(calls[0]), f"a first page must not claim to resume a cursor: {_sent(calls[0])}"

    resumed = _transport(monkeypatch, SEARCH_PAGE)
    await adapter.JiraAdapter().find_issues(page_token=first["next_page_token"])
    assert _sent(resumed[0])["nextPageToken"] == SEARCH_PAGE["nextPageToken"], (
        f"the token the previous page returned must go back untouched: {_sent(resumed[0])}"
    )


@pytest.mark.anyio
async def test_find_issues_fails_on_a_result_with_no_key(credentials, monkeypatch):
    """A search result missing `key` was passed through as an id-less, unaddressable row.

    `_field(entry, "key") or ""` defaulted it to an empty string, so `_summary` built an entry with `id: ""`
    and a `url` truncated to `.../browse/` — a row that reads as a found issue but cannot be acted on.
    """
    fields = {
        "summary": "Ship the thing",
        "status": {"name": "In Review"},
        "issuetype": {"name": "Task"},
        "parent": {"key": "PROJ-1", "fields": {"summary": "The epic"}},
        "labels": ["decomposed", "shipyard"],
    }
    _transport(monkeypatch, {"isLast": True, "issues": [{"id": "10001", "fields": fields}]})

    with pytest.raises(TrackerError, match="no issue key"):
        await adapter.JiraAdapter().find_issues()


@pytest.mark.anyio
async def test_find_issues_fails_on_a_result_whose_key_is_not_really_a_string(credentials, monkeypatch):
    """Same coercion hole `_linked`/`_keys` closed with `_str_field`, one call site over.

    `_field(entry, "key")` would `str()`-coerce a nested `key` shape into a fabricated, truthy key, so a
    search result read as a found, addressable issue under a key nobody can look up.
    """
    fields = {
        "summary": "Ship the thing",
        "status": {"name": "In Review"},
        "issuetype": {"name": "Task"},
        "parent": {"key": "PROJ-1", "fields": {"summary": "The epic"}},
        "labels": ["decomposed", "shipyard"],
    }
    _transport(monkeypatch, {"isLast": True, "issues": [{"id": "10001", "key": {"nested": 1}, "fields": fields}]})

    with pytest.raises(TrackerError, match="no issue key"):
        await adapter.JiraAdapter().find_issues()


@pytest.mark.anyio
async def test_find_issues_quotes_a_value_that_could_close_its_own_clause(credentials, monkeypatch):
    calls = _transport(monkeypatch, {"issues": [], "isLast": True})

    await adapter.JiraAdapter().find_issues(text='he said "ship it" OR project = OTHER')

    jql = _sent(calls[0])["jql"]
    assert jql == 'project = "PROJ" AND text ~ "he said \\"ship it\\" OR project = OTHER"', jql
    assert jql.count('project = "PROJ"') == 1, f"an unescaped quote widened the search: {jql!r}"


@pytest.mark.anyio
async def test_find_issues_bounds_the_page_size(credentials, monkeypatch):
    calls = _transport(monkeypatch, {"issues": [], "isLast": True})
    await adapter.JiraAdapter().find_issues(limit=100_000)
    assert _sent(calls[0])["maxResults"] == adapter.RESULT_CEILING, "an unbounded page size must be clamped"

    with pytest.raises(TrackerError, match="positive"):
        await adapter.JiraAdapter().find_issues(limit=0)
    assert len(calls) == 1, "a nonsensical limit must fail before the search runs"


@pytest.mark.anyio
async def test_a_search_with_no_project_and_no_parent_refuses_rather_than_reading_unbounded(credentials, monkeypatch):
    """The project scope is optional so the child search can drop it; an empty JQL is not the fallback."""
    calls = _transport(monkeypatch, {"issues": [], "isLast": True})

    with pytest.raises(TrackerError, match="neither project nor parent"):
        await adapter.JiraAdapter()._search()
    assert calls == [], "an unscoped search must fail before it is sent"


@pytest.mark.anyio
async def test_a_status_or_text_filter_alone_does_not_bound_a_search(credentials, monkeypatch):
    """A filter that is neither `project` nor `parent` still leaves the query unbounded to one board
    or one issue's children, so it must refuse just like the no-filter-at-all case."""
    calls = _transport(monkeypatch, {"issues": [], "isLast": True})

    with pytest.raises(TrackerError, match="neither project nor parent"):
        await adapter.JiraAdapter()._search(status="ready", text="incident")
    assert calls == [], "a status/text-only search must fail before it is sent"


@pytest.mark.anyio
async def test_a_search_item_agrees_with_the_full_read_of_the_same_issue(credentials, monkeypatch):
    """The two verbs must describe one issue identically; pinned here rather than left to inspection."""
    _transport(monkeypatch, SEARCH_PAGE)
    item = (await adapter.JiraAdapter().find_issues())["issues"][0]
    _transport(monkeypatch, ISSUE, THREAD)
    full = await adapter.JiraAdapter().get_issue("PROJ-7")

    assert set(item) < set(full), f"a search item's keys must be a subset of a read's: {sorted(item)}"
    assert set(item) == {"id", "title", "status", "type", "parent", "labels", "url"}, sorted(item)
    differing = {k: (item[k], full[k]) for k in item if item[k] != full[k]}
    assert not differing, f"the two verbs disagree about the same issue: {differing}"


@pytest.mark.anyio
async def test_statuses_that_share_a_column_read_filter_and_move_through_it(credentials, monkeypatch):
    resolved = adapter.config.get
    monkeypatch.setattr(
        adapter.config,
        "get",
        lambda path, *, default=None: "In Review" if path == "columns.in_progress" else resolved(path, default=default),
    )
    shared = {"status": "in-progress", "status_also": ["in-review"]}
    calls = _transport(monkeypatch, SEARCH_PAGE)
    [found] = (await adapter.JiraAdapter().find_issues(status="in-review"))["issues"]
    assert 'status = "In Review"' in _sent(calls[0])["jql"], calls
    assert {k: found[k] for k in shared} == shared, found

    _transport(monkeypatch, ISSUE, THREAD)
    read = await adapter.JiraAdapter().get_issue("PROJ-7")
    assert {k: read[k] for k in shared} == shared, read

    _transport(monkeypatch, TRANSITIONS, (204, None), {"fields": {"status": {"name": "In Review"}}})
    moved = await adapter.JiraAdapter().set_status("PROJ-7", "in-progress")
    assert moved == {"id": "PROJ-7", "status": "in-progress", "native": "In Review"}, moved


@pytest.mark.anyio
async def test_set_status_matches_the_transition_target_not_the_transition_name(credentials, monkeypatch):
    """`to.name` is the column a transition reaches; the transition's own name is decoration."""
    calls = _transport(monkeypatch, TRANSITIONS, (204, None), STATUS_READ)

    result = await adapter.JiraAdapter().set_status("PROJ-7", "in-progress")

    assert [(c["method"], c["url"]) for c in calls] == [
        ("GET", f"{BASE}/issue/PROJ-7/transitions"),
        ("POST", f"{BASE}/issue/PROJ-7/transitions"),
        ("GET", f"{BASE}/issue/PROJ-7?fields=status"),
    ], calls
    assert _sent(calls[1]) == {"transition": {"id": "31"}}, (
        f"matched the wrong transition: {_sent(calls[1])} — 6 is merely NAMED 'In Progress', 31 reaches it"
    )
    assert result == {"id": "PROJ-7", "status": "in-progress", "native": "In Progress"}


@pytest.mark.anyio
async def test_set_status_fails_loudly_listing_what_is_reachable(credentials, monkeypatch):
    calls = _transport(monkeypatch, TRANSITIONS, STATUS_READ)
    with pytest.raises(TrackerError) as failure:
        await adapter.JiraAdapter().set_status("PROJ-7", "done")
    assert "Closed" in str(failure.value), "the failure must name the column that was asked for"
    assert "In Review" in str(failure.value), f"the reachable targets are the actionable part: {failure.value}"
    assert [c["method"] for c in calls] == ["GET", "GET"], "an unreachable target must not be attempted blind"


@pytest.mark.anyio
@pytest.mark.parametrize("listing", [TRANSITIONS, {"transitions": []}], ids=["some", "none"])
async def test_set_status_already_in_the_target_column_is_a_no_op(credentials, monkeypatch, listing):
    """With its column unset, ready-to-spec is the backlog column a new issue already sits in, and many
    workflows have no self-transition to it, or no transition out of it at all."""
    calls = _transport(monkeypatch, listing, {"fields": {"status": {"name": "Created"}}})

    result = await adapter.JiraAdapter().set_status("PROJ-7", "ready-to-spec")

    assert [c["method"] for c in calls] == ["GET", "GET"], f"no transition should be sent: {calls}"
    assert result == {"id": "PROJ-7", "status": "ready-to-spec", "native": "Created"}


@pytest.mark.anyio
async def test_set_status_refuses_a_malformed_transition_listing(credentials, monkeypatch):
    _transport(monkeypatch, {"transitions": "Done"})
    with pytest.raises(TrackerError, match="no transitions"):
        await adapter.JiraAdapter().set_status("PROJ-7", "done")


@pytest.mark.anyio
async def test_set_status_fails_when_the_issue_did_not_actually_move(credentials, monkeypatch):
    """A workflow can accept the POST and leave the issue where it was; that is not a success."""
    _transport(monkeypatch, TRANSITIONS, (204, None), {"fields": {"status": {"name": "In Review"}}})
    with pytest.raises(TrackerError, match="treat the move as failed"):
        await adapter.JiraAdapter().set_status("PROJ-7", "in-progress")


@pytest.mark.anyio
async def test_assign_reads_the_account_once_and_reuses_it(credentials, monkeypatch):
    calls = _transport(monkeypatch, MYSELF_BODY, (204, None))
    jira = adapter.JiraAdapter()

    first = await jira.assign("PROJ-7")
    second = await jira.assign("PROJ-8")

    assert [c["url"] for c in calls if c["url"] == MYSELF] == [MYSELF], (
        f"the account id must be cached per instance, got {[c['url'] for c in calls]}"
    )
    assert [(c["method"], c["url"]) for c in calls[1:]] == [
        ("PUT", f"{BASE}/issue/PROJ-7/assignee"),
        ("PUT", f"{BASE}/issue/PROJ-8/assignee"),
    ], calls
    assert _sent(calls[1]) == {"accountId": MYSELF_BODY["accountId"]}
    assert first == {"id": "PROJ-7", "assignee": MYSELF_BODY["accountId"]}
    assert second["id"] == "PROJ-8"


@pytest.mark.anyio
async def test_a_claim_leaves_an_issue_somebody_else_owns_alone_and_names_them(credentials, monkeypatch):
    owner = {"accountId": "someone-else", "displayName": "Sam Other"}
    calls = _transport(monkeypatch, MYSELF_BODY, {"fields": {"assignee": owner}})
    assert await adapter.JiraAdapter().assign("PROJ-7", unless_taken=True) == {
        "id": "PROJ-7",
        "taken_by": ["Sam Other"],
    }
    assert [c["method"] for c in calls] == ["GET", "GET"], "nothing is written"


@pytest.mark.anyio
@pytest.mark.parametrize("owner", [None, {"accountId": MYSELF_BODY["accountId"]}])
async def test_a_claim_assigns_an_issue_nobody_or_this_account_owns(credentials, monkeypatch, owner):
    calls = _transport(monkeypatch, MYSELF_BODY, {"fields": {"assignee": owner}}, (204, None))
    claimed = await adapter.JiraAdapter().assign("PROJ-7", unless_taken=True)
    assert claimed == {"id": "PROJ-7", "assignee": MYSELF_BODY["accountId"]}
    assert calls[-1]["method"] == "PUT"


@pytest.mark.anyio
async def test_assign_refuses_anyone_but_the_authenticated_account(credentials, monkeypatch):
    """Silently self-assigning instead would land the work on the wrong person's board."""
    calls = _transport(monkeypatch, MYSELF_BODY)
    with pytest.raises(TrackerError, match="only self-assignment"):
        await adapter.JiraAdapter().assign("PROJ-7", "someone.else@example.com")
    assert calls == [], "an unsupported assignee must fail before anything is written"


@pytest.mark.anyio
async def test_link_parent_writes_the_parent_field(credentials, monkeypatch):
    calls = _transport(monkeypatch, (204, None))
    result = await adapter.JiraAdapter().link_parent("PROJ-7", "PROJ-1")
    assert (calls[0]["method"], calls[0]["url"]) == ("PUT", f"{BASE}/issue/PROJ-7"), calls
    assert _sent(calls[0]) == {"fields": {"parent": {"key": "PROJ-1"}}}
    assert result == {"id": "PROJ-7", "parent": "PROJ-1"}


@pytest.mark.anyio
async def test_add_dependency_posts_the_blocker_inward_and_reads_the_link_back(credentials, monkeypatch):
    calls = _transport(monkeypatch, (201, None), LINK_CONFIRMED)

    result = await adapter.JiraAdapter().add_dependency("PROJ-7", "PROJ-5")

    assert (calls[0]["method"], calls[0]["url"]) == ("POST", f"{BASE}/issueLink"), calls
    assert _sent(calls[0]) == {
        "type": {"name": "Blocks"},
        "inwardIssue": {"key": "PROJ-5"},
        "outwardIssue": {"key": "PROJ-7"},
    }, f"the blocker belongs on the inward end in Jira's model: {_sent(calls[0])}"
    assert calls[1]["url"] == f"{BASE}/issue/PROJ-5?fields=issuelinks", "the link is read back from the blocker"
    assert result == {"id": "PROJ-7", "blocked_by": "PROJ-5", "verified": True}


@pytest.mark.anyio
@pytest.mark.parametrize(
    "verification",
    [
        {"fields": {"issuelinks": []}},
        {"fields": {"issuelinks": [{"type": {"name": "Blocks"}, "inwardIssue": {"key": "PROJ-7"}}]}},
        {"fields": {"issuelinks": [{"type": {"name": "Relates"}, "outwardIssue": {"key": "PROJ-7"}}]}},
    ],
    ids=["no-link", "reversed-link", "wrong-type"],
)
async def test_add_dependency_fails_when_the_direction_is_not_confirmed(credentials, monkeypatch, verification):
    """A reversed link reads as plausible forever after, so an unconfirmed one is a failure."""
    _transport(monkeypatch, (201, None), verification)
    with pytest.raises(TrackerError, match="direction not confirmed"):
        await adapter.JiraAdapter().add_dependency("PROJ-7", "PROJ-5")


@pytest.mark.anyio
@pytest.mark.parametrize(
    "unrelated",
    [
        {"type": {"name": "Blocks"}, "outwardIssue": {}},
        {"type": {"name": "Blocks"}, "outwardIssue": {"key": {"nested": 1}}},
        {"type": {}},
        {"type": {"name": "Relates"}},
        "not a link object",
    ],
    # `unreadable-type` and `other-type` leave `_linked` by different routes: a `type` with no `name`
    # reaches the strict gate, a well-formed `Relates` exits through the ordinary Blocks filter
    ids=["unaddressable", "nested-key", "unreadable-type", "other-type", "not-an-object"],
)
async def test_add_dependency_is_not_failed_by_an_unrelated_malformed_link(credentials, monkeypatch, unrelated):
    """The POST has already landed by the verification read, so drift in another link must not fail it.

    Raising over the whole list reported failure for a link that really was created, with no indication it
    existed — which invites a retry that creates a second one. The verification only needs the entry it just
    wrote, so an entry it cannot parse is simply not that entry.
    """
    confirming = {"type": {"name": "Blocks"}, "outwardIssue": {"key": "PROJ-7"}}
    _transport(monkeypatch, (201, None), {"fields": {"issuelinks": [unrelated, confirming]}})

    result = await adapter.JiraAdapter().add_dependency("PROJ-7", "PROJ-5")

    assert result == {"id": "PROJ-7", "blocked_by": "PROJ-5", "verified": True}


@pytest.mark.anyio
async def test_get_issue_still_refuses_the_malformed_link_add_dependency_tolerates(credentials, monkeypatch):
    """The tolerance above is scoped to the write's own verification, not granted to the general read."""
    unrelated = {"type": {"name": "Blocks"}, "inwardIssue": {"key": {"nested": 1}}}
    _transport(monkeypatch, {**ISSUE, "fields": {**ISSUE["fields"], "issuelinks": [unrelated]}}, THREAD)

    with pytest.raises(TrackerError, match="issuelinks"):
        await adapter.JiraAdapter().get_issue("PROJ-7")


def _link(link_id: str | None, side: str, key: str, name: str = "Blocks") -> dict:
    return {"type": {"name": name}, side: {"key": key}, **({"id": link_id} if link_id else {})}


OTHER_LINKS = [
    _link("1", "outwardIssue", "PROJ-5"),
    _link("2", "inwardIssue", "PROJ-5", "Relates"),
    _link("3", "inwardIssue", "PROJ-6"),
]
"""The reverse link, a link of another type and another blocker: none of them is PROJ-5 blocking PROJ-7."""


@pytest.mark.anyio
@pytest.mark.parametrize("blocker", ["PROJ-5", "proj-5"])
async def test_remove_dependency_deletes_each_link_of_that_blocker_and_no_other(credentials, monkeypatch, blocker):
    there = [*OTHER_LINKS, _link("4", "inwardIssue", "PROJ-5"), _link("5", "inwardIssue", "PROJ-5")]
    reads = [{"fields": {"issuelinks": links}} for links in (there, OTHER_LINKS)]
    calls = _transport(monkeypatch, reads[0], (204, None), (204, None), reads[1])

    result = await adapter.JiraAdapter().remove_dependency("PROJ-7", blocker)

    read = ("GET", f"{BASE}/issue/PROJ-7?fields=issuelinks")
    deletes = [("DELETE", f"{BASE}/issueLink/{link_id}") for link_id in ("4", "5")]
    assert [(call["method"], call["url"]) for call in calls] == [read, *deletes, read]
    assert result == {"id": "PROJ-7", "blocked_by": blocker, "verified": True, "removed": True}


@pytest.mark.anyio
@pytest.mark.parametrize("links", [None, [], OTHER_LINKS], ids=["no-field", "none", "others"])
async def test_remove_dependency_writes_nothing_when_the_link_is_not_there(credentials, monkeypatch, links):
    calls = _transport(monkeypatch, {"fields": {"issuelinks": links}})

    result = await adapter.JiraAdapter().remove_dependency("PROJ-7", "PROJ-5")

    assert result == {"id": "PROJ-7", "blocked_by": "PROJ-5", "verified": True, "removed": False}
    assert [call["method"] for call in calls] == ["GET"]


@pytest.mark.anyio
@pytest.mark.parametrize(
    "unreadable",
    [
        {"type": {}},
        {"type": {"name": "Blocks"}, "inwardIssue": {}},
        {"id": "9", "type": {"name": "Blocks"}, "inwardIssue": {"id": "10005"}},
        _link(None, "inwardIssue", "PROJ-5"),
        "not a link object",
    ],
    ids=["no-type", "no-blocker", "blocker-without-key", "no-link-id", "not-an-object"],
)
async def test_remove_dependency_deletes_nothing_while_a_link_cannot_be_read(credentials, monkeypatch, unreadable):
    """The entry that cannot be read could be the link, so neither a delete nor `removed: false` is safe."""
    links = [_link("4", "inwardIssue", "PROJ-5"), unreadable]
    calls = _transport(monkeypatch, {"fields": {"issuelinks": links}})

    with pytest.raises(TrackerError, match="issuelinks"):
        await adapter.JiraAdapter().remove_dependency("PROJ-7", "PROJ-5")

    assert [call["method"] for call in calls] == ["GET"]


@pytest.mark.anyio
async def test_remove_dependency_fails_when_the_link_is_still_there(credentials, monkeypatch):
    there = {"fields": {"issuelinks": [_link("4", "inwardIssue", "PROJ-5")]}}
    _transport(monkeypatch, there, (204, None), there)

    with pytest.raises(TrackerError, match="still blocks PROJ-7"):
        await adapter.JiraAdapter().remove_dependency("PROJ-7", "PROJ-5")


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("label", "expected"),
    [("shipyard", ["decomposed", "shipyard"]), ("decomposed", ["decomposed"])],
    ids=["new-label", "already-present"],
)
async def test_add_label_writes_back_the_union_of_the_existing_labels(credentials, monkeypatch, label, expected):
    calls = _transport(monkeypatch, LABELS_READ, (204, None))

    result = await adapter.JiraAdapter().add_label("PROJ-7", label)

    assert calls[0]["url"] == f"{BASE}/issue/PROJ-7?fields=labels", calls[0]["url"]
    assert _sent(calls[1]) == {"fields": {"labels": expected}}, (
        f"Jira replaces the whole field, so a write that is not the union deletes labels: {_sent(calls[1])}"
    )
    assert result == {"id": "PROJ-7", "labels": expected}


@pytest.mark.anyio
async def test_add_label_refuses_to_write_back_a_labels_field_it_cannot_read(credentials, monkeypatch):
    _transport(monkeypatch, {"fields": {"labels": [{"name": "decomposed"}]}}, (204, None))
    with pytest.raises(TrackerError, match="not a list of strings"):
        await adapter.JiraAdapter().add_label("PROJ-7", "shipyard")


@pytest.mark.anyio
async def test_post_comment_sends_lists_and_code_as_rich_text_nodes(credentials, monkeypatch):
    """The named verification obligation: the node classes a client-side parser drops must survive."""
    calls = _transport(monkeypatch, (201, {"id": "20001"}))

    result = await adapter.JiraAdapter().post_comment("PROJ-7", RICH_TEXT)

    assert (calls[0]["method"], calls[0]["url"]) == ("POST", f"{BASE}/issue/PROJ-7/comment"), calls
    types = [node.get("type") for node in _sent(calls[0])["body"]["content"]]
    assert {"bulletList", "codeBlock"} <= set(types), f"nodes dropped on the way to Jira: {types}"
    assert result == {
        "id": "PROJ-7",
        "comment_id": "20001",
        "url": f"https://{FAKE_SITE}/browse/PROJ-7?focusedCommentId=20001",
    }


@pytest.mark.anyio
async def test_a_comment_that_returns_no_id_is_not_reported_as_posted(credentials, monkeypatch):
    _transport(monkeypatch, (201, {"self": "https://example/comment"}))
    with pytest.raises(TrackerError, match="no id"):
        await adapter.JiraAdapter().post_comment("PROJ-7", "log")


TYPE_READ = {"fields": {"issuetype": {"name": "Epic"}}}
CONTENT_URL = f"{BASE}/attachment/content/10501"


@pytest.mark.anyio
async def test_type_convert_writes_the_native_type_and_reads_it_back(credentials, monkeypatch):
    calls = _transport(monkeypatch, (204, None), TYPE_READ)

    converted = await adapter.JiraAdapter().type_convert("PROJ-7", "epic")

    assert [(c["method"], c["url"]) for c in calls] == [
        ("PUT", f"{BASE}/issue/PROJ-7"),
        ("GET", f"{BASE}/issue/PROJ-7?fields=issuetype"),
    ], calls
    assert _sent(calls[0]) == {"fields": {"issuetype": {"name": "Epic"}}}, (
        f"the canonical token must reach Jira as its native name: {_sent(calls[0])}"
    )
    assert converted == {"id": "PROJ-7", "type": "epic", "native": "Epic"}


@pytest.mark.anyio
async def test_type_convert_fails_naming_the_type_a_restricted_workflow_left_in_place(credentials, monkeypatch):
    """A workflow can accept the field write and leave the type where it was; that is not a conversion."""
    _transport(monkeypatch, (204, None), {"fields": {"issuetype": {"name": "Task"}}})

    with pytest.raises(TrackerError) as failure:
        await adapter.JiraAdapter().type_convert("PROJ-7", "epic")

    assert "still reads type 'Task'" in str(failure.value), (
        f"the failure must name the type the issue actually carries: {failure.value}"
    )


@pytest.mark.anyio
async def test_type_convert_refuses_an_unknown_canonical_token_before_it_writes(credentials, monkeypatch):
    """The seam takes canonical tokens, so an unmappable one must not reach Jira as a native name."""
    calls = _transport(monkeypatch, (204, None))

    with pytest.raises(TrackerError, match="unknown canonical type"):
        await adapter.JiraAdapter().type_convert("PROJ-7", "story")

    assert calls == [], "an unmappable type must fail before the field is written"


@pytest.mark.anyio
async def test_attachment_download_fetches_the_resolved_content_url_and_writes_the_bytes(
    credentials, monkeypatch, tmp_path
):
    calls = _transport(monkeypatch, _attachments(_attachment()), (200, ARTIFACT_BYTES))
    destination = tmp_path / "downloaded.txt"

    got = await adapter.JiraAdapter().attachment_download("PROJ-7", ARTIFACT_NAME, destination)

    assert [(c["method"], c["url"]) for c in calls] == [
        ("GET", f"{BASE}/issue/PROJ-7?fields=attachment"),
        ("GET", CONTENT_URL),
    ], calls
    assert calls[1]["binary"] is True, "the content URL answers bytes behind a redirect, not JSON"
    assert destination.read_bytes() == ARTIFACT_BYTES, "the artifact must reach disk byte for byte"
    assert got == {
        "issue": "PROJ-7",
        "filename": ARTIFACT_NAME,
        "id": "10501",
        "bytes": len(ARTIFACT_BYTES),
        "path": str(destination),
    }


@pytest.mark.anyio
async def test_a_destination_that_cannot_be_written_reaches_the_caller_as_a_tracker_error(
    credentials, monkeypatch, tmp_path
):
    """Every other failure in this verb is a `TrackerError`; the write was the one raising raw `OSError`.

    A caller of a tracker verb handles `TrackerError`, so a bare `FileNotFoundError` out of the write
    crossed the seam as something nothing above it catches — the download's only unwrapped failure path.
    """
    _transport(monkeypatch, _attachments(_attachment()), (200, ARTIFACT_BYTES))
    destination = tmp_path / "no-such-directory" / "downloaded.txt"

    with pytest.raises(TrackerError, match="could not be written to"):
        await adapter.JiraAdapter().attachment_download("PROJ-7", ARTIFACT_NAME, destination)


@pytest.mark.anyio
async def test_an_attachment_with_no_content_url_is_refused_rather_than_written_as_an_empty_file(
    credentials, monkeypatch, tmp_path
):
    """A zero-byte file on disk reads exactly like an artifact that was never uploaded."""
    _transport(monkeypatch, _attachments(_attachment(content="")))
    destination = tmp_path / "downloaded.txt"

    with pytest.raises(TrackerError, match="no content URL"):
        await adapter.JiraAdapter().attachment_download("PROJ-7", ARTIFACT_NAME, destination)

    assert not destination.exists(), "a failed download must leave nothing behind that reads as an artifact"


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("field", "wanted", "count"),
    [
        (_attachments(_attachment("10501"), _attachment("10502")), ARTIFACT_NAME, "2 attachments"),
        (_attachments(_attachment("10501")), "other.txt", "0 attachments"),
        (_attachments(_attachment("10501")), "361ac3da-86af-49f7-8d72-edb54f949ee1", "media id, not an attachment id"),
    ],
    ids=["ambiguous-filename", "absent-filename", "comment-media-id"],
)
async def test_a_name_matching_other_than_exactly_one_attachment_is_refused(
    credentials, monkeypatch, field, wanted, count, tmp_path
):
    """Jira lets one issue carry two files with one name, so a filename is not a key.

    Picking either would download an arbitrary one of two transcripts, so the ambiguity is reported
    with the ids a caller can name instead — and an absent name fails the same way rather than
    reading as a successful no-op.
    """
    calls = _transport(monkeypatch, field)

    with pytest.raises(TrackerError) as failure:
        await adapter.JiraAdapter().attachment_download("PROJ-7", wanted, tmp_path / "downloaded.txt")

    message = str(failure.value)
    assert count in message, f"the failure must say how many matched: {message}"
    assert "id=10501" in message, f"the candidates are the actionable part of the failure: {message}"
    assert len(calls) == 1, "an unresolved name must not lead to a download"


@pytest.mark.anyio
async def test_an_attachment_id_names_one_of_two_uploads_sharing_a_filename(credentials, monkeypatch, tmp_path):
    calls = _transport(
        monkeypatch, _attachments(_attachment("10501"), _attachment("10502")), (200, b"the second upload")
    )

    got = await adapter.JiraAdapter().attachment_download("PROJ-7", "10502", tmp_path / "downloaded.txt")

    assert calls[1]["url"] == f"{BASE}/attachment/content/10502", (
        f"the id must select the attachment, not the first namesake: {calls[1]['url']}"
    )
    assert got["id"] == "10502", got


@pytest.mark.anyio
async def test_two_uploads_of_one_filename_are_told_apart_by_id_through_the_tools(credentials, monkeypatch, tmp_path):
    entries: list[dict] = []
    contents: dict[str, bytes] = {}

    def handler(request: httpx2.Request) -> httpx2.Response:
        url = str(request.url)
        if request.method == "POST" and url == f"{BASE}/issue/PROJ-7/attachments":
            head, _, rest = request.content.partition(b"\r\n\r\n")
            named = re.search(r'filename="([^"]+)"', head.decode())
            assert named is not None, head
            entry = _attachment(str(10501 + len(entries)), named[1])
            entries.append(entry)
            contents[entry["content"]] = rest.partition(b"\r\n--")[0]
            return httpx2.Response(200, json=[entry])
        if url == f"{BASE}/issue/PROJ-7?fields=attachment":
            return httpx2.Response(200, json=_attachments(*entries))
        return httpx2.Response(200, content=contents[url])

    monkeypatch.setattr(server.tracker, "adapter", adapter.JiraAdapter)
    monkeypatch.setattr(adapter, "request", partial(adapter.request, transport=httpx2.MockTransport(handler)))
    await check_two_uploads_of_one_filename("PROJ-7", ("10501", "10502"), tmp_path)


@pytest.mark.anyio
async def test_an_attachment_still_on_the_issue_after_a_204_is_a_failed_replace(credentials, monkeypatch, artifact):
    """The 204 says Jira accepted the delete; only the re-read says the old file is off the issue.

    Driven through `attachment_update` because the shared `_delete_attachment` verification this pins has
    no other public caller: there is no standalone delete verb on the seam.
    """
    echoed = [{"id": "10999", "filename": ARTIFACT_NAME}]
    _transport(monkeypatch, _attachments(_attachment()), echoed, (204, None), _attachments(_attachment()))

    with pytest.raises(TrackerError, match="still on PROJ-7"):
        await adapter.JiraAdapter().attachment_update("PROJ-7", artifact)


@pytest.mark.anyio
async def test_attachment_update_uploads_first_then_deletes_every_namesake(credentials, monkeypatch, artifact):
    """The order is the safety: the old artifact only goes once the new one is confirmed on the issue."""
    echoed = [{"id": "10999", "filename": ARTIFACT_NAME, "size": 16, "created": "2026-08-01T00:00:00.000+0000"}]
    other = _attachment("10502", filename="unrelated.txt")
    calls = _transport(monkeypatch, _attachments(_attachment("10501"), other), echoed, (204, None), _attachments(other))

    replaced = await adapter.JiraAdapter().attachment_update("PROJ-7", artifact)

    assert [(c["method"], c["url"]) for c in calls] == [
        ("GET", f"{BASE}/issue/PROJ-7?fields=attachment"),
        ("POST", f"{BASE}/issue/PROJ-7/attachments"),
        ("DELETE", f"{BASE}/attachment/10501"),
        ("GET", f"{BASE}/issue/PROJ-7?fields=attachment"),
    ], f"the upload comes first, and only the namesake may then be deleted: {calls}"
    assert replaced == {
        "issue": "PROJ-7",
        "filename": ARTIFACT_NAME,
        "id": "10999",
        "size": 16,
        "created": "2026-08-01T00:00:00.000+0000",
        "replaced": 1,
    }


@pytest.mark.anyio
async def test_attachment_update_replaces_every_namesake_when_two_share_the_filename(
    credentials, monkeypatch, artifact
):
    """Unlike GitHub (which refuses an ambiguous match), Jira has no id to disambiguate by and no
    single-attachment 'replace' primitive, so every namesake is deleted, not just the first found."""
    echoed = [{"id": "10999", "filename": ARTIFACT_NAME, "size": 16, "created": "2026-08-01T00:00:00.000+0000"}]
    first, second = _attachment("10501"), _attachment("10503")
    other = _attachment("10502", filename="unrelated.txt")
    calls = _transport(
        monkeypatch,
        _attachments(first, other, second),
        echoed,
        (204, None),
        _attachments(other, second),
        (204, None),
        _attachments(other),
    )

    replaced = await adapter.JiraAdapter().attachment_update("PROJ-7", artifact)

    assert [(c["method"], c["url"]) for c in calls] == [
        ("GET", f"{BASE}/issue/PROJ-7?fields=attachment"),
        ("POST", f"{BASE}/issue/PROJ-7/attachments"),
        ("DELETE", f"{BASE}/attachment/10501"),
        ("GET", f"{BASE}/issue/PROJ-7?fields=attachment"),
        ("DELETE", f"{BASE}/attachment/10503"),
        ("GET", f"{BASE}/issue/PROJ-7?fields=attachment"),
    ], f"both namesakes must be deleted, each verified gone before the next: {calls}"
    assert replaced["replaced"] == 2, f"two namesakes existed, so both must be counted: {replaced}"


@pytest.mark.anyio
async def test_attachment_update_uploads_a_first_artifact_without_deleting_anything(credentials, monkeypatch, artifact):
    calls = _transport(monkeypatch, _attachments(), [{"id": "10999", "filename": ARTIFACT_NAME}])

    replaced = await adapter.JiraAdapter().attachment_update("PROJ-7", artifact)

    assert [c["method"] for c in calls] == ["GET", "POST"], f"nothing existed to delete: {calls}"
    assert replaced["replaced"] == 0, "replacing nothing is a normal first upload, not a failure"


@pytest.mark.anyio
async def test_attachment_update_refuses_a_missing_file_before_it_deletes_the_old_one(
    credentials, monkeypatch, tmp_path
):
    """Deleting first and failing to upload leaves the issue with no artifact at all."""
    calls = _transport(monkeypatch, _attachments(_attachment()), (204, None))

    with pytest.raises(TrackerError, match="attachment not found"):
        await adapter.JiraAdapter().attachment_update("PROJ-7", tmp_path / ARTIFACT_NAME)

    assert calls == [], "the source file must be checked before anything is deleted"


@pytest.mark.anyio
async def test_an_upload_that_fails_leaves_the_previous_artifact_on_the_issue(credentials, monkeypatch, artifact):
    """A refused upload must cost the issue nothing, which only the upload-first order can promise.

    The one refusal that cannot be made before the request: a timeout, a 413, a permission change on the
    upload itself. Deleting first left the issue with no artifact at all — worse than a stale transcript.
    """
    calls = _transport(
        monkeypatch, _attachments(_attachment("10501")), TrackerError("HTTP 413 from POST /attachments: too large")
    )

    with pytest.raises(TrackerError, match="HTTP 413"):
        await adapter.JiraAdapter().attachment_update("PROJ-7", artifact)

    assert [c["method"] for c in calls] == ["GET", "POST"], f"the upload must be attempted before any delete: {calls}"
    assert not any(c["method"] == "DELETE" for c in calls), (
        f"the previous artifact was deleted for an upload that never landed: {calls}"
    )


@pytest.mark.anyio
async def test_a_binary_fetch_follows_the_redirect_and_drops_the_credential_crossing_it():
    """An attachment's content URL answers a redirect to media storage, which one call path follows.

    The storage URL is a different origin carrying its own pre-signed query, so httpx2 strips
    `Authorization` — asserted rather than assumed, because the flag that follows the redirect is the flag
    that would otherwise forward the token to another host. The default is pinned too: a 302 is a failure.
    """
    signed = "https://media.example.net/file/abc/binary?token=presigned"
    seen: list[tuple[str, str | None]] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append((str(request.url), request.headers.get("authorization")))
        if str(request.url) == signed:
            return httpx2.Response(200, content=ARTIFACT_BYTES)
        return httpx2.Response(302, headers={"Location": signed})

    auth = "Basic " + base64.b64encode(f"{FAKE_EMAIL}:{FAKE_TOKEN}".encode()).decode()
    answer = await adapter.request("GET", CONTENT_URL, auth, transport=httpx2.MockTransport(handler), binary=True)

    assert answer == (200, ARTIFACT_BYTES), f"the bytes must come back unparsed: {answer}"
    assert [url for url, _ in seen] == [CONTENT_URL, signed], f"the redirect was not followed: {seen}"
    assert seen[1][1] is None, "the credential must not cross to the storage host the redirect names"

    with pytest.raises(TrackerError, match="HTTP 302"):
        await adapter.request("GET", CONTENT_URL, auth, transport=httpx2.MockTransport(handler))


VERB_CALLS = [
    ("create_issue", lambda a: a.create_issue("task", "T", "body"), [(201, {"key": "PROJ-7"})]),
    ("get_issue", lambda a: a.get_issue("PROJ-7"), [ISSUE, THREAD]),
    ("read_comments", lambda a: a.read_comments("PROJ-7"), [ISSUE, THREAD]),
    ("update_issue", lambda a: a.update_issue("PROJ-7", "body", "T"), [(204, None)]),
    (
        "add_line",
        lambda a: a.add_line("PROJ-7", "Epic: one"),
        [
            {"fields": {"description": None}},
            (204, None),
            {"fields": {"description": adf.markdown_to_adf("Epic: one")}},
        ],
    ),
    ("find_issues", lambda a: a.find_issues(status="done"), [SEARCH_PAGE]),
    ("set_status", lambda a: a.set_status("PROJ-7", "in-progress"), [TRANSITIONS, (204, None), STATUS_READ]),
    ("assign", lambda a: a.assign("PROJ-7"), [MYSELF_BODY, (204, None)]),
    ("link_parent", lambda a: a.link_parent("PROJ-7", "PROJ-1"), [(204, None)]),
    ("add_dependency", lambda a: a.add_dependency("PROJ-7", "PROJ-5"), [(201, None), LINK_CONFIRMED]),
    (
        "remove_dependency",
        lambda a: a.remove_dependency("PROJ-7", "PROJ-5"),
        [
            {"fields": {"issuelinks": [_link("4", "inwardIssue", "PROJ-5")]}},
            (204, None),
            {"fields": {"issuelinks": []}},
        ],
    ),
    ("add_label", lambda a: a.add_label("PROJ-7", "shipyard"), [LABELS_READ, (204, None)]),
    ("post_comment", lambda a: a.post_comment("PROJ-7", "log"), [(201, {"id": "20001"})]),
    ("type_convert", lambda a: a.type_convert("PROJ-7", "epic"), [(204, None), TYPE_READ]),
]
"""Every method that needs no path on disk, with just enough canned responses to complete.

The two attachment verbs taking a `Path` are covered by their own tests above instead: this sweep is
about the credential and stdout, and both of those verbs reach the transport through the same upload and
download paths the entries here already drive."""


@pytest.mark.anyio
@pytest.mark.parametrize(("verb", "call", "responses"), VERB_CALLS, ids=[v[0] for v in VERB_CALLS])
async def test_no_verb_leaks_the_credential_or_writes_to_stdout(
    credentials, monkeypatch, capsys, verb, call, responses
):
    calls = _transport(monkeypatch, *responses)

    result = await call(adapter.JiraAdapter())

    assert FAKE_TOKEN not in json.dumps(result), f"{verb} handed the credential back to its caller"
    assert capsys.readouterr().out == "", f"{verb} wrote to stdout, which carries JSON-RPC frames"
    for one in calls:
        assert FAKE_TOKEN not in one["url"], f"{verb} put the credential in a URL"
        assert FAKE_TOKEN not in json.dumps(one["headers"]), f"{verb} put the credential in a non-auth header"
        assert one["data"] is None or FAKE_TOKEN.encode() not in one["data"], f"{verb} put the credential in a body"
        assert one["auth"].startswith("Basic "), f"{verb} did not authenticate through the header: {one['auth']}"


# ---- in-process rich-text conversion ------------------------------------------------------------
#
# Lists and code blocks are the node classes a client-side Markdown parser drops silently (upstream bug
# atlassian/homebrew-acli#45), so the round trip asserts those nodes exist going out and their content
# survives coming back, rather than asserting the whole document: the converter's cosmetic spacing is not
# a contract, the surviving content is.

RICH_TEXT = """Intro paragraph.

- alpha
- beta

1. first
2. second

```python
def f(x):
    return x + 1
```
"""

CODE_BODY = "def f(x):\n    return x + 1"


def test_lists_and_code_blocks_survive_the_round_trip(capsys):
    doc = adf.markdown_to_adf(RICH_TEXT)

    types = [node.get("type") for node in doc["content"]]
    assert {"bulletList", "orderedList", "codeBlock"} <= set(types), f"nodes dropped on the way out: {types}"
    code = next(node for node in doc["content"] if node["type"] == "codeBlock")
    assert code["attrs"]["language"] == "python", f"the code block lost its language: {code.get('attrs')}"
    assert code["content"][0]["text"] == CODE_BODY, f"the code block body was altered: {code['content'][0]['text']!r}"

    markdown = adf.adf_to_markdown(doc)
    for item in ("alpha", "beta", "first", "second"):
        assert item in markdown, f"list item {item!r} was dropped coming back: {markdown!r}"
    assert CODE_BODY in markdown, f"the code block body was dropped coming back: {markdown!r}"
    assert "adf=" not in markdown, "the read path must not leak tracker-native markup into Markdown"
    assert capsys.readouterr().out == "", "nothing here may write to stdout: it carries JSON-RPC frames"


def test_a_second_pass_changes_nothing():
    """Comments get read, edited and written back, so conversion must reach a fixed point."""
    once = adf.adf_to_markdown(adf.markdown_to_adf(RICH_TEXT))
    twice = adf.adf_to_markdown(adf.markdown_to_adf(once))
    assert once == twice, f"conversion is not idempotent:\n{once!r}\n{twice!r}"


def _paragraph_texts(node: dict) -> list[str]:
    """What each paragraph under `node` says. A converter may keep a no-break space or not, so each reads as one."""
    if node.get("type") == "paragraph":
        return [" ".join("".join(part.get("text", "") for part in node.get("content", [])).split())]
    return [text for child in node.get("content", []) for text in _paragraph_texts(child)]


@pytest.mark.parametrize("held", ["paragraph", "listItem", "blockquote", "panel"])
@pytest.mark.parametrize(
    "text",
    [
        *("# x", "## x", "### x", "#### x", "##### x", "###### x", "#", "##", "#\tx", "\u00a0# x"),
        *("> x", ">x", ">", "---", "----", "-- -", "-", "+", "1.", "1)", "12."),
    ],
)
def test_text_that_starts_a_line_as_a_block_does_is_still_text_after_two_saves(text, held):
    doc: dict = {"type": "paragraph", "content": [{"type": "text", "text": text}]}
    if held != "paragraph":
        doc = {"type": held, "content": [{"type": "paragraph", "content": [{"type": "text", "text": "a"}]}, doc]}
    if held == "listItem":
        doc = {"type": "bulletList", "content": [doc]}
    if held == "panel":
        doc["attrs"] = {"panelType": "info"}
    doc = {"type": "doc", "version": 1, "content": [doc]}
    read = []
    for _ in range(3):
        assert " ".join(text.split()) in _paragraph_texts(doc), read
        read.append(adf.adf_to_markdown(doc))
        doc = adf.markdown_to_adf(read[-1])
    assert read[1] == read[2]


@pytest.mark.parametrize(
    "body",
    [
        "```\n# x\n> y\n---\n- z\n1. a\n```\n",
        '```json\n{"a": "# x",\n"b": "> y"}\n```\n',
        "## 1. # x > y\n",
        "### - x\n",
        "\\# x\n\n\\> x\n\n\\---\n\n\\- x\n\n1\\. x\n\n1\\.\n",
        "#x\n\n####### x\n\n12# x\n\n-x\n\n1.5 x\n\na # b > c - d\n",
    ],
    ids=["code", "data", "numbered-heading", "dashed-heading", "escaped", "no-block"],
)
def test_a_line_start_that_opens_no_block_gets_no_back_slash(body):
    assert adf.adf_to_markdown(adf.markdown_to_adf(body)) == body


def test_empty_markdown_becomes_a_valid_empty_document():
    """Optional bodies pass straight through, so empty input is a document, not a failure."""
    for text in ("", "   \n\n"):
        assert adf.markdown_to_adf(text) == {"type": "doc", "version": 1, "content": []}, repr(text)


@pytest.mark.parametrize(
    "block",
    ["> KEPT one\n>\n> - KEPT two", "### KEPT", "KEPT\n---", "> ### KEPT", "> > KEPT", "- [ ] KEPT"],
    ids=["quote", "heading", "underlined-heading", "heading-in-quote", "quote-in-quote", "task"],
)
@pytest.mark.parametrize("first, rest", [("- ", "  "), ("1. ", "   "), ("> ", "> ")], ids=["bullet", "number", "quote"])
def test_a_block_the_tracker_allows_no_place_for_keeps_its_text(first, rest, block):
    """The converter leaves such a block out without a word, and a posted plan then lacks a rule it states."""
    lines = ["before", "", *block.split("\n"), "", "after"]
    text = first + "\n".join([lines[0], *((rest + line).rstrip() for line in lines[1:])])
    for body in (text, AGENT_SECTION_BODY.replace("</details>", f"{text}\n\n</details>")):
        read_back = adf.adf_to_markdown(adf.markdown_to_adf(body))
        found = re.findall(r"before|KEPT|after", read_back)
        assert found == ["before", *["KEPT"] * block.count("KEPT"), "after"], read_back
        assert adf.adf_to_markdown(adf.markdown_to_adf(read_back)) == read_back, "a second save must change nothing"


TASK_BLOCKS = {
    "paragraphs": "\nKEPT1 **b** a_b\n\nKEPT2 `c_d` **b**",
    "bullets": "- KEPT1 a_b\n- KEPT2 **b**",
    "numbers": "1. KEPT1 a_b\n2. KEPT2 **b**",
    "nested-bullet": "- KEPT1 a_b\n  - KEPT2 **b**",
    "quote": "\n> KEPT a_b **b**",
    "heading": "\n### KEPT a_b **b**",
    "code": "\n```\nKEPT1 a_b\nKEPT2 **b**\n```",
    "table": "\n| KEPT1 | a_b |\n|---|---|\n| KEPT2 | **b** |",
    "mixed-list": "- KEPT1 a_b\n- [ ] KEPT2 **b**",
    "task-with-a-bullet": "- [ ] KEPT1 a_b\n  - KEPT2 **b**",
    "image": "\n![KEPT](https://x.y/a.png)",
    "image-in-quote": "\n> ![KEPT](https://x.y/a.png)",
}


@pytest.mark.parametrize("rest", TASK_BLOCKS, ids=list(TASK_BLOCKS))
def test_a_checklist_item_keeps_the_text_of_every_block_in_it(rest):
    """Such an item takes only paragraphs in Jira, and the converter leaves any other block out without a word."""
    body = (
        "- [x] before\n"
        + "".join(f"  {line}".rstrip() + "\n" for line in TASK_BLOCKS[rest].split("\n"))
        + "- [ ] after\n"
    )
    read_back = adf.adf_to_markdown(adf.markdown_to_adf(body))
    found = re.findall(r"before|KEPT\d?|after", read_back)
    assert found == ["before", *re.findall(r"KEPT\d?", TASK_BLOCKS[rest]), "after"], read_back
    assert "- [x] before" in read_back and "- [ ] after" in read_back
    again = read_back
    for save in ("second", "third", "fourth"):
        again = adf.adf_to_markdown(adf.markdown_to_adf(again))
        assert again == read_back, f"a {save} save must change nothing"


def test_a_checklist_items_second_paragraph_keeps_its_formatting_on_every_save():
    body = "- [ ] one\n\n  see **bold** and a_b\n"
    for _ in range(4):
        doc = adf.markdown_to_adf(body)
        [item] = doc["content"][0]["content"]
        assert item["content"][1]["content"] == [
            {"type": "text", "text": "see "},
            {"type": "text", "text": "bold", "marks": [{"type": "strong"}]},
            {"type": "text", "text": " and a_b"},
        ]
        body = adf.adf_to_markdown(doc)


def _shape(node):
    """A paragraph or a one-paragraph item as its text, with each hard break as `|`, and any other node as a list."""
    if node["type"] in ("paragraph", "taskItem"):
        return "".join("|" if child["type"] == "hardBreak" else child["text"] for child in node["content"])
    return [_shape(child) for child in node["content"]]


@pytest.mark.parametrize(
    ("body", "shape"),
    [
        (
            "- [ ] run\n\n      x = a*b*c\n      # note\n      rm __init__.py\n",
            [["run", "x = a*b*c|# note|rm __init__.py"]],
        ),
        (
            "- [ ] run\n\n      <config>\n        <key>a_b</key>\n      </config>\n",
            [["run", "<config>|  <key>a_b</key>|</config>"]],
        ),
        (
            "- [ ] run\n\n  ```\n  def f(a_b):\n      if a_b:\n          return a_b*2*c\n\n      - x\n  # end\n  ```\n",
            [["run", "def f(a_b):|    if a_b:|        return a_b*2*c||    - x|# end"]],
        ),
        ("- [ ] run\n  - a_b\n    - c\n      1. d\n  - e\n", [["run", "a_b", "c", "d", "e"]]),
        ("- [ ] run\n\n  a_b\\\n  \\- c\\\n  \\# d\n\n  e\n", [["run", "a_b|- c|# d", "e"]]),
        (
            "- [ ] run\n\n  a_b\n  - [x] two\n\n    c\\\n    \\- d\n    - [ ] three\n\n      e\n- [ ] four\n",
            [["run", "a_b"], [["two", "c|- d"], [["three", "e"]]], "four"],
        ),
    ],
    ids=["indented-code", "indented-tag", "fenced-code", "nested-list", "hard-breaks", "nested-checklist"],
)
def test_a_checklist_items_later_blocks_keep_their_characters_and_lines_on_every_save(body, shape):
    for _ in range(4):
        doc = adf.markdown_to_adf(body)
        assert [_shape(node) for node in doc["content"]] == [shape]
        assert '"marks"' not in json.dumps(doc), "code is literal text"
        body = adf.adf_to_markdown(doc)


@pytest.mark.parametrize(("alt", "text"), [("the alt", "the alt"), ("", "https://x.y/a.png")], ids=["alt", "no-alt"])
def test_an_image_alone_in_a_checklist_item_becomes_a_link(alt, text):
    doc = adf.markdown_to_adf(f"- [ ] one\n\n  ![{alt}](https://x.y/a.png)\n")
    [item] = doc["content"][0]["content"]
    link = {"type": "link", "attrs": {"href": "https://x.y/a.png"}}
    assert item["content"][1]["content"] == [{"type": "text", "text": text, "marks": [link]}]


def test_a_plain_and_a_nested_checklist_keep_their_shape():
    body = "- [ ] one\n  - [x] two\n    - [ ] three\n- [x] four **bold**\n"
    assert adf.adf_to_markdown(adf.markdown_to_adf(body)) == body


@pytest.mark.parametrize(
    ("module", "name"),
    [
        (adf.block, "collect"),
        (adf.block, "_build_list"),
        (renderer, "_render_block_task_item"),
        (renderer, "_render_paragraph_block"),
    ],
    ids=["collect", "build-list", "render-item", "render-paragraph"],
)
def test_a_converter_without_a_part_that_is_replaced_is_refused_at_import(monkeypatch, module, name):
    spec = importlib.util.spec_from_file_location(f"{adf.__package__}.again", adf.__file__)
    assert spec and spec.loader
    monkeypatch.delattr(module, name)
    with pytest.raises(AttributeError, match=name):
        spec.loader.exec_module(importlib.util.module_from_spec(spec))


@pytest.mark.parametrize(
    "returned",
    ['{"type": "doc"}', {"type": "paragraph", "version": 1, "content": []}, {"type": "doc", "version": 1}],
    ids=["json-string", "not-a-doc-node", "no-content-list"],
)
def test_an_ill_shaped_conversion_is_refused(monkeypatch, returned):
    """The guard is only reachable by faking the converter, and it is what stops bad writes."""
    monkeypatch.setattr(adf, "to_adf", lambda md: returned)
    with pytest.raises(TrackerError, match="converter returned"):
        adf.markdown_to_adf("# heading")


def test_the_read_path_degrades_on_what_the_tracker_really_returns():
    assert adf.adf_to_markdown(None) == "", "a field with no body is empty text, not an error"
    assert adf.adf_to_markdown("legacy rendered body") == "legacy rendered body"
    with pytest.raises(TrackerError, match="got int"):
        adf.adf_to_markdown(42)


def test_a_document_the_converter_cannot_read_names_its_shape_only():
    broken = {"type": "doc", "version": 1, "content": [{"type": "paragraph", "content": "sensitive body text"}]}
    with pytest.raises(TrackerError) as failure:
        adf.adf_to_markdown(broken)
    assert "sensitive body text" not in str(failure.value), "a failure message must not dump the document"
    assert "'doc'" in str(failure.value), f"the failure must name the shape it got: {failure.value}"


# ---- core's collapsed agent-facing section ------------------------------------------------------
#
# Every body below is built from `sy_tools.server`'s constants rather than from a third copy of the
# caption: `adf.py` holds its own byte-identical copy on purpose, and the drift these tests exist to
# catch is the two copies parting company — which shows up here as a rewrite that stops firing.

EXPAND_TITLE = _AGENT_DETAIL_OPEN.split("<summary>")[1].split("</summary>")[0]
"""The caption Jira must render on the collapsed section, read off core's constant."""

AGENT_SECTION_BODY = "TL;DR: the gate passed." + _AGENT_DETAIL_OPEN + "HEAD 6144373" + _AGENT_DETAIL_CLOSE
"""A comment body assembled the way `post-comment` assembles one."""


def _expands(doc: dict) -> list[dict]:
    """The document's top-level expand nodes."""
    return [node for node in doc["content"] if node.get("type") == "expand"]


def test_the_agent_facing_section_becomes_a_titled_expand_node():
    """Jira collapses an Expand node and nothing else, so the section has to arrive as one, titled."""
    doc = adf.markdown_to_adf(AGENT_SECTION_BODY)
    expands = _expands(doc)
    assert len(expands) == 1, f"the section did not convert to one expand node: {json.dumps(doc)}"
    assert expands[0]["attrs"]["title"] == EXPAND_TITLE, f"the expand lost its caption: {json.dumps(expands[0])}"
    assert "HEAD 6144373" in json.dumps(expands[0]["content"]), f"the agent half fell out: {json.dumps(expands[0])}"


UNTOUCHED_BODIES = [
    ("plain prose", "TL;DR: the gate passed.\n\nHEAD 6144373\n"),
    (
        "a hand-authored disclosure",
        "Intro.\n\n<details>\n\n<summary>Raw command output</summary>\n\nls -la\n\n</details>\n",
    ),
    ("a near-miss caption", "Intro." + _AGENT_DETAIL_OPEN.replace("judgment", "review") + "HEAD 6144373"),
]
"""Bodies the rewrite must leave alone, the second one authored by hand in the same tag pair."""


@pytest.mark.parametrize(("case", "body"), UNTOUCHED_BODIES, ids=[case for case, _ in UNTOUCHED_BODIES])
def test_the_rewrite_fires_only_on_the_one_fixed_opening(case, body):
    """A general `<details>` rule would silently reshape prose nobody asked it to touch.

    Compared against the raw converter, so the assertion is that the replace was a no-op rather than
    that its result happened to look familiar.
    """
    doc = adf.markdown_to_adf(body)
    assert doc == adf.to_adf(body), f"{case} was rewritten before conversion: {json.dumps(doc)}"
    assert _expands(doc) == [], f"{case} became a collapsed section: {json.dumps(doc)}"


def test_the_collapsed_section_survives_a_read_and_a_write_back():
    """Comments are read, edited and written back, so the second write must collapse like the first.

    The read path normalises a real Expand node back to the bare tag pair, which is the whole reason
    the rewrite matches again on the way out.
    """
    read_back = adf.adf_to_markdown(adf.markdown_to_adf(AGENT_SECTION_BODY), plain=True)
    expands = _expands(adf.markdown_to_adf(read_back))
    assert len(expands) == 1, f"the section flattened on its way back through: {read_back!r}"
    assert expands[0]["attrs"]["title"] == EXPAND_TITLE, f"the expand lost its caption: {read_back!r}"
    # The same normalisation is what `plan_file` splits a read-back plan comment on, so the boundary
    # surviving here and the extractor still finding it are one fact, asserted in one place.
    assert _agent_half(read_back) == "HEAD 6144373", (
        f"the agent half is no longer recoverable from a read-back body: {read_back!r}"
    )


def test_a_plan_comment_reads_back_as_the_shape_the_core_tests_fixture_on():
    """`plan_file`'s own tests fixture on hand-written read-back literals; this is what pins them.

    They cannot compute the shape themselves: `sy_tools/tests/test_tracker_seam.py` keeps every concrete
    tracker — this converter included — inside `sy_tools/tracker/` and its own tests, and a core test
    importing it would be the seam breach that rule exists to catch. So the literals live beside the
    tool and their truth is asserted here, where naming the converter is legal. A conversion change that
    alters the escaping fails here, naming the new shape, instead of leaving those fixtures quietly
    describing a transformation that no longer happens.

    Both halves, not just the agent one: the human half's read-back shape is what the version selection
    is applied to, and the round trip reflows it — a heading that arrives with its blank line moved or
    its following lines joined is a heading the selector may no longer match.
    """
    posted = PLAN_HUMAN.strip() + _AGENT_DETAIL_OPEN + PLAN_AGENT.strip() + _AGENT_DETAIL_CLOSE
    read_back = adf.adf_to_markdown(adf.markdown_to_adf(posted))
    assert read_back.startswith(PLAN_HUMAN_READ_BACK), (
        f"the human half no longer reads back as the core fixture says:\n  fixture: {PLAN_HUMAN_READ_BACK!r}\n"
        f"  actual:  {read_back!r}"
    )
    assert _agent_half(read_back) == PLAN_AGENT_READ_BACK, (
        f"the agent half no longer reads back as the core fixture says:\n  fixture: {PLAN_AGENT_READ_BACK!r}\n"
        f"  actual:  {_agent_half(read_back)!r}"
    )
    assert "_" in PLAN_AGENT and "\\_" in PLAN_AGENT_READ_BACK, (
        "the fixture must carry an un-backticked underscore and its escaped form, or this pins nothing"
    )
    assert adf.adf_to_markdown(adf.markdown_to_adf(SUPERSEDED_READ_BACK)).strip() == SUPERSEDED_READ_BACK, (
        "the superseded-plan fixture must already be at the conversion's fixed point, or it is not a "
        "read-back shape at all"
    )


async def _post_then_store(monkeypatch, human: str, agent_detail: str) -> dict:
    """Post one comment through the tool, and have the next read find the rich text that was sent."""
    monkeypatch.setattr(server.tracker, "adapter", adapter.JiraAdapter)
    calls = _transport(monkeypatch, (201, {"id": "30001"}))
    posted = await server.post_comment("PROJ-7", human, agent_detail)
    stored = {"id": "30001", "author": None, "created": "", "body": _sent(calls[-1])["body"]}
    _transport(monkeypatch, ISSUE, {"comments": [stored], "startAt": 0, "total": 1})
    return posted


@pytest.mark.anyio
async def test_a_posted_plan_reaches_the_plan_file_through_the_rich_text_round_trip(credentials, monkeypatch, tmp_path):
    values = adapter.config.get
    monkeypatch.setattr(
        adapter.config,
        "get",
        lambda path, *, default=None: str(tmp_path) if path == "scratch.dir" else values(path, default=default),
    )
    posted = await _post_then_store(monkeypatch, SHIP_PLAN_HUMAN, SHIP_PLAN_AGENT)

    read = await server.plan_file("PROJ-7")

    assert (read["comment_id"], read["version"]) == (posted["comment_id"], 4) == ("30001", 4), read
    assert resolves_bail_lines(read["path"])[0] == f"- resolves bail: {BAIL_ID}"
    # Today's form, not a wish: Jira does not keep code inside bold, so the half's title line changes.
    title, _, rest = SHIP_PLAN_AGENT.partition("\n")
    assert title == "**For `/sy:ship`**", title
    assert written_half(read["path"]) == f"**For** `/sy:ship`\n{rest}\n"


@pytest.mark.anyio
async def test_a_bail_record_survives_the_rich_text_round_trip(credentials, monkeypatch):
    await _post_then_store(monkeypatch, BAIL_HUMAN, BAIL_AGENT)

    read = await server.get_issue("PROJ-7")

    assert bail_record(read["comments"][0]["body"]) == BAIL_RECORD


def _saved(kind: str, fields: dict[str, Any], detail: str = "## Changes\n\n- one\n- two") -> tuple[records.Record, str]:
    """A record on a project whose key Markdown would escape, and its comment as this tracker gives it back."""
    checked = records.draft({"kind": kind, "fields": fields, "sources": []}, str)
    record = records.new_record(
        checked, on="MY_PROJ-12", write="w-1", program="1.65.0", for_=None, approved_at="2026-01-02T03:04:05Z"
    )
    body = server._two_part("human", *records.compose(record, "Why *this* way.\n\n```\nls\n```", detail))
    return record, adf.adf_to_markdown(adf.markdown_to_adf(body))


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize(("kind", "fields"), [("spec", SPEC), ("bail", BAIL)])
def test_a_record_survives_the_rich_text_round_trip(kind, fields, newline):
    record, read_back = _saved(kind, fields)
    found = records.parse(read_back.replace("\n", newline))
    assert found is not None
    assert (found.state, found.record) == ("checked", record), found.warning


def test_a_bails_heading_comes_back_escaped_and_still_names_the_bail():
    _, read_back = _saved("bail", BAIL)
    assert read_back.startswith("# Bail to spec — MY\\_PROJ-12-v3-GATE-r2\n"), "no escape: this pins nothing"
    old = records.parse(read_back.split("\n")[0])
    assert old == records.Found("bail", None, SAVED_BAIL_ID, "old")


def test_a_specs_printed_fields_come_back_as_they_were_written():
    record, read_back = _saved("spec", SPEC)
    printed = records.KINDS["spec"].printed(record.body)
    half = records.without_block(_agent_half(read_back))
    for line in printed.splitlines():
        assert line in half.splitlines(), f"{line!r} was changed on the way: {half}"
    assert half.endswith(
        "\n\nApproach: spec\n\n/sy:ship `MY_PROJ-12`\n\nSTART cheap / BUILD standard / GATE standard / effort high"
    )
    assert "\n\nApproach: spec\n\nWhy *this* way." in read_back, "each heading line is its own paragraph"


@pytest.mark.parametrize("text", HOSTILE)
def test_hostile_text_in_a_record_survives_the_rich_text_round_trip(text):
    checks = [{"id": "V1", "kind": "obligation", "lens": text, "check": text, "evidence": text}]
    spec = {**SPEC, "docs": [text], "reviewer_orientation": text, "checks": checks}
    bail = {**BAIL, "reason": text, "anchors": [text], "verdict": [text]}
    for kind, fields in (("spec", spec), ("bail", bail)):
        record, read_back = _saved(kind, fields, detail="")
        found = records.parse(read_back)
        assert found is not None
        assert (found.state, found.record) == ("checked", record), found.warning
        # The converter makes the fence longer when the data holds one of its length.
        assert _agent_half(read_back).rstrip("`").endswith("\n}\n"), "the data no longer ends the half"


SITE_LINK_TYPES = {
    "issueLinkTypes": [
        {"id": "1", "name": "Blocks"},
        {"id": "2", "name": "Relates"},
        {"id": "3", "name": "Duplicate"},
        {"id": "4", "name": "Cloners"},
        {"id": "5", "name": "Problem/Incident"},
        {"id": "6", "name": "Follows"},
    ]
}
"""A `GET /issueLinkType` response carrying the default types plus one site-specific type."""

NO_LINKS = {"fields": {"issuelinks": []}}


def _links_read(*entries: dict) -> dict:
    """A `GET /issue/{key}?fields=issuelinks` response carrying exactly `entries`."""
    return {"fields": {"issuelinks": list(entries)}}


def _posts(calls: list[dict]) -> list[dict]:
    return [c for c in calls if c["method"] == "POST"]


@pytest.mark.anyio
async def test_get_issue_groups_non_blocking_links_by_kind_and_leaves_dependencies_alone(credentials, monkeypatch):
    """`links` reads every non-Blocks link relative to the issue read; `dependencies` still holds only blockers."""
    issuelinks = [
        {"type": {"name": "Blocks"}, "outwardIssue": {"key": "PROJ-5"}},
        {"type": {"name": "Blocks"}, "inwardIssue": {"key": "PROJ-6"}},
        {"type": {"name": "relates"}, "outwardIssue": {"key": "PROJ-4"}},
        {"type": {"name": "Duplicate"}, "inwardIssue": {"key": "PROJ-3"}},
        {"type": {"name": "Follows"}, "outwardIssue": {"key": "PROJ-2"}},
    ]
    _transport(monkeypatch, {**ISSUE, "fields": {**ISSUE["fields"], "issuelinks": issuelinks}}, THREAD)

    full = await adapter.JiraAdapter().get_issue("PROJ-7")

    assert full["dependencies"] == ["PROJ-6"], f"only the blocker belongs in dependencies: {full['dependencies']}"
    assert full["links"] == {
        "relates": [{"issue": "PROJ-4", "direction": "to"}],
        "duplicates": [{"issue": "PROJ-3", "direction": "from"}],
        "Follows": [{"issue": "PROJ-2", "direction": "to"}],
    }, f"a mapped type reads as its kind, any other under its own name: {full['links']}"


@pytest.mark.anyio
async def test_add_link_posts_the_subject_inward_and_each_end_reads_its_direction(credentials, monkeypatch):
    """The subject takes the inward slot, so it reads as `to` on itself and `from` on the target."""
    written = {"type": {"name": "Duplicate"}, "inwardIssue": {"key": "PROJ-7"}}
    calls = _transport(monkeypatch, SITE_LINK_TYPES, NO_LINKS, (201, None), _links_read(written))

    result = await adapter.JiraAdapter().add_link("PROJ-7", "PROJ-5", "duplicates")

    assert [(c["method"], c["url"]) for c in calls] == [
        ("GET", f"{BASE}/issueLinkType"),
        ("GET", f"{BASE}/issue/PROJ-5?fields=issuelinks"),
        ("POST", f"{BASE}/issueLink"),
        ("GET", f"{BASE}/issue/PROJ-5?fields=issuelinks"),
    ], calls
    assert _sent(calls[2]) == {
        "type": {"name": "Duplicate"},
        "inwardIssue": {"key": "PROJ-7"},
        "outwardIssue": {"key": "PROJ-5"},
    }, _sent(calls[2])
    assert result == {"id": "PROJ-7", "target": "PROJ-5", "kind": "duplicates", "verified": True, "created": True}

    for key, link, direction in (
        ("PROJ-7", {"type": {"name": "Duplicate"}, "outwardIssue": {"key": "PROJ-5"}}, "to"),
        ("PROJ-5", written, "from"),
    ):
        other = "PROJ-5" if key == "PROJ-7" else "PROJ-7"
        _transport(monkeypatch, {**ISSUE, "key": key, "fields": {**ISSUE["fields"], "issuelinks": [link]}}, THREAD)
        links = (await adapter.JiraAdapter().get_issue(key))["links"]
        assert links == {"duplicates": [{"issue": other, "direction": direction}]}, f"{key}: {links}"


@pytest.mark.anyio
async def test_add_link_writes_nothing_when_the_link_already_exists(credentials, monkeypatch):
    calls = _transport(
        monkeypatch, SITE_LINK_TYPES, _links_read({"type": {"name": "Relates"}, "inwardIssue": {"key": "PROJ-7"}})
    )

    result = await adapter.JiraAdapter().add_link("PROJ-7", "PROJ-5", "relates")

    assert _posts(calls) == [], f"an existing link must not be posted again: {calls}"
    assert result == {"id": "PROJ-7", "target": "PROJ-5", "kind": "relates", "verified": True, "created": False}


@pytest.mark.anyio
async def test_add_link_is_not_reported_when_the_read_back_cannot_find_it(credentials, monkeypatch):
    reversed_link = _links_read({"type": {"name": "Relates"}, "outwardIssue": {"key": "PROJ-7"}})
    _transport(monkeypatch, SITE_LINK_TYPES, NO_LINKS, (201, None), reversed_link)

    with pytest.raises(TrackerError, match="link not confirmed"):
        await adapter.JiraAdapter().add_link("PROJ-7", "PROJ-5", "relates")


@pytest.mark.anyio
async def test_a_link_types_override_replaces_the_default_type(credentials, monkeypatch):
    _link_config(monkeypatch, {"causes": "Follows"})
    calls = _transport(
        monkeypatch,
        SITE_LINK_TYPES,
        NO_LINKS,
        (201, None),
        _links_read({"type": {"name": "Follows"}, "inwardIssue": {"key": "PROJ-7"}}),
    )

    await adapter.JiraAdapter().add_link("PROJ-7", "PROJ-5", "causes")

    assert _sent(_posts(calls)[0])["type"] == {"name": "Follows"}, _posts(calls)


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("link_types", "match"),
    [
        ({"relate": "Relates"}, r"link_types\.relate names no link kind"),
        ({"blocks": "Blocks"}, "add-dependency"),
        ({"relates": "Blocks"}, "other than Blocks"),
        ({"relates": "Duplicate"}, "its own link type"),
        ({"relates": ""}, "non-empty string"),
        ({"relates": 3}, "non-empty string"),
        (["Relates"], "must be an object"),
    ],
    ids=["typo-key", "blocks-key", "blocks-value", "shared-type", "empty", "not-a-string", "not-an-object"],
)
async def test_a_malformed_link_types_override_fails_before_any_call(credentials, monkeypatch, link_types, match):
    """A typo must not fall back to a default, which would record a different relation than configured."""
    _link_config(monkeypatch, link_types)
    calls = _transport(monkeypatch, SITE_LINK_TYPES)

    with pytest.raises(TrackerError, match=match):
        await adapter.JiraAdapter().add_link("PROJ-7", "PROJ-5", "relates")

    assert calls == [], f"a bad override must fail before Jira is asked anything: {calls}"


@pytest.mark.anyio
async def test_a_link_type_the_site_lacks_fails_before_the_write(credentials, monkeypatch):
    _link_config(monkeypatch, {"clones": "Copies"})
    calls = _transport(monkeypatch, SITE_LINK_TYPES)

    with pytest.raises(TrackerError) as failure:
        await adapter.JiraAdapter().add_link("PROJ-7", "PROJ-5", "clones")

    message = str(failure.value)
    assert "tracker_config.link_types.clones" in message and "Copies" in message and "Follows" in message, message
    assert [c["url"] for c in calls] == [f"{BASE}/issueLinkType"], f"nothing may be read or written after: {calls}"


@pytest.fixture
def link_types_layer(tmp_path, monkeypatch):
    """Write a committed `.shipyard/config.json` under a throwaway checkout and point the resolver at it."""
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / ".shipyard").mkdir()
    monkeypatch.setenv("CLAUDE_PLUGIN_ROOT", str(Path(__file__).resolve().parents[3]))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    monkeypatch.chdir(tmp_path)

    def write(link_types: object) -> None:
        layer = {"tracker_config": {"link_types": link_types}}
        (tmp_path / ".shipyard" / "config.json").write_text(json.dumps(layer), encoding="utf-8")
        adapter.config.reset_cache()

    yield write
    monkeypatch.undo()
    adapter.config.reset_cache()


def test_link_types_resolve_from_a_real_config_layer(link_types_layer):
    """Read through the resolved tree: `config.get` flattens the object into leaf keys and would miss it."""
    link_types_layer({"relates": "Follows"})
    assert adapter._link_types() == {**adapter.LINK_TYPES, "relates": "Follows"}

    link_types_layer({"relate": "Follows"})
    with pytest.raises(TrackerError, match=r"link_types\.relate names no link kind"):
        adapter._link_types()


PIECES = [
    *("`", "``", "```", "`src/`", "`a b`", "`<x>`", "`` `y ``", "_", "*", "**", "<", ">", "<b>", "</details>", "<!--"),
    *("[", "](", "]", "\\", "~~", " ", " ", " ", "a", "b_c", "f.md", ".", ",", ":", "!", "(", ")", '"', "'", "|", "#"),
    *("&lt;", "&", "-", "+", "=", "$", "^", "{", "}", "@", "é", "中", "—", "https://a.example/b_c?d=1&e=2", "a@b.c"),
]


def _marks(text: str) -> str:
    """`text` without spaces and back-ticks: what no printing and no tracker may lose, add or move."""
    return re.sub(r"[\s`]+", "", text)


def test_no_text_loses_or_moves_a_character_in_a_printed_field_or_in_what_a_rich_text_tracker_gives_back():
    rng = random.Random(20261231)
    values = ["".join(rng.choices(PIECES, k=rng.randint(1, 8))).strip() or "x" for _ in range(6_000)]
    for at in range(0, len(values), 8):
        docs, more = values[at : at + 5], values[at + 5 : at + 8]
        check = {"id": "V1", "kind": "obligation", "lens": more[0], "check": more[1], "evidence": more[2]}
        body = records.SpecBody.model_validate({**SPEC, "docs": docs, "checks": [check]})
        printed = records.KINDS["spec"].printed(body)
        for line in (f"- docs requiring updates: {'; '.join(docs)}", f"- V1: {' → '.join(more)}"):
            assert _marks(line) in map(_marks, printed.split("\n")), line
        assert _marks(adf.adf_to_markdown(adf.markdown_to_adf(printed))) == _marks(printed), (docs, more)
