"""The comments of a finished run, a spike, a report and an MVP: what each later step reads in them, both flavours."""

from __future__ import annotations

import json
import subprocess
import sys
from typing import Any

import pytest

from sy_tools import records, server
from sy_tools.tests.test_records import AFTER, PR_URL
from sy_tools.tests.tracker.test_mixed_versions import RELEASE, release
from sy_tools.tests.tracker.test_stand_in import StandIn, new_ticket, stand_in, use_config

SHA = "5e1f0c9d2b7a4836a1c0e9f8d7b6a5c4d3e2f1a0"

both_flavours = pytest.mark.parametrize("flavour", ["rich", "markdown"])
pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def held(tmp_path, monkeypatch, flavour: str) -> StandIn:
    """An empty tracker of the test's flavour, which the server's tools use, with the config that fits it."""
    use_config(monkeypatch, tmp_path, flavour)
    made = stand_in(tmp_path / "state", flavour, "First Person")
    monkeypatch.setattr(server.tracker, "adapter", lambda: made)
    return made


# ---- the form of release 1.64.0, whose skills write the text and whose readers are sessions ------------------------

LEDGER = f"""```text
change: hold
rules:
- Answers come from the live index.
decisions:
- Drop the export: nobody asked for it
deploys:
- target: the test site; sha: {SHA}; version_check: ok; smoke: pass 12/12
hold: the test site; since: 2026-01-02; side_effect: its users see the new page
bugs:
- PROJ-9: the list is empty on a phone
harvest: none
read_on_resume: none
```"""

TODAY: dict[str, tuple[str, str, list[str]]] = {
    "# Ship retrospective": (
        "Approach: spec\n\nShipped as planned. The plan missed the second reader.",
        f"- PR: https://example.com/o/r/pull/7\n- coverage: `{SHA}`\n- CI: green",
        ["\n\nApproach: spec\n\n", "The plan missed the second reader.", "https://example.com/o/r/pull/7", SHA],
    ),
    "# Spike verdict": (
        "The queue wins.\n\n- recommendation: start `/sy:plan`",
        "- gain: 4x\n- artifact: `scratch/queue/README.md`",
        ["recommendation: start `/sy:plan`", "artifact: `scratch/queue/README.md`"],
    ),
    "# MVP brief": (
        "- scope: a search page\n- smoke command: `make smoke`",
        "- version check: `curl /version`",
        ["scope: a search page", "smoke command: `make smoke`", "version check: `curl /version`"],
    ),
    "# MVP ledger": (
        "The test site is held.",
        LEDGER,
        ["change: hold\n", "- Answers come from the live index.\n", "hold: the test site;", "harvest: none"],
    ),
    "# MVP reference": (
        "Approach: mvp\n\nPort by hand from the reference.",
        f"- branch: `PROJ-1/search`\n- reference SHA: `{SHA}`\n- shortcuts: none",
        ["\n\nApproach: mvp\n\n", "`PROJ-1/search`", f"`{SHA}`", "shortcuts: none"],
    ),
    "# MVP coverage manifest": (
        "Two Tasks own the reference.",
        "- `app/search.py`: PROJ-2\n- `demo/`: `do not port`, a fake index",
        ["`app/search.py`: PROJ-2", "`demo/`: `do not port`, a fake index"],
    ),
}
"""Under each heading, what 1.64.0's skills tell an agent to give `post-comment`, and what a later step takes."""

NEWER = '```json\n{"schema": "shipyard.record.v1", "kind": "later", "body": {"change": "rule"}}\n```'
"""The block of a comment that a newer Shipyard wrote."""


def todays(heading: str) -> str:
    human, detail, _ = TODAY[heading]
    return server._two_part("human", f"{heading}\n\n{human}", detail)


async def read_by(issue: str, heading: str) -> str:
    """The one comment that a step which looks for `heading` gets."""
    (comment,) = (await server.get_issue(issue, heading))["comments"]
    return comment["body"]


