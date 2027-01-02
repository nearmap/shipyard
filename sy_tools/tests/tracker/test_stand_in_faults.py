"""The stand-in tracker of `test_stand_in.py`: its answers beside the real ones, its faults, and the server on top."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from pathlib import Path
import subprocess
import sys
from typing import Any

import httpx2
import mcp
from mcp import StdioServerParameters, stdio_client
import pytest

from sy_tools import server
from sy_tools.tests.test_server import PLAN_AGENT, PLAN_AGENT_READ_BACK, PLAN_HUMAN, PLAN_HUMAN_READ_BACK, TOOL_NAMES
from sy_tools.tests.tracker import test_github as github_tests
from sy_tools.tests.tracker import test_jira as jira_tests
from sy_tools.tests.tracker.test_stand_in import StandIn, answer_of, bodies, new_ticket, stand_in, use_config
from sy_tools.tracker import TrackerError
from sy_tools.tracker.github import adapter as github
from sy_tools.tracker.jira import adapter as jira

PLUGIN_ROOT = Path(__file__).resolve().parents[3]

both_flavours = pytest.mark.parametrize("flavour", ["rich", "markdown"])


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def held(tmp_path, monkeypatch, flavour: str) -> StandIn:
    """An empty tracker of the test's flavour, with the config that fits it."""
    use_config(monkeypatch, tmp_path, flavour)
    return stand_in(tmp_path / "state", flavour, "First Person")


# ---- the same answers as the real adapters -------------------------------------------------------

JIRA_MORE_CALLS = [
    (
        "add_link",
        lambda a, _: a.add_link("PROJ-7", "PROJ-5", "duplicates"),
        [
            jira_tests.SITE_LINK_TYPES,
            jira_tests.NO_LINKS,
            (201, None),
            jira_tests._links_read({"type": {"name": "Duplicate"}, "inwardIssue": {"key": "PROJ-7"}}),
        ],
    ),
    (
        "attach_artifact",
        lambda a, path: a.attach_artifact("PROJ-7", path),
        [[jira_tests._attachment("10999")]],
    ),
    (
        "attachment_update",
        lambda a, path: a.attachment_update("PROJ-7", path),
        [
            jira_tests._attachments(jira_tests._attachment()),
            [jira_tests._attachment("10999")],
            (204, None),
            jira_tests._attachments(),
        ],
    ),
    (
        "attachment_download",
        lambda a, path: a.attachment_download("PROJ-7", path.name, path.with_name("copy.txt")),
        [jira_tests._attachments(jira_tests._attachment()), (200, jira_tests.ARTIFACT_BYTES)],
    ),
    ("preflight", lambda a, _: a.preflight(), [jira_tests.MYSELF_BODY, jira_tests.PROJECT_BODY]),
    (
        "taken",
        lambda a, _: a.assign("PROJ-4", unless_taken=True),
        [jira_tests.MYSELF_BODY, {"fields": {"assignee": {"accountId": "x", "displayName": "Sam Other"}}}],
    ),
]

JIRA_CALLS = [
    *((name, lambda a, _, call=call: call(a), answers) for name, call, answers in jira_tests.VERB_CALLS),
    *JIRA_MORE_CALLS,
]

_json = github_tests._json
_EDITED = (0, f"{github_tests.ISSUE_URL}\n", "")
_COMMENTED = _json({"comments": [github_tests._artifact_comment()]})
_COMMENT = {
    "id": "IC_1",
    "author": {"login": "octocat"},
    "createdAt": "2026-07-31T00:00:00Z",
    "includesCreatedEdit": True,
    "url": github_tests.COMMENT_URL,
    "body": "first",
}
_FIELD_WRITE = [
    _json({"url": github_tests.ISSUE_URL}),
    *github_tests._resolution(),
    _json(github_tests._items()),
    (0, "", ""),
]

