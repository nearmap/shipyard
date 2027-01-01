"""The report ledger on a ticket: what each later step reads in it, and release 1.64.0 and this checkout in turns."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
from typing import Any

import anyio
import pytest

from sy_tools import config, records, report_ledger, server
from sy_tools.tests.test_records import HOSTILE
from sy_tools.tests.tracker.test_mixed_versions import RELEASE, release
from sy_tools.tests.tracker.test_record_save import ODD, _odd_posts, _odd_reads
from sy_tools.tests.tracker.test_stand_in import StandIn, new_ticket, stand_in, use_config

both_flavours = pytest.mark.parametrize("flavour", ["rich", "markdown"])
pytestmark = pytest.mark.anyio

FIRST: dict[str, Any] = {
    "version": 1,
    "rigour": "quick",
    "phase": "INTAKE",
    "sign_off": "none",
    "comment_mode": "live",
    "layers": {},
    "brief": "Do the *sensors* read high?\n\n```\n</details>\n```",
    "style_contract": None,
    "record_extras": ["buying advice"],
    "decisions": [{"decision": "drop site 4", "why": "no reference value"}],
    "assumptions": [{"assumption": "means are per site", "question": "Q1", "answer": None}],
    "artifacts": [{"name": "draft", "url": "https://example.com/a", "version": "v1"}],
    "data": [{"path": "data/readings.csv", "rows": 720, "sha256": "a" * 64}],
    "checks": [{"check": "claims", "verdict": "PASS"}],
    "head": None,
}
"""Every field of a run's first entry. The block that holds them has these keys and `schema`, and no other."""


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


async def thread(held: StandIn, issue: str) -> list[dict[str, Any]]:
    return (await held.read_comments(issue))["comments"]


def state_in(body: str) -> dict[str, Any]:
    """The run's state in an entry, cut out by its fences alone rather than by the tool's own reader."""
    found = [json.loads(part.split("\n```")[0]) for part in body.split("```json\n")[1:]]
    (state,) = [block for block in found if block["schema"] == "shipyard.report_ledger.v1"]
    return state


async def newest(issue: str) -> str:
    """The one comment that the report skill, a re-plan and the tracker contract look for."""
    (comment,) = (await server.get_issue(issue, "# Report ledger"))["comments"]
    return comment["body"]


def decided(name: str) -> dict[str, str]:
    return {"decision": name, "why": f"because of {name}"}


# ---- what a later step reads ---------------------------------------------------------------------------------------


@both_flavours
async def test_the_newest_entry_gives_a_later_step_the_whole_state_and_the_words_for_the_person(held):
    issue = await new_ticket(held)
    await server.report_ledger(issue, "The brief.", FIRST)
    await held.post_comment(issue, "## Report ledger looks good\n\nA person's note.")

    body = await newest(issue)

    assert body.startswith("# Report ledger\n\nThe brief.\n\n<details>")
    assert state_in(body) == {"schema": "shipyard.report_ledger.v1", **FIRST}
    assert list(state_in(body)) == ["schema", *FIRST], "not one key more or less, and in this order"
    assert state_in(server._agent_half(body)) == state_in(body)


@both_flavours
async def test_a_released_report_says_so_in_the_words_the_tracker_contract_looks_for(held):
    issue = await new_ticket(held)
    await server.report_ledger(issue, "The brief.", FIRST)
    for phase in ("PLAN", "BUILD", "HANDOVER"):
        await server.report_ledger(issue, f"To {phase}.", {"phase": phase})
        assert '"sign_off": "awaited"' not in await newest(issue)

    result = await server.report_ledger(issue, "Released.", {"sign_off": "awaited"})

    assert '"sign_off": "awaited"' in await newest(issue)
    assert (result["version"], result["phase"], result["layers"], result["sign_off"]) == (1, "HANDOVER", {}, "awaited")


# ---- release 1.64.0 on the same ticket -----------------------------------------------------------------------------

RUN = """
import asyncio, json, sys
from pathlib import Path
from sy_tools import server, tracker

given = json.load(sys.stdin)
assert Path(server.__file__).is_relative_to(Path.cwd()), server.__file__
assert json.loads(Path(".claude-plugin/plugin.json").read_text())["version"] == "1.64.0"
sent = []

class Adapter:
    body_limit = given["body_limit"]

    async def get_issue(self, issue, latest_comment_heading):
        return {"comments_truncated": False, **tracker.latest_comment(given["newest_first"], latest_comment_heading)}

    async def post_comment(self, issue, body):
        sent.append(body)
        return {"id": issue, "comment_id": "1", "url": ""}

server.tracker.adapter = lambda: Adapter()
answer = asyncio.run(server.report_ledger("PROJ-1", given["human"], given["fields"]))
print(json.dumps({"body": sent[0], "answer": answer}))
"""


async def read_and_made_by_the_release(held: StandIn, issue: str, human: str, fields: dict[str, Any]) -> str:
    """The entry that release 1.64.0's own `report-ledger` makes of the ticket as it is now."""
    read = await thread(held, issue)
    done = subprocess.run(
        [sys.executable, "-c", RUN],
        cwd=RELEASE,
        input=json.dumps({"newest_first": read[::-1], "human": human, "fields": fields, "body_limit": held.body_limit}),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)["body"]