@both_flavours
@pytest.mark.parametrize("heading", TODAY)
async def test_a_later_step_finds_each_comment_of_the_last_release_by_its_heading_and_whole(held, heading):
    issue = await new_ticket(held)
    human, detail, parts = TODAY[heading]
    await server.post_comment(issue, f"{heading}\n\n{human}", detail)
    await server.post_comment(issue, "A note.", "Nothing more.")

    body = await read_by(issue, heading)

    assert body.startswith(f"{heading}\n\n")
    assert [part for part in parts if part not in body] == [], body
    assert server._agent_half(body).splitlines()[0] == detail.splitlines()[0]


@both_flavours
@pytest.mark.parametrize("heading", TODAY)
async def test_the_comment_a_later_step_gets_is_the_newest_whatever_wrote_it(held, heading):
    issue = await new_ticket(held)
    newer = server._two_part("human", f"{heading}\n\nWith data.", NEWER)
    await held.post_comment(issue, newer)
    assert json.loads((await read_by(issue, heading)).split("```json\n")[1].split("\n```")[0])["kind"] == "later"

    await held.post_comment(issue, todays(heading))
    assert "With data." not in await read_by(issue, heading), "a comment of the last release counts as the newest"

    await held.post_comment(issue, newer)
    assert "With data." in await read_by(issue, heading)


def first_ledger() -> dict[str, Any]:
    """Every field of an analysis run's first entry."""
    lists = ("record_extras", "decisions", "assumptions", "artifacts", "data", "checks")
    return {
        "version": 1,
        "rigour": "quick",
        "phase": "INTAKE",
        "sign_off": "none",
        "comment_mode": "live",
        "layers": {},
        "brief": "Do the sensors read high?",
        "style_contract": None,
        "head": None,
        **{name: [] for name in lists},
    }


@both_flavours
@pytest.mark.parametrize("at", ["above", "below"])
async def test_a_report_ledger_is_read_beside_a_block_of_another_shape(held, at):
    issue = await new_ticket(held)
    await server.report_ledger(issue, "The brief.", {**first_ledger(), "decisions": [{"decision": "a", "why": "b"}]})
    (body,) = [comment["body"] for comment in (await held.read_comments(issue))["comments"]]
    own = body[body.index("```json\n") : body.rindex("\n```") + 4]
    beside = f"{NEWER}\n\n{own}" if at == "above" else f"{own}\n\n{NEWER}"
    await held.post_comment(issue, body.replace(own, beside))

    await server.report_ledger(issue, "The plan.", {"phase": "PLAN"})

    assert '"decision": "a"' in await read_by(issue, "# Report ledger")
    # That entry has no block of another shape, as the last release writes none: it is the newest all the same.
    result = await server.report_ledger(issue, "Building.", {"phase": "BUILD", "layers": {"bias": 1}})
    assert result["phase"] == "BUILD"
    assert '"decision": "a"' in await read_by(issue, "# Report ledger")


# ---- with a record: saved by `post-comment`, read by the next step -------------------------------------------------

POSTED = [kind for kind in AFTER if records.KINDS[kind].tool == "post-comment"]
ROWS = "- `app/search.py`: PROJ-2"
LIMIT_SAYS = "characters and the limit is"


def of(kind: str, *sources: str, **change: Any) -> dict[str, Any]:
    """A `record` argument with every field; a ledger's follows nothing unless `change` says so."""
    fields = {**AFTER[kind][1], **({"follows": None, "also_seen": []} if kind == "mvp-ledger" else {}), **change}
    return {"kind": kind, "fields": fields, "sources": [{"what": word, "ref": PR_URL} for word in sources]}


async def save(issue: str, record: dict[str, Any], human: str = "Why.", detail: str = ROWS) -> dict[str, Any]:
    return await server.post_comment(issue, human, detail, record)


async def refused(issue: str, record: dict[str, Any], human: str = "Why.", detail: str = ROWS) -> str:
    with pytest.raises(server.ToolError) as raised:
        await server.post_comment(issue, human, detail, record)
    return str(raised.value)


async def listed(issue: str) -> list[str]:
    return (await server.get_issue(issue)).get("records", [])


async def ids(held: StandIn, issue: str) -> list[str]:
    """The id that a read gives each comment, oldest first."""
    return [comment["id"] for comment in (await held.read_comments(issue))["comments"]]