GITHUB_CALLS = [
    (
        "create_issue",
        lambda a, _: a.create_issue("task", "T", "body", parent="5"),
        [
            _EDITED,
            *github_tests._resolution(),
            _json(github_tests._items()),
            (0, "", ""),
            _json(github_tests._items()),
            _EDITED,
        ],
    ),
    ("get_issue", lambda a, _: a.get_issue("7"), [_json(github_tests._issue_view()), _json(github_tests._items())]),
    ("update_issue", lambda a, _: a.update_issue("7", "body", "T"), [_EDITED]),
    (
        "add_line",
        lambda a, _: a.add_line("7", "Epic: one"),
        [_json({"url": github_tests.ISSUE_URL, "body": ""}), _EDITED, _json({"body": "Epic: one"})],
    ),
    ("find_issues", lambda a, _: a.find_issues(), [_json([github_tests._list_row()]), _json(github_tests._items())]),
    (
        "set_status",
        lambda a, _: a.set_status("7", "in-progress"),
        [*_FIELD_WRITE, _json(github_tests._items(status="In Progress"))],
    ),
    (
        "assign",
        lambda a, _: a.assign("7"),
        [_json({"login": "octocat"}), _EDITED, _json({"assignees": [{"login": "octocat"}]})],
    ),
    (
        "taken",
        lambda a, _: a.assign("4", unless_taken=True),
        [_json({"login": "octocat"}), _json({"url": github_tests.BLOCKER_URL, "assignees": [{"login": "hubot"}]})],
    ),
    ("link_parent", lambda a, _: a.link_parent("7", github_tests.PARENT_URL), [_EDITED]),
    (
        "add_dependency",
        lambda a, _: a.add_dependency("7", "4"),
        [_EDITED, _json({"blockedBy": {"nodes": [{"number": 4, "url": github_tests.BLOCKER_URL}], "totalCount": 1}})],
    ),
    (
        "remove_dependency",
        lambda a, _: a.remove_dependency("7", "4"),
        [
            _json({"url": github_tests.BLOCKER_URL}),
            github_tests._blocked(github_tests.BLOCKER_URL),
            _EDITED,
            github_tests._blocked(),
        ],
    ),
    ("add_label", lambda a, _: a.add_label("7", "bug"), [_EDITED, _json({"labels": [{"name": "bug"}]})]),
    ("post_comment", lambda a, _: a.post_comment("7", "hello"), [(0, f"{github_tests.COMMENT_URL}\n", "")]),
    (
        "read_comments",
        lambda a, _: a.read_comments("7"),
        [_json({"url": github_tests.ISSUE_URL, "comments": [_COMMENT]})],
    ),
    (
        "type_convert",
        lambda a, _: a.type_convert("7", "epic"),
        [*_FIELD_WRITE, _json(github_tests._items(issue_type="Epic"))],
    ),
    ("attach_artifact", lambda a, path: a.attach_artifact("7", path), github_tests._happy_path()),
    (
        "attachment_update",
        lambda a, path: a.attachment_update("7", path),
        [_COMMENTED, (0, "", ""), (0, github_tests.ARTIFACT_TEXT, "")],
    ),
    (
        "first_attachment_update",
        lambda a, path: a.attachment_update("6", path),
        [_json({"comments": []}), *github_tests._happy_path()],
    ),
    (
        "attachment_download",
        lambda a, path: a.attachment_download("7", path.name, path.with_name("copy.txt")),
        [_COMMENTED, (0, github_tests.ARTIFACT_TEXT, "")],
    ),
    (
        "preflight",
        lambda a, _: a.preflight(),
        [
            (0, "gh version 2.94.0\n", ""),
            (0, "account octocat\n  - Token scopes: 'project', 'repo'\n", ""),
            _json(github_tests._items()),
        ],
    ),
]


def _shape(value: object) -> object:
    """A value's keys and types all the way down; a list is the set of its entries' shapes."""
    if isinstance(value, dict):
        # `edited` is null where the tracker did not say, which depends on the answer and not on the adapter.
        return {key: "edited" if key == "edited" else _shape(member) for key, member in value.items()}
    if isinstance(value, list):
        shapes: list[object] = []
        for member in map(_shape, value):
            if member not in shapes:
                shapes.append(member)
        return shapes
    return type(value).__name__