async def by_the_release(held: StandIn, issue: str, human: str, fields: dict[str, Any]) -> None:
    theirs = held.as_user("Second Person")
    await theirs.post_comment(issue, await read_and_made_by_the_release(held, issue, human, fields))


@release
@both_flavours
@pytest.mark.parametrize("release_first", [True, False], ids=["1.64.0 first", "this one first"])
async def test_the_two_releases_take_turns_on_one_ledger_and_nothing_is_lost(held, release_first):
    issue = await new_ticket(held)
    turns: list[dict[str, Any]] = [
        FIRST,
        {"phase": "PLAN", "decisions": [decided("two")], "style_contract": "docs/style.md"},
        {"phase": "BUILD", "decisions": [decided("three")], "layers": {"bias": 1}},
        {"decisions": [decided("four")], "layers": {"bias": 2}, "head": "abc1234"},
        {"phase": "HANDOVER", "decisions": [decided("five")], "sign_off": "awaited"},
    ]
    for turn, fields in enumerate(turns):
        if (turn % 2 == 0) == release_first:
            await by_the_release(held, issue, f"Entry {turn}.", fields)
        else:
            await server.report_ledger(issue, f"Entry {turn}.", fields)

    assert state_in(await newest(issue)) == {
        "schema": "shipyard.report_ledger.v1",
        **FIRST,
        "phase": "HANDOVER",
        "sign_off": "awaited",
        "layers": {"bias": 2},
        "style_contract": "docs/style.md",
        "head": "abc1234",
        "decisions": [*FIRST["decisions"], *map(decided, ("two", "three", "four", "five"))],
    }
    authors = [comment["author"] for comment in await thread(held, issue)]
    assert authors.count("Second Person") == (3 if release_first else 2) and len(authors) == 5


@release
@both_flavours
async def test_an_entry_of_the_last_release_is_read_with_no_warning(held):
    issue = await new_ticket(held)
    await by_the_release(held, issue, "The brief.", FIRST)

    (comment,) = await thread(held, issue)
    read = records.parse(comment["body"])

    assert read and (read.kind, read.state, read.warning) == ("report", "old", None)
    assert "records" not in await server.get_issue(issue)
    assert "warnings" not in await server.report_ledger(issue, "The plan.", {"phase": "PLAN"})


# ---- the record beside the state: saved once, on the newest entry --------------------------------------------------

PLAN = {"phase": "PLAN", "decisions": [decided("plan")]}
BUILD = {"phase": "BUILD", "decisions": [decided("build")]}


def record_in(body: str) -> dict[str, Any]:
    (record,) = [
        block
        for part in body.split("```json\n")[1:]
        if (block := json.loads(part.split("\n```")[0]))["schema"] == "shipyard.record.v1"
    ]
    return record


async def refused(issue: str, human: str, fields: dict[str, Any]) -> str:
    with pytest.raises(server.ToolError) as raised:
        await server.report_ledger(issue, human, fields)
    return str(raised.value)


async def names(issue: str) -> list[str]:
    """The decisions of the newest entry, in its order."""
    return [one["decision"] for one in state_in(await newest(issue))["decisions"]]


def copies(tmp_path: Path) -> list[Path]:
    """Every finished entry that is still kept on disk."""
    return sorted(tmp_path.rglob("records/*.json"))


async def begun(held: StandIn) -> str:
    """A ticket with a run's first entry."""
    issue = await new_ticket(held)
    await server.report_ledger(issue, "The brief.", FIRST)
    return issue


@both_flavours
async def test_each_entry_says_which_one_it_was_built_on_and_a_later_read_checks_it(held, tmp_path):
    issue = await new_ticket(held)

    first = await server.report_ledger(issue, "The brief.", FIRST)
    second = await server.report_ledger(issue, "The plan.", PLAN)

    one, two = await thread(held, issue)
    assert [record_in(entry["body"])["body"] for entry in (one, two)] == [
        {"follows": None, "also_seen": []},
        {"follows": one["id"], "also_seen": []},
    ]
    for saved in (first, second):
        assert (saved["kind"], saved["state"]) == ("report", "checked"), saved
        assert "warnings" not in saved and "already_saved" not in saved
    assert (second["phase"], second["scrub"]["redactions"]) == ("PLAN", 0)
    assert (await server.get_issue(issue))["records"] == [f"report: checked, comment {two['id']} by First Person"]
    assert "follows" not in state_in(two["body"]) and copies(tmp_path) == []


@both_flavours
async def test_a_broken_entry_is_refused_with_every_fault_and_leaves_nothing(held, tmp_path):
    issue = await begun(held)
    before = await thread(held, issue)

    message = await refused(issue, "The plan.", {"phase": "LATER", "brief": "", "data": [{"path": "d"}], "colour": 1})

    assert message.startswith("Nothing was posted.")
    assert [at for at in ("phase: ", "brief: ", "data.0.sha256: ", "colour: ") if at not in message] == [], message
    assert await thread(held, issue) == before and copies(tmp_path) == []