@both_flavours
@pytest.mark.parametrize("kind", POSTED)
async def test_each_kind_is_saved_and_the_next_step_gets_its_fields(held, kind):
    issue = await new_ticket(held)
    heading, fields = AFTER[kind]

    saved = await save(issue, of(kind, "spec", **({"follows": None, "also_seen": []} if kind == "mvp-ledger" else {})))

    assert (saved["kind"], saved["state"]) == (kind, "checked") and "warnings" not in saved, saved
    assert "name" not in saved and "version" not in saved, "nothing is said of what the kind has not"
    body = await read_by(issue, heading)
    assert body.startswith(f"{heading}\n\n") and ROWS in body
    data = json.loads(body.split("```json\n")[1].split("\n```")[0])
    assert data["body"] == ({**fields, "follows": None, "also_seen": []} if kind == "mvp-ledger" else fields)
    (comment,) = await ids(held, issue)
    assert await listed(issue) == [f"{kind}: checked, comment {comment} by First Person"]


BROKEN: dict[str, tuple[dict[str, Any], list[str]]] = {
    "run": (of("run", reviewed_sha="HEAD", pr=7), ["fields.reviewed_sha: must be a full", "fields.pr: "]),
    "spike": (of("spike", colour="red", artifact=3), ["fields.colour: is not a field", "fields.artifact: "]),
    "mvp-brief": (of("mvp-brief", "plan", scope="a page"), ["fields.scope: is not a field", "sources.0.what: must be"]),
    "mvp-ledger": (
        of("mvp-ledger", hold={"since": "x", "side_effect": "y"}, rules=None),
        ["fields.hold.target: is missing", "fields.rules: "],
    ),
    "mvp-reference": (of("mvp-reference", sha="", mvp="a b"), ["fields.sha: ", "fields.mvp: must be an id"]),
    "mvp-manifest": (of("mvp-manifest", tasks=["a b"], groups=1), ["fields.tasks.0: must be", "fields.groups: "]),
}


@both_flavours
@pytest.mark.parametrize("kind", POSTED)
async def test_a_broken_one_is_refused_with_every_fault_and_nothing_is_posted(held, kind):
    issue = await new_ticket(held)
    record, says = BROKEN[kind]
    heading = AFTER[kind][0]

    message = await refused(issue, record, f"#{heading}: more\n\nWhy.")
    assert message.startswith("Nothing was posted.") and [part for part in says if part not in message] == [], message
    checked = await server.record_check(record, issue, "Why.", ROWS)
    assert checked["valid"] is False and len(checked["errors"]) == len(says), checked

    words = await refused(issue, record, f"{heading}: more\n\nWhy.")
    assert "human: opens with" in words, "words after the heading would be lost, so they are named"
    if kind != "mvp-brief":  # a brief has no field, so nothing of it can be missing
        assert message.endswith(f"Then post without `record`, with `{heading}` as the first line of `human`.")
    assert await held.read_comments(issue) == {"issue": issue, "comments": [], "comments_truncated": False}


@both_flavours
@pytest.mark.parametrize("kind", POSTED)
async def test_a_comment_in_the_form_of_the_last_release_above_a_checked_one_is_the_current_one(held, kind):
    issue = await new_ticket(held)
    heading = AFTER[kind][0]
    await save(issue, of(kind, "spec"))
    assert len(await listed(issue)) == 1

    await held.as_user("Second Person").post_comment(issue, server._two_part("human", f"{heading}: again\n\nX.", "y"))

    assert await listed(issue) == [], "the checked one is out of date, and nothing is wrong with the newest"
    current = records.newest((await held.read_comments(issue))["comments"], kind)
    assert current and current["author"] == "Second Person"
    assert "\n\nX." in await read_by(issue, heading)


@both_flavours
async def test_a_kind_that_another_tool_saves_is_refused_and_that_tool_is_named(held):
    issue = await new_ticket(held)
    for kind, tool in (("report", "report-ledger"), ("pr", "pr_comment")):
        given = {"kind": kind, "fields": AFTER[kind][1]}
        for message in (await refused(issue, given), await refused(issue, None, f"{AFTER[kind][0]}\n\nWhy.")):  # ty: ignore[invalid-argument-type]
            assert message.startswith(f"Nothing was posted: only `{tool}` saves"), message
    with pytest.raises(server.ToolError, match="only `report-ledger` saves"):
        await server.record_check({"kind": "report"})
    assert await ids(held, issue) == []