async def _same_shape(held: StandIn, real: Any, call: Callable[[Any, Path], Awaitable[dict]], tmp_path: Path) -> None:
    """Make one call on both, the stand-in holding a ticket like the one the real adapter's tests answer with."""
    path = tmp_path / {"rich": jira_tests, "markdown": github_tests}[held.flavour].ARTIFACT_NAME
    path.write_text(github_tests.ARTIFACT_TEXT, encoding="utf-8")
    refs = [(await held.create_issue("epic", "Epic", "Body."))["id"]]
    refs += [(await held.create_issue("task", f"Task {n}", "Body.", refs[0]))["id"] for n in range(2, 9)]
    seventh = refs[6]
    await held.link_parent(refs[7], seventh)
    await held.add_dependency(seventh, refs[5])
    if held.flavour == "rich":
        await held.add_link(seventh, refs[3], "relates")
    await held.set_status(seventh, "done")
    await held.add_label(seventh, "decomposed")
    await held.as_user("Sam Other").assign(refs[3])
    await held.post_comment(seventh, "A comment.")
    await held.attach_artifact(seventh, path)

    answer = await call(held, path)

    assert _shape(answer) == _shape(await call(real, path))


@pytest.mark.anyio
@pytest.mark.parametrize("flavour", ["rich"])
@pytest.mark.parametrize(("name", "call", "answers"), JIRA_CALLS, ids=[call[0] for call in JIRA_CALLS])
async def test_a_rich_answer_has_the_shape_of_the_real_one(held, monkeypatch, tmp_path, name, call, answers):
    jira_tests._transport(monkeypatch, *answers)
    if name == "find_issues":
        # The canned page is one of several, so the stand-in's has to be too.
        call = lambda a, _: a.find_issues(parent="PROJ-1", limit=1)  # noqa: E731
    await _same_shape(held, jira.JiraAdapter(), call, tmp_path)


@pytest.mark.anyio
@pytest.mark.parametrize("flavour", ["markdown"])
@pytest.mark.parametrize(("name", "call", "answers"), GITHUB_CALLS, ids=[call[0] for call in GITHUB_CALLS])
async def test_a_markdown_answer_has_the_shape_of_the_real_one(held, monkeypatch, tmp_path, name, call, answers):
    github_tests._configure(monkeypatch)
    github_tests._install(monkeypatch, *answers)
    if name == "find_issues":
        call = lambda a, _: a.find_issues(status="done" if a is held else None)  # noqa: E731
    await _same_shape(held, github.GithubAdapter(), call, tmp_path)


# ---- faults ---------------------------------------------------------------------------------------