@both_flavours
@pytest.mark.parametrize("text", HOSTILE)
async def test_hostile_text_in_a_field_is_stored_as_it_was_given(held, text):
    issue = await new_ticket(held)
    fields = {**FIRST, "brief": text, "decisions": [{"decision": text, "why": text}], "record_extras": [text]}

    saved = await server.report_ledger(issue, "The brief.", fields)

    assert saved["state"] == "checked", saved
    assert state_in(await newest(issue)) == {"schema": "shipyard.report_ledger.v1", **fields}


# ---- a lost reply --------------------------------------------------------------------------------------------------


@both_flavours
@pytest.mark.parametrize("arrived", [True, False], ids=["it had arrived", "it had not"])
async def test_a_lost_reply_makes_no_second_entry(held, tmp_path, arrived):
    issue = await begun(held)
    (held.lose_reply if arrived else held.fail_post)()
    assert "not known whether" in await refused(issue, "The plan.", PLAN)
    (kept,) = copies(tmp_path)

    again = await server.report_ledger(issue, "The plan.", PLAN)

    assert again["state"] == "checked" and "warnings" not in again, again
    assert again.get("already_saved", False) is arrived
    assert (again["phase"], again["sign_off"]) == ("PLAN", "none")
    assert record_in((await thread(held, issue))[-1]["body"])["write"] == kept.stem, "it is the same save"
    assert len(await thread(held, issue)) == 2 and copies(tmp_path) == []
    assert (await server.report_ledger(issue, "The plan.", PLAN))["already_saved"] is True
    assert len(await thread(held, issue)) == 2


@both_flavours
async def test_other_fields_under_the_same_words_are_another_entry(held):
    issue = await begun(held)
    for name in ("one", "two"):
        assert "already_saved" not in await server.report_ledger(issue, "A decision.", {"decisions": [decided(name)]})
    assert await names(issue) == ["drop site 4", "one", "two"]


@both_flavours
async def test_a_lost_entry_is_merged_again_onto_what_a_colleague_added_since(held, tmp_path):
    issue = await begun(held)
    held.fail_post()
    await refused(issue, "The plan.", PLAN)
    (lost,) = copies(tmp_path)
    await held.as_user("Second Person").post_comment(issue, await without_record(held, issue, "theirs"))
    theirs = (await thread(held, issue))[-1]["id"]

    held.fail_post()
    await refused(issue, "The plan.", PLAN)
    (anew,) = set(copies(tmp_path)) - {lost}
    saved = await server.report_ledger(issue, "The plan.", PLAN)

    entries = await thread(held, issue)
    record = record_in(entries[-1]["body"])
    assert saved["state"] == "checked" and "warnings" not in saved, saved
    assert (len(entries), record["body"]["follows"]) == (3, theirs)
    assert record["write"] == anew.stem, "nothing was added after the second try, so that one goes as it was"
    assert await names(issue) == ["drop site 4", "theirs", "plan"]
    assert copies(tmp_path) == [], "no try is left to be sent again"


async def without_record(held: StandIn, issue: str, decision: str, on: int = -1) -> str:
    """The entry that a session of the last release makes on the entry `on`, with one more decision."""
    state = state_in((await thread(held, issue))[on]["body"])
    state["decisions"].append(decided(decision))
    return server._two_part("human", "# Report ledger\n\nTheirs.", f"```json\n{json.dumps(state)}\n```")


@both_flavours
async def test_a_call_made_before_is_not_an_answer_for_what_was_added_since(held):
    issue = await begun(held)
    held.lose_reply()
    await refused(issue, "Again.", {"phase": "PLAN", "head": "aaa"})
    await server.report_ledger(issue, "Built.", {"phase": "BUILD", "head": "bbb"})
    entries = await thread(held, issue)

    again = await server.report_ledger(issue, "Again.", {"phase": "PLAN", "head": "aaa"})

    assert (again["already_saved"], again["phase"]) == (True, "BUILD"), "the state is the one that stands now"
    (warning,) = again["warnings"]
    assert warning.startswith(f"Comment {entries[-1]['id']} by First Person stands above it by now"), warning
    assert "change a word" in warning and await thread(held, issue) == entries
    await held.as_user("Eve\n# X").post_comment(issue, await without_record(held, issue, "theirs"))
    (warning,) = (await server.report_ledger(issue, "Again.", {"phase": "PLAN", "head": "aaa"}))["warnings"]
    assert "by 'Eve\\n# X' stands above it" in warning, "a name is no text of ours"
    assert (await server.report_ledger(issue, "Again, then.", {"phase": "PLAN", "head": "aaa"}))["phase"] == "PLAN"
    assert state_in(await newest(issue))["head"] == "aaa"