@both_flavours
async def test_a_run_that_names_no_plan_is_saved_and_told_so(held):
    issue = await new_ticket(held)
    checked = await server.record_check(of("run", "usage log"), issue, "Why.", ROWS)
    assert checked["valid"] is True and "`spec`" in checked["warnings"][0], checked
    assert "warnings" not in await server.record_check(of("run", "spec"), issue, "Why.", ROWS)
    saved = await save(issue, of("run", "usage log"))
    assert (saved["state"], saved["warnings"]) == ("checked", checked["warnings"])


@both_flavours
async def test_a_credential_that_a_comment_shows_is_said_before_all_else(held, monkeypatch):
    issue = await new_ticket(held)
    record, human = of("run", "usage log"), "It used hunter2hunter2."
    held.delay_comment(1)
    held.lose_reply()
    with pytest.raises(server.ToolError):
        await server.post_comment(issue, human, ROWS, record)
    monkeypatch.setenv("SY_TEST_TOKEN", "hunter2hunter2")

    credential, plan = (await server.post_comment(issue, human, ROWS, record))["warnings"]

    assert credential.startswith("A credential that `scrub` names stands in ") and "names no `spec`" in plan


@both_flavours
async def test_a_manifest_needs_its_rows(held):
    assert "agent_detail: is empty" in await refused(await new_ticket(held), of("mvp-manifest"), detail=" ")


# ---- two sessions on one MVP ---------------------------------------------------------------------------------------


@both_flavours
async def test_an_entry_from_an_old_read_is_saved_and_names_the_one_it_did_not_see(held):
    issue = await new_ticket(held)
    await save(issue, of("mvp-ledger"))
    theirs = held.as_user("Second Person")
    (first,) = await ids(held, issue)
    await theirs.post_comment(issue, server._two_part("human", "# MVP ledger: a rule\n\nX.", LEDGER))
    second = (await ids(held, issue))[-1]

    stale = await save(issue, of("mvp-ledger", follows=first))

    says = (
        "added {} after the entry you read: compare its rules, decisions, deploys, hold, bugs, harvest and "
        "`read_on_resume` with yours, and give what should still stand in a next entry, and name it there in "
        "`also_seen`."
    )
    assert (stale["state"], stale["warnings"]) == ("checked", [f"Second Person {says.format(second)}"]), stale
    third = (await ids(held, issue))[-1]
    between = f"comment {second} by Second Person stands before it, and nothing shows that it had that: read both"
    assert await listed(issue) == [f"mvp-ledger: checked, comment {third} by First Person. {between}"]

    blind = await save(issue, of("mvp-ledger"), "No read at all.")
    assert "their rules, decisions, deploys, hold, bugs, harvest" in blind["warnings"][0], blind
    assert all(f"added {comment}" in blind["warnings"][0] for comment in (first, second, third))

    last = (await ids(held, issue))[-1]
    overlooked = await save(issue, of("mvp-ledger", follows=last), "On the newest one.")
    assert f"added {third} and nothing shows that the entry you built on had" in str(overlooked["warnings"]), overlooked
    assert "stands before" in str(await listed(issue)), "an entry that only stands above them ends no warning"

    last = (await ids(held, issue))[-1]
    assert "warnings" not in await save(
        issue, of("mvp-ledger", follows=last, also_seen=[second, f"#{third}"]), "Carried over."
    )
    assert "stands before" not in str(await listed(issue)), "the entry that names them ends it"
    last = (await ids(held, issue))[-1]
    assert "warnings" not in await save(issue, of("mvp-ledger", follows=last), "Next.")
    assert "stands before" not in str(await listed(issue)), "and for good"