async def _real_error(flavour: str, monkeypatch: pytest.MonkeyPatch, fault: str) -> TrackerError:
    """What the real adapter raises when its transport stalls, or refuses a body as too long."""

    def answer(request: httpx2.Request) -> httpx2.Response:
        if fault == "timeout":
            raise httpx2.ReadTimeout("stalled")
        return httpx2.Response(400, json={"errors": {"comment": "too long"}})

    class Transport(github_tests._FakeSubprocess):
        def run(self, argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
            if fault == "timeout":
                raise subprocess.TimeoutExpired(argv, 30)
            return subprocess.CompletedProcess(argv, 1, "", "GraphQL: Body is too long")

    with monkeypatch.context() as patch, pytest.raises(TrackerError) as raised:
        if flavour == "rich":
            await jira.request("POST", jira_tests.MYSELF, "Basic x", transport=httpx2.MockTransport(answer))
        else:
            patch.setattr(github, "subprocess", Transport())
            await github.GithubAdapter().post_comment("1", "x")
    return raised.value


@pytest.mark.anyio
@both_flavours
@pytest.mark.parametrize(("fault", "kept"), [("lose_reply", ["one", "two"]), ("fail_post", ["two"])])
async def test_a_post_can_fail_after_or_before_it_is_saved(held, flavour, monkeypatch, fault, kept):
    issue = await new_ticket(held)
    getattr(held, fault)()
    with pytest.raises(TrackerError) as raised:
        await held.post_comment(issue, "one")
    assert type(raised.value) is type(await _real_error(flavour, monkeypatch, "timeout"))
    await held.post_comment(issue, "two")
    assert await bodies(held, issue) == kept


@pytest.mark.anyio
@both_flavours
async def test_a_fault_can_stay_on_for_one_issue_until_it_is_cleared(held):
    issue, other = await new_ticket(held), await new_ticket(held)
    held.fail_post(issue=issue, always=True)
    for _ in range(2):
        with pytest.raises(TrackerError):
            await held.post_comment(issue, "lost")
    await held.post_comment(other, "kept")
    await held.as_user("Second Person").post_comment(issue, "kept")
    held.clear_faults()
    await held.post_comment(issue, "kept too")
    assert (await bodies(held, issue), await bodies(held, other)) == (["kept", "kept too"], ["kept"])


@pytest.mark.anyio
@both_flavours
async def test_a_delayed_comment_is_missing_from_the_next_reads_only(held):
    issue = await new_ticket(held)
    held.delay_comment(2)
    await held.post_comment(issue, "late")
    await held.post_comment(issue, "prompt")
    assert (await held.get_issue(issue))["comments"][0]["body"].strip() == "prompt"
    assert await bodies(held, issue) == ["prompt"]
    assert await bodies(held, issue) == ["late", "prompt"]


@pytest.mark.anyio
@both_flavours
async def test_a_second_writer_can_post_just_before_a_comment_is_stored(held):
    issue = await new_ticket(held)
    second = held.as_user("Second Person")
    held.before_post(lambda: second.post_comment(issue, "got in first"))
    await held.post_comment(issue, "mine")
    assert await bodies(held, issue) == ["got in first", "mine"]


@pytest.mark.anyio
@both_flavours
async def test_a_failed_read_raises_the_real_timeout_and_changes_nothing(held, flavour, monkeypatch, tmp_path):
    issue = await new_ticket(held)
    await held.post_comment(issue, "one")
    expected = type(await _real_error(flavour, monkeypatch, "timeout"))
    held.fail_reads(always=True)
    for read in (
        held.get_issue(issue),
        held.read_comments(issue),
        held.find_issues(),
        held.attachment_download(issue, "a.txt", tmp_path / "a.txt"),
    ):
        with pytest.raises(TrackerError) as raised:
            await read
        assert type(raised.value) is expected
    held.clear_faults()
    assert await bodies(held, issue) == ["one"]


@pytest.mark.anyio
@both_flavours
async def test_an_edit_by_a_person_shows_as_edited(held):
    issue = await new_ticket(held)
    posted = await held.post_comment(issue, "before")
    await held.post_comment(issue, "other")
    held.edit_comment(issue, posted["comment_id"], "after")
    comments = (await held.read_comments(issue))["comments"]
    assert [c["edited"] for c in comments] == [True, False]
    assert await bodies(held, issue) == ["after", "other"]
    held.edit_comment(issue, comments[1]["id"], "by the id of a read")
    assert (await bodies(held, issue))[1] == "by the id of a read"
    with pytest.raises(LookupError):
        held.edit_comment(issue, "nothing", "x")


@pytest.mark.anyio
@both_flavours
async def test_a_cut_comment_reads_back_short_and_not_as_edited(held):
    issue = await new_ticket(held)
    held.cut_comment(5)
    await held.post_comment(issue, "0123456789")
    await held.post_comment(issue, "0123456789")
    assert await bodies(held, issue) == ["01234", "0123456789"]
    assert [c["edited"] for c in (await held.read_comments(issue))["comments"]] == [False, False]
    assert "01234" in [c["body"] for c in (await held.get_issue(issue))["comments"]]


@pytest.mark.anyio
@pytest.mark.parametrize(("flavour", "limit"), [("rich", 30_000), ("markdown", 65_536)])
async def test_a_body_over_the_limit_is_refused_whole_as_the_real_tracker_refuses_it(held, flavour, limit, monkeypatch):
    issue = await new_ticket(held)
    expected = type(await _real_error(flavour, monkeypatch, "refused"))
    held.refuse_over(10)
    for body in ("x" * 11, "x" * (limit + 1)):
        with pytest.raises(TrackerError) as raised:
            await held.post_comment(issue, body)
        assert type(raised.value) is expected
    with pytest.raises(expected):
        await held.update_issue(issue, "x" * (limit + 1))
    with pytest.raises(expected):
        await held.create_issue("task", "T", "x" * (limit + 1))
    await held.post_comment(issue, "x" * limit)
    assert [len(body) for body in await bodies(held, issue)] == [limit]


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("flavour", "missing", "error"),
    [("rich", "PROJ-9", jira.JiraStatusError), ("markdown", "9", github._GhFailure)],
)
async def test_an_unknown_issue_is_refused_as_the_real_tracker_refuses_it(held, missing, error):
    with pytest.raises(error):
        await held.get_issue(missing)