@both_flavours
async def test_an_entry_that_no_read_shows_yet_is_waited_for_and_not_built_past(held, tmp_path):
    issue = await begun(held)
    held.delay_comment(3)

    first = await server.report_ledger(issue, "The plan.", PLAN)
    message = await refused(issue, "Building.", BUILD)

    assert (first["state"], first["phase"], len(first["warnings"])) == ("unconfirmed", "PLAN", 1), first
    assert message.startswith("Nothing was posted: this machine added comment ") and first["comment_id"] in message
    assert str(copies(tmp_path)[0]) in message and first["url"] in message
    again = await server.report_ledger(issue, "The plan.", PLAN)
    assert (again["state"], again["already_saved"]) == ("unconfirmed", True)
    assert (await server.report_ledger(issue, "Building.", BUILD))["phase"] == "BUILD"
    assert await names(issue) == ["drop site 4", "plan", "build"]


@both_flavours
async def test_another_record_that_no_read_shows_yet_does_not_stop_the_ledger(held):
    issue = await begun(held)
    held.delay_comment(9)
    spike = {"kind": "spike", "fields": {"artifact": None, "room_findings": []}}
    assert (await server.post_comment(issue, "It works.", "- gain: 4x", spike))["state"] == "unconfirmed"
    assert (await server.report_ledger(issue, "The plan.", PLAN))["state"] == "checked"


@pytest.mark.parametrize(
    ("flavour", "typed"),
    [("rich", str.lower), ("markdown", lambda url: url.rsplit("/", 1)[1])],
    ids=["rich", "markdown"],
)
async def test_the_same_ticket_under_another_name_is_the_same_ledger(held, typed):
    issue = await begun(held)
    held.lose_reply()
    await refused(issue, "The plan.", PLAN)
    assert typed(issue) != issue
    assert (await server.report_ledger(typed(issue), "The plan.", PLAN))["already_saved"] is True
    assert len(await thread(held, issue)) == 2


@both_flavours
async def test_a_credential_learned_after_a_lost_try_is_not_sent_with_it(held, monkeypatch):
    issue = await begun(held)
    held.fail_post()
    given = {"phase": "PLAN", "decisions": [decided("use correct-horse")]}
    await refused(issue, "With correct-horse.", given)
    monkeypatch.setenv("SY_TEST_LEDGER_TOKEN", "correct-horse")

    saved = await server.report_ledger(issue, "With correct-horse.", given)

    assert saved["state"] == "checked" and saved["scrub"]["scrubbed_vars"] == ["SY_TEST_LEDGER_TOKEN"]
    assert "correct-horse" not in (await newest(issue)) and "use <REDACTED:SY_TEST_LEDGER_TOKEN>" in await newest(issue)


USES = {"phase": "PLAN", "decisions": [decided("use correct-horse")]}


async def try_that_shows_late(held: StandIn, issue: str, monkeypatch, reads: int) -> None:
    """A try at `USES` whose reply is lost, that `reads` reads miss, and that holds what is a credential by now."""
    held.delay_comment(reads)
    held.lose_reply()
    await refused(issue, "The plan.", USES)
    monkeypatch.setenv("SY_TEST_LEDGER_TOKEN", "correct-horse")


@both_flavours
@pytest.mark.parametrize("reads", [1, 2], ids=["at the read back", "after it was confirmed"])
async def test_an_earlier_try_that_shows_late_is_named_for_its_credential(held, monkeypatch, reads):
    issue = await begun(held)
    await try_that_shows_late(held, issue, monkeypatch, reads)

    first = await server.report_ledger(issue, "The plan.", USES)
    second = await server.report_ledger(issue, "The plan.", USES)

    _, early, clean = [entry["url"] for entry in await thread(held, issue)]
    assert (first["state"], "already_saved" in first, second["already_saved"]) == ("checked", False, True)
    assert "warnings" in second and ("warnings" in first) is (reads == 1), first
    for told in (answer["warnings"][0] for answer in (first, second) if "warnings" in answer):
        assert told.startswith(f"A credential that `scrub` names stands in {early}, "), told
    assert f"stands in {clean}" not in str((first, second)) and not {"causes", "read_id"} & (first | second).keys()


@both_flavours
async def test_an_earlier_try_that_shows_only_at_the_next_entry_is_named_for_its_credential_there(held, monkeypatch):
    issue = await begun(held)
    await try_that_shows_late(held, issue, monkeypatch, 2)
    assert "warnings" not in await server.report_ledger(issue, "The plan.", USES)
    _, early, _ = await thread(held, issue)

    credential, missed = (await server.report_ledger(issue, "Building.", {"phase": "BUILD"}))["warnings"]

    assert credential.startswith(f"A credential that `scrub` names stands in {early['url']}, "), credential
    assert f"this one builds on had {early['id']} by First Person" in missed, missed
    assert "correct-horse" not in await newest(issue)


@both_flavours
@pytest.mark.parametrize("word", ["a future agent session", "shipyard.record", "replaces"])
async def test_a_credential_that_equals_a_word_of_the_tool_is_not_said_to_stand_in_the_entry(held, monkeypatch, word):
    monkeypatch.setenv("SY_TEST_LEDGER_TOKEN", word)
    issue = await new_ticket(held)
    for _ in range(2):
        saved = await server.report_ledger(issue, "The brief.", FIRST)
        assert (saved["state"], saved["scrub"]["redactions"]) == ("checked", 0) and "warnings" not in saved, saved