@both_flavours
async def test_after_a_clash_no_entry_goes_on_in_silence_until_one_has_what_the_other_decided(held):
    issue = await new_ticket(held)
    await save(issue, of("mvp-ledger", decisions=[]))
    (first,) = await ids(held, issue)
    ana, ben = ({"decision": f"Keep {name}", "why": "asked"} for name in ("a", "b"))
    await save(issue, of("mvp-ledger", follows=first, decisions=[ana]), "Ana.")
    await save(issue, of("mvp-ledger", follows=first, decisions=[ben]), "Ben.")
    _, hers, his = await ids(held, issue)

    for n in range(3):
        last = (await ids(held, issue))[-1]
        saved = await save(issue, of("mvp-ledger", follows=last, decisions=[ben]), f"Overlooked, {n}.")
        assert f"added {hers} and nothing shows that the entry" in str(saved["warnings"]) and his not in str(
            saved["warnings"]
        ), saved
        assert f"comment {hers} by" in str(await listed(issue))

    last = (await ids(held, issue))[-1]
    named = of("mvp-ledger", follows=last, also_seen=[hers], decisions=[ben])
    (warning,) = (await save(issue, named, "Named, not carried."))["warnings"]
    assert warning.startswith(f"This entry names {hers} by First Person") and "some of its `decisions`" in warning
    assert "stands before" not in str(await listed(issue)), "left out on purpose is said once, and not for ever"


@both_flavours
async def test_the_entry_it_follows_can_be_named_as_the_save_of_it_named_it(held):
    """On one of the trackers the answer to a post and a later read give a comment different ids."""
    issue = await new_ticket(held)
    saved = await save(issue, of("mvp-ledger"))
    typed = (saved["comment_id"], saved["url"], f"comment {saved['comment_id']}", f"#{saved['comment_id']}")
    for n, name in enumerate(typed):
        answer = await save(issue, of("mvp-ledger", follows=name), f"Entry {n}.")
        assert ("warnings" in answer) is (n > 0), "each later one skips the ones between"
        stored = records.parse((await held.read_comments(issue))["comments"][-1]["body"])
        assert stored and stored.record
        assert stored.record.model_dump()["body"]["follows"] == (await ids(held, issue))[0]


HOLD = {"target": "test site", "since": "2026-01-02", "side_effect": "users see the new page"}


@both_flavours
@pytest.mark.parametrize("lost", ["deleted", "cut out", "typed wrongly", "a real fork"])
async def test_a_hold_that_was_released_is_not_asked_for_again_when_the_way_back_is_lost(held, lost):
    """1 holds the site and 2 releases it. Whatever breaks the way from the newest to 1, nobody is told to reopen it."""
    issue = await new_ticket(held)
    await save(issue, of("mvp-ledger", hold=HOLD, change="hold"), "Held.")
    (first,) = await ids(held, issue)
    follows = "nonsense" if lost == "typed wrongly" else first
    await save(issue, of("mvp-ledger", follows=follows, hold=None, change="hold"), "Released.")
    released = (await ids(held, issue))[-1]
    if lost == "a real fork":
        await save(issue, of("mvp-ledger", follows=first, hold=HOLD), "Beside it, from the older one.")
        released = (await ids(held, issue))[-1]
    await save(issue, of("mvp-ledger", follows=released, hold=None), "Next.")
    *_, last = await ids(held, issue)
    with held._state() as state:
        _, record = held._find(state, issue)
        for one in [one for one in record["comments"] if held._read_id(one) == released]:
            if lost == "deleted":
                record["comments"].remove(one)
    if lost == "cut out":
        body = next(one["body"] for one in (await held.read_comments(issue))["comments"] if one["id"] == released)
        held.edit_comment(issue, released, body.split("```json")[0].rstrip() + "\n\n</details>\n")

    told = (await save(issue, of("mvp-ledger", follows=last, hold=None), "After."))["warnings"]

    assert len(told) == 1, told
    assert "nothing shows that the entry you built on had it: compare its rules" in told[0], told
    assert "give what should still stand in a next entry" in told[0] and "carry" not in told[0], told
    (read,) = await listed(issue)
    assert "nothing shows that it had that" in read and "was not built" not in read, read