# ---- several processes ----------------------------------------------------------------------------

POSTER = """
import asyncio, sys
from pathlib import Path
from sy_tools.tests.tracker.test_stand_in import stand_in

async def main(folder, flavour, user, issue):
    held = stand_in(Path(folder), flavour, user)
    for n in range(25):
        await held.post_comment(issue, f"{user} {n}")

asyncio.run(main(*sys.argv[1:]))
"""


@pytest.mark.anyio
@both_flavours
async def test_two_processes_can_post_to_one_issue_at_once(held, flavour):
    issue = await new_ticket(held)
    users = ("one", "two")
    writers = [
        subprocess.Popen([sys.executable, "-c", POSTER, str(held.folder), flavour, user, issue], cwd=PLUGIN_ROOT)
        for user in users
    ]
    assert [writer.wait(timeout=60) for writer in writers] == [0, 0]

    comments = (await held.read_comments(issue))["comments"]

    for user in users:
        assert [c["body"].strip() for c in comments if c["author"] == user] == [f"{user} {n}" for n in range(25)]
    assert len(comments) == len({c["id"] for c in comments}) == len({c["created"] for c in comments}) == 50


# ---- the real server on top -----------------------------------------------------------------------


async def _call(client: mcp.Client, tool: str, **arguments: str) -> dict[str, Any]:
    return answer_of(await client.call_tool(tool, arguments))


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("flavour", "human", "agent"),
    [("rich", PLAN_HUMAN_READ_BACK, PLAN_AGENT_READ_BACK), ("markdown", PLAN_HUMAN, PLAN_AGENT.strip())],
    ids=["rich", "markdown"],
)
async def test_the_real_server_answers_from_the_stand_in_over_stdio(held, flavour, human, agent, tmp_path):
    issue = await new_ticket(held)
    # A config of the user's own that would break every call if the server read it.
    own = tmp_path / "home" / ".shipyard" / "config.json"
    own.parent.mkdir(parents=True)
    own.write_text("not JSON", encoding="utf-8")
    module = ["-m", "sy_tools.tests.tracker.test_stand_in", "serve"]
    options = ["--state", str(held.folder), "--flavour", flavour, "--user", "Served Person"]
    parameters = StdioServerParameters(
        command=sys.executable, args=[*module, *options], cwd=str(PLUGIN_ROOT), env={"HOME": str(own.parents[1])}
    )

    async with mcp.Client(stdio_client(parameters)) as client:
        assert client.server_info is not None and client.server_info.name == server.SERVER_NAME
        assert {tool.name for tool in (await client.list_tools()).tools} == TOOL_NAMES
        assert (await _call(client, "validate_config"))["valid"] is True

        posted = await _call(client, "post-comment", issue=issue, human=PLAN_HUMAN, agent_detail=PLAN_AGENT)
        comment = (await _call(client, "get-issue", issue=issue))["comments"][0]
        plan = await _call(client, "plan_file", issue=issue)
        text = Path(plan["path"]).read_text(encoding="utf-8")

    assert comment["author"] == "Served Person"
    assert comment["body"].startswith(human)
    assert (plan["version"], plan["comment_id"]) == (3, comment["id"])
    assert text.endswith(f"\n\n{agent}\n")
    assert not Path(plan["path"]).is_relative_to(own.parents[1]), "nothing is written to the user's own home"
    assert (await held.read_comments(issue))["comments"][0]["url"] == posted["url"]