@both_flavours
async def test_a_value_from_outside_stands_in_a_ledgers_message_as_one_line_that_is_cut_and_escaped(held, monkeypatch):
    issue, said = await begun(held), []
    with monkeypatch.context() as odd:
        _odd_posts(held, odd)
        held.delay_comment(2)
        await server.report_ledger(issue, "The plan.", PLAN)
        said.append(await refused(issue, "Building.", BUILD))
    await held.as_user(ODD).post_comment(issue, "# Report ledger\n\nA person's own entry.")
    _odd_reads(held, monkeypatch, id=ODD, url=ODD)
    said.append(await refused(issue, "Building.", BUILD))
    said += (await server.report_ledger(issue, "The plan.", PLAN))["warnings"]
    ledger = {
        "rules": [],
        "decisions": [],
        "deploys": [],
        "hold": None,
        "bugs": [],
        "harvest": None,
        "read_on_resume": [],
    }
    record = {"kind": "mvp-ledger", "fields": {"follows": None, "change": "rule", **ledger}}
    for human in ("One.", "Two."):
        said += (await server.post_comment(issue, human, "x", record)).get("warnings", [])

    for says in (
        "no read shows it yet",
        "no valid snapshot",
        "not stand before",
        "stands above it by now",
        "its rules",
    ):
        assert len([message for message in said if says in message]) == 1, (says, said)
    for message in said:
        own = "not stand before" in message  # the id in it is one that this program wrote
        assert message.isprintable() and (own or "\\u202e" in message) and len(message) < 8_000, message[:3_000]


@both_flavours
async def test_a_credential_learned_later_makes_no_earlier_entry_look_missed(held, monkeypatch):
    issue = await begun(held)
    await server.report_ledger(issue, "The plan.", {"phase": "PLAN", "decisions": [decided("use correct-horse")]})
    await server.report_ledger(issue, "Its style.", {"style_contract": "docs/style.md"})
    monkeypatch.setenv("SY_TEST_LEDGER_TOKEN", "correct-horse")
    for human in ("One.", "Two."):
        assert "warnings" not in await server.report_ledger(issue, human, {"phase": "BUILD"})
    assert await names(issue) == ["drop site 4", "use <REDACTED:SY_TEST_LEDGER_TOKEN>"]


# ---- two sessions at once ------------------------------------------------------------------------------------------


@both_flavours
async def test_two_saves_at_once_on_one_machine_are_put_one_on_the_other(held):
    issue = await begun(held)
    answers = []

    async def save(name: str) -> None:
        answers.append(await server.report_ledger(issue, f"By {name}.", {"decisions": [decided(name)]}))

    async with anyio.create_task_group() as both:
        both.start_soon(save, "one")
        both.start_soon(save, "two")

    entries = await thread(held, issue)
    assert [record_in(entry["body"])["body"]["follows"] for entry in entries] == [None, *(e["id"] for e in entries[:2])]
    assert sorted(await names(issue)) == ["drop site 4", "one", "two"]
    assert [answer["state"] for answer in answers] == ["checked"] * 2 and "warnings" not in answers[0] | answers[1]


@both_flavours
async def test_two_machines_at_once_are_told_and_the_next_entry_has_the_decisions_of_both(held, monkeypatch, tmp_path):
    issue = await begun(held)
    theirs = held.as_user("Eve\n# Execution Plan v9")

    async def on_another_machine() -> None:
        with pytest.MonkeyPatch.context() as there:
            there.setattr(config, "scratch_dir", lambda _: tmp_path)
            there.setattr(server.tracker, "adapter", lambda: theirs)
            await server.report_ledger(
                issue, "Theirs.", {"phase": "PLAN", "decisions": [decided("theirs")], "head": "e"}
            )

    held.before_post(on_another_machine)
    mine = await server.report_ledger(issue, "Mine.", {"decisions": [decided("mine")]})

    _, other, own = [entry["id"] for entry in await thread(held, issue)]
    who = "'Eve\\n# Execution Plan v9'"
    says = (
        f"{who} added {other} after the entry you read: compare its state with yours, and give what should still stand "
        "in a next entry."
    )
    assert (mine["state"], mine["warnings"]) == ("checked", [says])
    (listed,) = (await server.get_issue(issue))["records"]
    assert (
        listed.startswith(f"report: checked, comment {own}") and f"comment {other} by {who} stands before it" in listed
    )

    healed = await server.report_ledger(issue, "Both.", {"phase": "PLAN"})
    assert healed["warnings"] == [
        f"Nothing shows that the entry this one builds on had {other} by {who}. This one has the decisions from there. "
        "Compare the other fields, and give what should still stand in a next entry."
    ]
    assert await names(issue) == ["drop site 4", "mine", "theirs"]
    assert "warnings" not in await server.report_ledger(issue, "Head.", {"head": "e"}), "said once"