@both_flavours
async def test_a_base_that_is_more_than_one_reference_is_refused_and_an_id_from_nowhere_is_named(held):
    issue = await new_ticket(held)
    saved = await save(issue, of("mvp-ledger"))
    for more in (f"{saved['comment_id']}, not 11", f"nothing from {saved['comment_id']}", f"10 and {saved['url']}"):
        with pytest.raises(server.ToolError, match="one comment, by its id or link and no other word"):
            await save(issue, of("mvp-ledger", follows=more), "Next.")
    assert len(await ids(held, issue)) == 1, "nothing was posted"
    (warning,) = (
        await save(issue, of("mvp-ledger", follows=saved["comment_id"], also_seen=["77777"]), "With one from nowhere.")
    )["warnings"]
    assert warning == "`also_seen` names `77777`, and no entry of this ledger on the ticket has that id."


@both_flavours
async def test_of_many_entries_that_were_left_out_the_last_five_are_named_and_the_rest_counted(held):
    issue = await new_ticket(held)
    for n in range(8):
        saved = await save(issue, of("mvp-ledger"), f"Entry {n}, made from no read.")
    listed_ids = await ids(held, issue)
    (warning,) = saved["warnings"]
    assert [one in warning for one in listed_ids[:7]] == [False] * 2 + [True] * 5
    assert ", with 2 more before them, after the entry you read: compare their rules" in warning, warning


@both_flavours
async def test_an_entry_that_follows_nothing_on_the_ticket_is_told_so_and_not_that_every_older_one_was_missed(held):
    issue = await new_ticket(held)
    await save(issue, of("mvp-ledger"))
    (warning,) = (await save(issue, of("mvp-ledger", follows="99999"), "Next."))["warnings"]
    assert (
        warning.startswith("`99999`, which it was built on, does not stand before it") and "compare its" not in warning
    )
    assert "give what should still stand in a next entry" in warning


@both_flavours
async def test_a_verdict_that_was_said_before_is_told_which_one_is_current(held):
    issue = await new_ticket(held)
    for words in ("Stop.", "Go on."):
        assert "warnings" not in await save(issue, of("spike"), words)
    second = (await ids(held, issue))[-1]
    again = await save(issue, of("spike"), "Stop.")
    assert again["already_saved"] and again["warnings"][0].startswith(f"Comment {second} by First Person stands above")


@both_flavours
@pytest.mark.parametrize("arrived", [True, False], ids=["it had arrived", "it had not"])
async def test_a_lost_entry_is_not_put_on_top_of_a_colleagues_newer_one(held, arrived):
    issue = await new_ticket(held)
    await save(issue, of("mvp-ledger"))
    (first,) = await ids(held, issue)
    mine = of("mvp-ledger", follows=first)
    (held.lose_reply if arrived else held.fail_post)()
    await refused(issue, mine)
    await held.as_user("Second Person").post_comment(issue, todays("# MVP ledger"))
    before = await ids(held, issue)

    if arrived:
        again = await save(issue, mine)
        assert (again["state"], again["already_saved"]) == ("checked", True), again
    else:
        message = await refused(issue, mine)
        assert message.startswith("Nothing was posted now."), message
        assert f"Second Person added {before[-1]} after" in message and "as `follows`" in message, message
    assert await ids(held, issue) == before


@both_flavours
async def test_a_lost_entry_with_nothing_new_since_is_posted_by_the_same_call(held):
    issue = await new_ticket(held)
    await save(issue, of("mvp-ledger"))
    mine = of("mvp-ledger", follows=(await ids(held, issue))[0])
    held.fail_post()
    await refused(issue, mine)
    again = await save(issue, mine)
    assert again["state"] == "checked" and "warnings" not in again
    assert len(await ids(held, issue)) == 2


@both_flavours
async def test_what_an_entry_did_not_see_is_said_even_when_no_read_shows_the_entry_yet(held):
    issue = await new_ticket(held)
    await save(issue, of("mvp-ledger"))
    held.delay_comment(2)
    saved = await save(issue, of("mvp-ledger"), "Again.")
    assert saved["state"] == "unconfirmed" and "First Person added" in saved["warnings"][-1], saved


@both_flavours
async def test_on_a_cut_thread_an_entry_is_saved_and_told_what_was_not_seen(held, monkeypatch):
    issue = await new_ticket(held)
    whole = held.read_comments

    async def cut(issue: str) -> dict:
        return {**await whole(issue), "comments_truncated": True}

    monkeypatch.setattr(held, "read_comments", cut)
    saved = await save(issue, of("mvp-ledger"))
    assert saved["state"] == "checked" and "was cut" in saved["warnings"][0], saved