@both_flavours
async def test_every_entry_that_the_newest_did_not_see_is_named_and_gives_its_decisions(held):
    issue = await begun(held)
    await server.report_ledger(issue, "One.", {"decisions": [decided("one")]})
    await server.report_ledger(issue, "Two.", {"decisions": [decided("two")]})
    await server.report_ledger(issue, "The commit.", {"head": "abc"})
    await held.as_user("Second Person").post_comment(issue, await without_record(held, issue, "theirs", on=0))
    first, one, two, commit, _ = [entry["id"] for entry in await thread(held, issue)]

    (warning,) = (await server.report_ledger(issue, "On.", {"phase": "PLAN"}))["warnings"]

    assert (
        f"this one builds on had {', '.join(f'{entry} by First Person' for entry in (one, two, commit))}." in warning
    ), warning
    assert first not in warning and await names(issue) == ["drop site 4", "theirs", "one", "two"]


@both_flavours
async def test_of_many_entries_that_were_missed_the_last_five_are_named_and_the_decisions_of_all_are_there(held):
    issue = await begun(held)
    for n in range(7):
        await server.report_ledger(issue, f"Entry {n}.", {"decisions": [decided(f"d{n}")]})
    await held.as_user("Second Person").post_comment(issue, await without_record(held, issue, "theirs", on=0))
    mine = [entry["id"] for entry in await thread(held, issue)][1:8]

    (warning,) = (await server.report_ledger(issue, "On.", {"phase": "PLAN"}))["warnings"]

    assert [one in warning for one in mine] == [False] * 2 + [True] * 5
    assert " and 2 before them. This one has the decisions from there." in warning, warning
    assert set(await names(issue)) == {"drop site 4", "theirs", *(f"d{n}" for n in range(7))}


@both_flavours
async def test_an_entry_that_was_missed_is_named_also_when_it_decided_nothing(held):
    issue = await begun(held)
    theirs = held.as_user("Second Person")
    body = server._two_part(
        "human", "# Report ledger\n\nTheirs.", f"```json\n{json.dumps(state_in(await newest(issue)))}\n```"
    )
    held.before_post(lambda: theirs.post_comment(issue, body))
    await server.report_ledger(issue, "Mine.", {"decisions": [decided("mine")]})
    missed = (await thread(held, issue))[1]["id"]

    (warning,) = (await server.report_ledger(issue, "On.", {"phase": "PLAN"}))["warnings"]

    assert f"this one builds on had {missed} by Second Person" in warning


@release
@both_flavours
@pytest.mark.parametrize("theirs_last", [True, False], ids=["theirs came last", "ours came last"])
async def test_a_pair_made_at_once_by_the_two_releases_loses_no_decision(held, theirs_last):
    issue = await begun(held)
    made = await read_and_made_by_the_release(held, issue, "Theirs.", {"decisions": [decided("theirs")]})
    theirs = held.as_user("Second Person")
    if not theirs_last:
        held.before_post(lambda: theirs.post_comment(issue, made))
    ours = await server.report_ledger(issue, "Ours.", {"decisions": [decided("ours")]})
    assert ("warnings" in ours) is not theirs_last
    if theirs_last:
        await theirs.post_comment(issue, made)
        # That session goes on, and does not know of ours.
        await by_the_release(held, issue, "Theirs again.", {"decisions": [decided("theirs, too")]})
    entries = await thread(held, issue)
    missed = entries[1]["id"]

    saved = await server.report_ledger(issue, "On.", {"phase": "PLAN"})

    assert len(saved["warnings"]) == 1 and f"this one builds on had {missed} by " in saved["warnings"][0], saved
    more = ["theirs, too"] if theirs_last else []
    assert sorted(await names(issue)) == sorted(["drop site 4", "ours", "theirs", *more])
    await by_the_release(held, issue, "Theirs, later.", {"phase": "BUILD"})
    assert sorted(await names(issue)) == sorted(["drop site 4", "ours", "theirs", *more]), "the release has them too"
    assert "warnings" not in await server.report_ledger(issue, "Last.", {"head": "abc"})


@both_flavours
async def test_a_state_that_was_given_anew_brings_no_older_decision_back(held):
    issue = await begun(held)
    await held.post_comment(issue, "# Report ledger\n\nA person's own entry, with no data.")
    saved = await server.report_ledger(issue, "Anew.", {**FIRST, "decisions": [decided("new")]})
    first = (await thread(held, issue))[0]["id"]
    (warning,) = saved["warnings"]
    assert warning.startswith(f"This entry lacks decisions that stand in {first} by First Person. "), warning
    later = await server.report_ledger(issue, "On.", {"phase": "PLAN"})
    assert "warnings" not in later, "it is said once"
    assert await names(issue) == ["new"]


@both_flavours
async def test_a_state_that_was_given_anew_with_every_decision_gives_no_warning(held):
    issue = await begun(held)
    await held.post_comment(issue, "# Report ledger\n\nA person's own entry, with no data.")
    first = (await thread(held, issue))[0]["id"]
    assert f"copied from comment {first} by First Person, the last that holds one" in await refused(issue, "A.", PLAN)
    assert "warnings" not in await server.report_ledger(issue, "Anew.", FIRST)


def drop(held: StandIn, issue: str, gone: str) -> None:
    """A person deletes the comment `gone`."""
    with held._state() as state:
        _, record = held._find(state, issue)
        record["comments"] = [one for one in record["comments"] if held._read_id(one) != gone]


async def take_out(held: StandIn, issue: str, name: str) -> None:
    """A person takes the decision `name` out of the newest entry, in the tracker."""
    entry = (await thread(held, issue))[-1]
    state = state_in(entry["body"])
    state["decisions"] = [one for one in state["decisions"] if one["decision"] != name]
    top, rest = entry["body"].split("```json\n", 1)
    held.edit_comment(issue, entry["id"], f"{top}```json\n{json.dumps(state)}\n```{rest.split(f'{chr(10)}```', 1)[1]}")


@both_flavours
async def test_a_decision_that_a_person_took_out_is_named_once_and_stays_out(held):
    issue = await begun(held)
    await server.report_ledger(issue, "Two.", {"decisions": [decided("two")]})
    await server.report_ledger(issue, "The commit.", {"head": "abc"})
    second = (await thread(held, issue))[1]["id"]
    await take_out(held, issue, "two")

    (warning,) = (await server.report_ledger(issue, "On.", {"phase": "PLAN"}))["warnings"]

    assert warning.startswith(f"This entry lacks decisions that stand in {second} by First Person. "), warning
    assert "ask the person" in warning and await names(issue) == ["drop site 4"]
    assert "warnings" not in await server.report_ledger(issue, "On.", {"head": "b"})


@release
@both_flavours
async def test_a_decision_taken_out_stays_out_when_the_entry_it_was_taken_out_of_is_deleted(held):
    issue = await begun(held)
    await server.report_ledger(issue, "Two.", {"decisions": [decided("Acme pays 9")]})
    await server.report_ledger(issue, "Three.", {"phase": "PLAN"})
    await take_out(held, issue, "Acme pays 9")
    await by_the_release(held, issue, "Theirs.", {"head": "a"})
    (warning,) = (await server.report_ledger(issue, "Five.", {"head": "b"}))["warnings"]
    assert "lacks decisions that stand in" in warning and "Acme pays 9" not in await names(issue)
    drop(held, issue, (await thread(held, issue))[2]["id"])

    answer = await server.report_ledger(issue, "Six.", {"head": "c"})

    assert "Acme pays 9" not in await names(issue), "a person took it out, and an entry that is gone proves nothing"
    assert any("lacks decisions that stand in" in told for told in answer["warnings"]), answer
    assert "warnings" not in await server.report_ledger(issue, "Seven.", {"head": "d"}), "it is asked once"


@release
@both_flavours
async def test_an_entry_whose_data_is_damaged_is_named_and_not_said_to_be_taken_over(held):
    issue = await begun(held)
    made = await read_and_made_by_the_release(held, issue, "T.", {"decisions": [decided("theirs")]})
    await server.report_ledger(issue, "Ours.", {"decisions": [decided("ours")]})
    later = await read_and_made_by_the_release(held, issue, "Later.", {"head": "a"})
    await held.as_user("Second Person").post_comment(issue, made.replace('"phase":', '"phase'))
    theirs = (await thread(held, issue))[-1]["id"]
    await held.as_user("Second Person").post_comment(issue, later)

    warnings = (await server.report_ledger(issue, "On.", {"head": "b"}))["warnings"]

    says = f"The data of {theirs} by Second Person cannot be read, so nothing was taken from there: read its text, and "
    assert says + "ask the person what should stand." in warnings, warnings
    assert not any("decisions from there" in told and theirs in told for told in warnings), warnings
    assert "warnings" not in await server.report_ledger(issue, "Next.", {"head": "c"}), "it is said once"


def test_every_entry_whose_data_is_damaged_is_named():
    unread = [{"id": f"c-{n}", "author": "Ana"} for n in range(7)]
    told, named = server._ledger_warnings(report_ledger.Base(None, unread=unread), None)
    (warning,) = told
    assert "cannot be read, so nothing was taken from there" in warning and named == unread
    assert all(f"c-{n} by Ana" in warning for n in range(7)), warning


@both_flavours
async def test_what_an_entry_lacks_is_said_again_when_the_answer_was_lost(held):
    issue = await begun(held)
    await server.report_ledger(issue, "Two.", {"decisions": [decided("two")]})
    await take_out(held, issue, "drop site 4")
    held.lose_reply()
    with pytest.raises(server.ToolError):
        await server.report_ledger(issue, "On.", {"phase": "PLAN"})
    again = await server.report_ledger(issue, "On.", {"phase": "PLAN"})
    assert again["already_saved"] and "This entry lacks decisions" in again["warnings"][0], again
    await held.as_user("Second Person").post_comment(issue, await without_record(held, issue, "theirs"))
    later = await server.report_ledger(issue, "On.", {"phase": "PLAN"})
    assert "This entry lacks decisions" in str(later["warnings"]), "also when a colleague added one since"