@both_flavours
async def test_a_ledger_that_is_too_long_may_go_in_the_old_form_and_another_kind_may_not(held):
    """A hold that cannot be released would keep people off the target for good."""
    issue = await new_ticket(held)
    message = await refused(issue, of("mvp-ledger", rules=["x" * 70_000]))
    assert LIMIT_SAYS in message and "counts twice" not in message, message
    assert message.endswith("Then post without `record`, with `# MVP ledger` as the first line of `human`.")
    other = await refused(issue, of("spike", artifact="x" * 70_000))
    assert LIMIT_SAYS in other and "counts twice" in other and "without `record`" not in other, other


@both_flavours
async def test_a_ledger_that_was_edited_or_cut_sends_the_reader_to_the_rules_in_its_data(held):
    issue = await new_ticket(held)
    saved = await save(issue, of("mvp-ledger"))
    (body,) = [comment["body"] for comment in (await held.read_comments(issue))["comments"]]
    held.edit_comment(issue, saved["comment_id"], body.replace("Why.", "Changed."))
    says = (
        "its rules, decisions, deploys, bugs and `read_on_resume` stand only in its data: read them there and confirm "
        "them with the person"
    )
    assert says in (await listed(issue))[0]

    held.cut_comment(len(body) - 60)
    cut = await save(issue, of("mvp-ledger"), "Another.")
    assert cut["state"] == "broken" and says in cut["warnings"][0], cut
    assert "works from its text" not in cut["warnings"][0], "its text has no rules"


# ---- release 1.64.0 on the same ticket -----------------------------------------------------------------------------

READS = """
import json, sys
from pathlib import Path
from sy_tools import server, tracker

assert Path(tracker.__file__).is_relative_to(Path.cwd()), tracker.__file__
given = json.load(sys.stdin)
comments = [{"body": body} for body in given["bodies"]]
found = {heading: tracker.latest_comment(comments, heading)["comments"] for heading in given["headings"]}
state = server._ledger_snapshot(found["# Report ledger"][0]["body"])
print(json.dumps({"found": found, "phase": state and state.phase}))
"""


@release
@both_flavours
async def test_release_1_64_0_finds_each_new_comment_and_what_it_looks_for_in_it(held):
    issue = await new_ticket(held)
    bodies = {}
    for kind in POSTED:
        await save(issue, of(kind, "spec"))
        bodies[AFTER[kind][0]] = (await held.read_comments(issue))["comments"][-1]["body"]
    # As the tool that saves it will: the record below the ledger's own block.
    await server.report_ledger(issue, "The brief.", first_ledger())
    ledger = (await held.read_comments(issue))["comments"][-1]["body"]
    made = records.new_record(
        records.draft({"kind": "report", "fields": {"follows": None}}, str),
        on=issue,
        write="w-1",
        program="1.65.0",
        for_="Ana",
        approved_at="",
    )
    own = ledger[ledger.index("```json\n") : ledger.rindex("\n```") + 4]
    ledger = server._two_part("human", *records.compose(made, "The brief.", own))
    bodies["# Report ledger"] = held.as_read(ledger)
    given = {"bodies": [*bodies.values()][::-1], "headings": [*bodies]}

    done = subprocess.run(
        [sys.executable, "-c", READS], cwd=RELEASE, input=json.dumps(given), capture_output=True, text=True, timeout=60
    )

    assert done.returncode == 0, done.stderr
    read = json.loads(done.stdout)
    assert {heading: found[0]["body"] for heading, found in read["found"].items()} == bodies
    assert read["phase"] == "INTAKE", "the ledger's own block stands beside the record"
    assert "\n\nApproach: doit\n\n" in bodies["# Ship retrospective"]
    assert "\n\nApproach: mvp\n\n" in bodies["# MVP reference"]
    for says in ("- change: hold\n", "- hold: ", "- harvest: none\n", "Answers come from the live index."):
        assert says in bodies["# MVP ledger"], says