@both_flavours
async def test_a_try_that_was_lost_is_not_sent_over_an_edit_that_came_since(held):
    issue = await begun(held)
    await server.report_ledger(issue, "Two.", {"decisions": [decided("log in with old-horse-1")]})
    held.fail_post()
    with pytest.raises(server.ToolError):
        await server.report_ledger(issue, "On.", {"phase": "PLAN"})
    await take_out(held, issue, "log in with old-horse-1")
    await server.report_ledger(issue, "On.", {"phase": "PLAN"})
    assert "old-horse-1" not in await newest(issue)


@both_flavours
async def test_a_credential_that_one_process_knows_does_not_come_back_from_another(held, monkeypatch):
    issue = await new_ticket(held)
    await server.report_ledger(issue, "Brief.", {**FIRST, "decisions": [decided("log in with old-horse-1")]})
    with monkeypatch.context() as knows:
        knows.setenv("SY_TEST_LEDGER_TOKEN", "old-horse-1")
        await server.report_ledger(issue, "Plan.", {"phase": "PLAN"})
    other = await server.report_ledger(issue, "Head.", {"head": "a"})
    assert "warnings" not in other
    assert await names(issue) == ["log in with <REDACTED:SY_TEST_LEDGER_TOKEN>"]


@both_flavours
async def test_a_thread_that_was_cut_is_not_built_on(held, monkeypatch):
    issue = await begun(held)
    whole = held.read_comments

    async def cut(issue: str) -> dict:
        return {**await whole(issue), "comments_truncated": True}

    monkeypatch.setattr(held, "read_comments", cut)
    assert "newest ledger entry may be out of reach" in await refused(issue, "The plan.", PLAN)
    assert len(await thread(held, issue)) == 1


# ---- an entry that is too long -------------------------------------------------------------------------------------


async def filled(held: StandIn, issue: str, room: int) -> dict[str, Any]:
    """The fields that leave `room` characters in an entry of the last release's form for `PLAN`."""
    state = {"schema": "shipyard.report_ledger.v1", **FIRST, "phase": "PLAN", "brief": ""}
    block = json.dumps(state, indent=2, ensure_ascii=False)
    empty = server._two_part("human", "# Report ledger\n\nLong.", f"```json\n{block}\n```")
    return {"phase": "PLAN", "brief": "x" * (held.body_limit - len(empty) - room)}


@release
@both_flavours
async def test_the_record_is_left_out_where_only_that_makes_an_entry_too_long(held, monkeypatch, tmp_path):
    issue = await begun(held)
    fields = await filled(held, issue, room=0)
    theirs = await read_and_made_by_the_release(held, issue, "Long.", fields)
    sent = []
    post = held.post_comment

    async def seen(issue: str, body: str) -> dict:
        sent.append(body)
        return await post(issue, body)

    monkeypatch.setattr(held, "post_comment", seen)
    held.lose_reply()
    await refused(issue, "Long.", fields)

    for again in range(2):
        saved = await server.report_ledger(issue, "Long.", fields)
        assert (saved["state"], saved["already_saved"], saved["phase"]) == ("old", True, "PLAN"), (again, saved)
        assert len(saved["warnings"]) == 1 and "The entry counts. It stands without its record" in saved["warnings"][0]
        assert copies(tmp_path) == []
    assert sent == [theirs] and len(theirs) == held.body_limit, "to the letter the form of the last release"
    after = await server.report_ledger(issue, "Short.", {"brief": "Short again."})
    assert after["state"] == "checked" and "warnings" not in after


@both_flavours
async def test_an_entry_whose_state_alone_is_too_long_is_refused_before_the_post(held, tmp_path):
    issue = await begun(held)
    message = await refused(issue, "Long.", await filled(held, issue, room=-1))
    assert "it was refused: 1 over" in message and "Shorten `human`, or any field but `decisions`" in message, message
    assert "If only those are left, tell the person, and go on on a new Task." in message, message
    assert "counts twice" not in message and "without `record`" not in message
    assert len(await thread(held, issue)) == 1 and copies(tmp_path) == []


@both_flavours
async def test_a_long_entry_that_goes_without_its_record_is_held_to_every_other_rule(held):
    issue = await begun(held)
    fields = {**await filled(held, issue, room=100), "head": "shipyard.ship_metrics.v1"}
    assert "claims shipyard.ship_metrics.v1" in await refused(issue, "Long.", fields)
    assert len(await thread(held, issue)) == 1


@both_flavours
async def test_an_entry_that_is_shown_cut_is_not_taken_for_one_that_stands(held, tmp_path):
    issue = await begun(held)
    held.cut_comment(400)
    saved = await server.report_ledger(issue, "Long.", await filled(held, issue, room=0))
    assert saved["state"] == "broken" and str(copies(tmp_path)[0]) in saved["warnings"][0], saved
    assert "holds no valid snapshot" in await refused(issue, "On.", {"phase": "PLAN"})
