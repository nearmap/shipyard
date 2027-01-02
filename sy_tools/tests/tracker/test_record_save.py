"""A checked record from `post-comment` to the next reader, over the stand-in tracker in both flavours."""

from __future__ import annotations

from collections.abc import Callable
import errno
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import Any

import anyio
import pytest

from sy_tools import record_save, server
from sy_tools.tests.test_records import AFTER, BAIL, HOSTILE, SHA, SPEC
from sy_tools.tests.tracker.test_stand_in import PROJECT, REPO, StandIn, bodies, new_ticket, stand_in, use_config
from sy_tools.tracker import TrackerError

PLUGIN_ROOT = Path(__file__).resolve().parents[3]
HUMAN = "Why this way."
DETAIL = "## Changes\n\n1. Edit `app.py`."
BAIL_ID = "PROJ-1-v5-GATE-r2"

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


def spec(base: int | None = None, **fields: Any) -> dict[str, Any]:
    """A `record` argument for a plan built on `base`."""
    given: dict[str, Any] = {"kind": "spec", "fields": {**SPEC, "resolves_bail": None, **fields}, "approved_by": "Ana"}
    return {**given, "base_version": base} if base else given


def bail(name: str = BAIL_ID, **fields: Any) -> dict[str, Any]:
    """A `record` argument for a bail, of the plan version and the phase that a good `name` says."""
    says = re.fullmatch(r".+-v(\d+)-(\w+)-r\d+", name)
    of = {"plan_version": int(says[1]), "phase": says[2]} if says else {}
    return {"kind": "bail", "fields": {**BAIL, "id": name, **of, **fields}}


def review(comment: str, version: int = 1, number: int = 1, **fields: Any) -> dict[str, Any]:
    """A `record` argument for a colleague's review of the plan in `comment`, with a gap and a choice."""
    gap = {"id": "F1", "kind": "gap", "what": "no limit on a retry", "evidence": "app/db.py:12"}
    choice = {"id": "F2", "kind": "choice", "what": "one queue or two", "evidence": None}
    of = {"kind": "spec", "version": version, "comment": comment}
    given = {"id": f"PROJ-1-v{version}-r{number}", "of": of, "agrees": None, "findings": [gap, choice]}
    return {"kind": "review", "fields": {**given, **fields}}


def answer(review: str, finding: str | None, result: str = "changed", by: str = "person") -> dict[str, Any]:
    """One entry of a plan's or a retrospective's `answers`."""
    return {"review": review, "finding": finding, "result": result, "how": "see step 2", "by": by}


async def reviewed(held: StandIn, **fields: Any) -> tuple[str, str]:
    """A ready ticket whose plan v1 a colleague reviewed, and the id that a read gives the review."""
    issue = await new_ticket(held)
    plan = await save(issue, spec())
    await save(issue, review(plan["comment_id"], **fields), "One gap.", "", by=held.as_user("Ben"))
    await held.set_status(issue, "ready")
    (comment,) = await ids(held, issue, "Ben")
    return issue, comment


async def save(
    issue: str, record: dict[str, Any], human: str = HUMAN, detail: str = DETAIL, *, by: StandIn | None = None
) -> dict[str, Any]:
    """`post-comment` with a record, as the user of `by` when it is given."""
    if by is None:
        return await server.post_comment(issue, human, detail, record)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(server.tracker, "adapter", lambda: by)
        return await server.post_comment(issue, human, detail, record)


async def refused(issue: str, record: dict[str, Any], human: str = HUMAN, detail: str = DETAIL) -> str:
    """The message `post-comment` refuses with."""
    with pytest.raises(server.ToolError) as raised:
        await server.post_comment(issue, human, detail, record)
    return str(raised.value)


async def ticket_at(held: StandIn, version: int) -> str:
    """A ticket whose newest plan is `version`, in the form without a record."""
    issue = await new_ticket(held)
    await held.as_user("Earlier Person").post_comment(issue, old_plan(version))
    return issue


def old_plan(version: int) -> str:
    return server._two_part("human", f"# Execution Plan v{version}\n\nApproach: spec\n\nWhy.", "- resolves bail: none")


async def ids(held: StandIn, issue: str, author: str) -> list[str]:
    """The ids that a read gives this author's comments, oldest first."""
    return [c["id"] for c in (await held.read_comments(issue))["comments"] if c["author"] == author]


def copies(tmp_path: Path) -> list[Path]:
    """Every finished comment that is still kept on disk."""
    return sorted(tmp_path.rglob("records/*.json"))


# ---- a plan answers each finding of a review -------------------------------------------------------------------------


@both_flavours
async def test_a_review_is_saved_without_a_word_of_an_edit_and_each_read_names_its_open_findings(held):
    issue = await new_ticket(held)
    plan = await save(issue, spec())
    record = review(f"comment {plan['comment_id']}")
    assert (await server.record_check(record, issue, "One gap."))["valid"] is True

    saved = await save(issue, record, "One gap.", "", by=held.as_user("Ben"))

    assert (saved["name"], saved["state"]) == ("PROJ-1-v1-r1", "checked") and "warnings" not in saved, saved
    again = await save(issue, record, "One gap.", "", by=held.as_user("Ben"))
    assert again["already_saved"] is True and "warnings" not in again
    (first,), (second,) = await ids(held, issue, "First Person"), await ids(held, issue, "Ben")
    data = json.loads((await bodies(held, issue))[1].split("```json\n")[1].split("\n```")[0])
    assert data["body"]["of"]["comment"] == first, "the plan by the id that a read gives it"
    read = await server.get_issue(issue)
    line = f"review PROJ-1-v1-r1: checked, comment {second} by Ben. no later plan or build answers F1, F2"
    assert read["records"] == [f"spec v1: checked, comment {first} by First Person", line]


@both_flavours
@pytest.mark.parametrize(
    ("answers", "says"),
    [
        ([], "`answers` leaves out F1, F2."),
        ([("F1", "changed", "agent")], "`answers` leaves out F2."),
        ([("F1", "kept", "agent"), ("F2",)], "`answers.0`: only a person can settle what stays as it was"),
        ([("F1",), ("F2", "changed", "agent")], "`answers.1`: only a person can settle a choice"),
        ([("F1",), ("F2",), (None,)], "`answers.2`: the data of that review counts"),
        ([("F1",), ("F2",), ("F3",)], "`answers.2`: that review has no finding F3."),
    ],
)
async def test_a_plan_that_leaves_out_a_finding_or_settles_one_alone_is_refused(held, answers, says):
    issue, comment = await reviewed(held)
    given = spec(1, answers=[answer(comment, *one) for one in answers])

    message = await refused(issue, given)

    assert message.startswith("Nothing was posted: the plan has to answer each finding") and says in message, message
    assert message.endswith("Answer these, then ask for the sign-off again, as the approved text has changed.")
    assert "without" not in message and "Execution Plan" not in message, "it offers no way around the data"
    assert len(await bodies(held, issue)) == 2


@both_flavours
async def test_an_answer_that_names_no_review_of_the_ticket_is_refused_and_one_named_twice_too(held):
    issue, comment = await reviewed(held)
    first = (await ids(held, issue, "First Person"))[0]
    both = [answer(comment, "F1"), answer(comment, "F2")]
    message = await refused(issue, spec(1, answers=[*both, answer("99", "F1"), answer(first, "F1")]))
    for at, name in ((2, "99"), (3, first)):
        assert f"`answers.{at}`: no review on the ticket is comment {name}." in message, message
    message = await refused(issue, spec(1, answers=[*both, answer(f"comment {comment}", "F1", "kept")]))
    assert "`answers.2`: an earlier answer is for that finding too." in message
    assert len(await bodies(held, issue)) == 2


@both_flavours
async def test_a_plan_that_answers_each_finding_is_saved_and_the_review_is_closed(held):
    issue, comment = await reviewed(held)
    link = next(c["url"] for c in (await held.read_comments(issue))["comments"] if c["id"] == comment)
    warned = (await server.plan_file(issue))["warnings"]
    does = "Ask the person: /sy:spec first, or go on."
    assert warned == [f"Review {comment} has findings that no plan or build answers: F1, F2. {does}"]

    given = spec(1, answers=[answer(f"comment {comment}", "F1", by="agent"), answer(link, "F2", "kept")])
    saved = await save(issue, given)

    assert saved["state"] == "checked" and "warnings" not in saved, saved
    plan = await server.plan_file(issue)
    assert plan["version"] == 2 and "warnings" not in plan, plan
    assert ", F2 (kept, by a person): see step 2" in Path(plan["path"]).read_text(encoding="utf-8")
    assert not any("answers" in line for line in (await server.get_issue(issue))["records"])
    assert (await save(issue, spec(2)))["state"] == "checked", "a later version has nothing left to answer"


@both_flavours
@pytest.mark.parametrize("edited", [True, False], ids=["edited", "without its data"])
async def test_a_review_whose_data_does_not_count_needs_one_answer_of_a_person(held, edited):
    issue, comment = await reviewed(held)
    text = "# Spec review — PROJ-1-v1-r1\n\nThe retry has no limit."
    held.edit_comment(issue, comment, (await bodies(held, issue))[1] + "\n" if edited else text)
    (warning,) = (await server.plan_file(issue))["warnings"]
    asks = "its data does not count. Show the person its text and ask the same; note it as"
    assert warning == f"Review {comment}: {asks} {comment}/null."
    line = (await server.get_issue(issue))["records"][1]
    assert line.endswith("its data does not count: show the person its text, and answer it with finding null")

    message = await refused(issue, spec(1))
    assert f"Review comment {comment} by Ben: its data does not count" in message and "`finding: null`" in message
    message = await refused(issue, spec(1, answers=[answer(comment, None, by="agent")]))
    assert "`answers.0`: only a person can settle a whole review" in message
    message = await refused(issue, spec(1, answers=[answer(comment, None), answer(comment, "F1")]))
    assert "`answers.1`: the data of that review does not count" in message

    assert (await save(issue, spec(1, answers=[answer(comment, None)])))["state"] == "checked"
    assert "warnings" not in await server.plan_file(issue)


@both_flavours
@pytest.mark.parametrize(
    "heading",
    [
        "# Spec review — PROJ-1-v1-r1 (Ben)",
        "# Spec review PROJ-1-v1-r1",
        "## Spec review — PROJ-1-v1-r1",
        "# Spec review — **PROJ-1-v1-r1**",
        "# Spec Review — PROJ-1-v1-r1",
        "Edit: see F3.\n\n# Spec review — PROJ-1-v1-r1",
        "Ben's notes",
        "",
        "# Working context v1",
        "# Ship retrospective",
        "# Bail to spec — PROJ-1-v1-GATE-r1",
    ],
)
@pytest.mark.parametrize("damaged", [False, True], ids=["whole data", "damaged data"])
async def test_a_review_with_a_changed_heading_stays_open_for_every_reader(held, heading, damaged):
    issue, comment = await reviewed(held)
    body = (await bodies(held, issue))[1].replace("# Spec review — PROJ-1-v1-r1", heading, 1)
    held.edit_comment(issue, comment, body.replace('"findings": [', '"findings": ', 1) if damaged else body)

    line = (await server.get_issue(issue))["records"][1]
    assert line.endswith("its data does not count: show the person its text, and answer it with finding null")
    (warning,) = (await server.plan_file(issue))["warnings"]
    assert f"note it as {comment}/null" in warning
    assert (await server.colab_start(issue))["reviews"][0]["open"] == [None]
    (row,) = (await server.trail(issue))["joined"]["reviews"]
    assert (row["comment"], row["answered_by"]) == (comment, "not answered")
    assert "its data does not count" in await refused(issue, spec(1))
    checked = await server.record_check(spec(1), issue, HUMAN, DETAIL)
    assert checked["valid"] is False and "its data does not count" in checked["errors"][0]

    assert (await save(issue, spec(1, answers=[answer(comment, None)])))["state"] == "checked"
    assert "warnings" not in await server.plan_file(issue)


@both_flavours
async def test_a_review_under_the_heading_of_a_retrospective_does_not_hide_the_real_one(held):
    issue = await new_ticket(held)
    plan = await save(issue, spec())
    await save(issue, {"kind": "run", "fields": AFTER["run"][1], "sources": []})
    await save(issue, review(plan["comment_id"]), "One gap.", "", by=held.as_user("Ben"))
    (comment,) = await ids(held, issue, "Ben")
    body = (await bodies(held, issue))[2]
    held.edit_comment(issue, comment, body.replace("# Spec review — PROJ-1-v1-r1", "# Ship retrospective", 1))
    lines = (await server.get_issue(issue))["records"]
    assert [line.partition(",")[0] for line in lines] == ["spec v1: checked", "run: checked", "review: broken"]


@both_flavours
async def test_a_text_that_opens_like_a_review_is_one_and_a_comment_that_quotes_one_is_not(held):
    issue, _ = await reviewed(held)
    await held.post_comment(issue, "# Spec review, by phone\n\nFine.")
    await held.post_comment(issue, "I read the spec review and agree.\n\n> # Spec review — x")
    rows = (await server.trail(issue))["joined"]["reviews"]
    assert [(one["review"], one["finding"]) for one in rows] == [
        ("PROJ-1-v1-r1", "F1"),
        ("PROJ-1-v1-r1", "F2"),
        ("# Spec review, by phone", "all: its data does not count"),
    ]


@both_flavours
async def test_a_review_edited_after_its_findings_were_answered_asks_once_more(held):
    issue, comment = await reviewed(held)
    await save(issue, spec(1, answers=[answer(comment, "F1"), answer(comment, "F2")]))
    held.edit_comment(issue, comment, (await bodies(held, issue))[1] + "\n\nAnd no log.")
    assert "its data does not count" in (await server.plan_file(issue))["warnings"][0]
    assert "its data does not count" in await refused(issue, spec(2))
    await save(issue, spec(2, answers=[answer(comment, None, "kept")]))
    assert "warnings" not in await server.plan_file(issue)


@both_flavours
async def test_a_plan_in_the_old_form_answers_nothing_and_its_reader_is_told(held):
    issue, comment = await reviewed(held)
    await held.post_comment(issue, old_plan(2))
    plan = await server.plan_file(issue)
    assert plan["version"] == 2
    assert [one.partition(". ")[0] for one in plan["warnings"]] == [
        f"Review {comment} has findings that no plan or build answers: F1, F2"
    ]


@both_flavours
async def test_a_retrospective_closes_what_a_person_kept_and_only_that(held):
    issue, comment = await reviewed(held)
    fields = {**AFTER["run"][1], "answers": [answer(comment, "F1", "kept", "agent"), answer(comment, "F2", "kept")]}
    await save(issue, {"kind": "run", "fields": fields, "sources": []})
    assert "answers: F1. " in (await server.plan_file(issue))["warnings"][0]


@both_flavours
async def test_answers_of_a_retrospective_that_close_nothing_are_told_and_never_refused(held):
    issue, comment = await reviewed(held)
    answers = [answer("99", "F1", "kept"), answer(comment, "F2", "kept", "agent")]
    given = {"kind": "run", "fields": {**AFTER["run"][1], "answers": answers}, "sources": []}

    checked = await server.record_check(given, issue, HUMAN, DETAIL)
    saved = await save(issue, given)

    assert checked["valid"] is True and saved["state"] == "checked"
    for told in (checked["warnings"], saved["warnings"]):
        said = [one for one in told if "`answers" in one]
        assert len(said) == 3 and "`answers` leaves out F1." in said[0], said
        assert said[1] == "`answers.0`: no review on the ticket is comment 99."
        assert said[2].startswith("`answers.1`: only a person can settle a finding in a retrospective")


@both_flavours
async def test_a_retrospective_does_not_take_back_what_a_spec_answered(held):
    issue, comment = await reviewed(held)
    await save(issue, spec(1, answers=[answer(comment, "F1"), answer(comment, "F2")]))
    fields = {**AFTER["run"][1], "answers": [answer(comment, "F1", "kept")]}

    saved = await save(issue, {"kind": "run", "fields": fields, "sources": []})

    assert saved["warnings"][-1] == "`answers.0`: spec v2 answered that already, and its answer stands."
    assert (await server.trail(issue))["joined"]["reviews"][0]["answered_by"] == "spec v2: changed, by person"


@both_flavours
async def test_a_review_that_names_no_plan_of_the_ticket_or_a_taken_id_is_told_and_never_refused(held):
    issue = await new_ticket(held)
    plan = await save(issue, spec())
    given = review(plan["comment_id"])

    other = await server.record_check(review("77", version=9), issue, HUMAN)
    good = await server.record_check(given, issue, HUMAN)
    assert other["valid"] is good["valid"] is True and "warnings" not in good
    assert other["warnings"] == ["`of`: comment 77 is not Execution Plan v9 of this ticket."]

    first = await save(issue, given, "Mine.", "", by=held.as_user("Cat"))
    taken = await server.record_check(given, issue, "Other.")
    second = await save(issue, given, "Other.", "", by=held.as_user("Dan"))
    (comment,) = await ids(held, issue, "Cat")
    told = f"`id`: the review in comment {comment} has it too. `colab_start` gives a free one."
    assert "warnings" not in first and second["state"] == "checked"
    assert taken["warnings"] == second["warnings"] == [told]


@both_flavours
async def test_record_check_says_when_the_reviews_of_the_ticket_could_not_be_read(held, monkeypatch):
    issue, _ = await reviewed(held)

    async def fails(issue: str) -> dict[str, Any]:
        raise TrackerError("no answer")

    monkeypatch.setattr(held, "read_comments", fails)
    checked = await server.record_check(spec(1), issue, HUMAN, DETAIL)
    assert checked["valid"] is True
    assert checked["warnings"][0].startswith("The ticket was not read, so its reviews were not checked. ")


@both_flavours
async def test_a_review_of_an_older_version_is_saved_and_says_so(held):
    issue = await new_ticket(held)
    plan = await save(issue, spec())
    await save(issue, spec(1))
    saved = await save(issue, review(plan["comment_id"]), "One gap.", "", by=held.as_user("Ben"))
    assert saved["state"] == "checked"
    (warning,) = saved["warnings"]
    assert warning.startswith("This review is of Execution Plan v1, and v2 (comment ") and "is newer" in warning
    assert "leaves out F1, F2" in await refused(issue, spec(2)), "its findings are still to be answered"


@both_flavours
async def test_a_review_of_a_plan_that_resolves_a_bail_ends_in_a_plan_that_still_resolves_it(held):
    issue, name = await new_ticket(held), "PROJ-1-v1-GATE-r1"
    await held.set_status(issue, "ready")
    await save(issue, spec())
    await save(issue, bail(name), detail="")
    second = await save(issue, spec(1, resolves_bail=name, carried_fixes=["F7"]))
    await save(issue, review(second["comment_id"], 2), "One gap.", "", by=held.as_user("Ben"))
    (comment,) = await ids(held, issue, "Ben")
    answers = [answer(comment, "F1"), answer(comment, "F2")]

    await save(issue, spec(2, resolves_bail=name, carried_fixes=["F7"], answers=answers))

    plan = await server.plan_file(issue)
    assert (plan["version"], plan["fields"]["resolves_bail"], plan["fields"]["carried_fixes"]) == (3, name, ["F7"])
    assert "warnings" not in plan, "neither the bail nor the review is open"


# ---- a record is saved, and the next step gets it ------------------------------------------------------------------


@both_flavours
async def test_a_spec_is_saved_and_plan_file_hands_on_its_fields(held, tmp_path):
    issue = await new_ticket(held)

    saved = await save(issue, spec())

    assert (saved["kind"], saved["version"], saved["state"]) == ("spec", 1, "checked"), saved
    assert "warnings" not in saved and "already_saved" not in saved
    assert copies(tmp_path) == [], "a save that stands needs no copy"
    await held.set_status(issue, "ready")
    plan = await server.plan_file(issue)
    assert plan["fields"] == {
        "approach": "spec",
        "plan_base_sha": SHA,
        "pre_gate_checkpoint": "draft PR",
        "profile": {"start": "cheap", "build": "standard", "gate": "standard", "effort": "high"},
        "resolves_bail": None,
        "carried_fixes": ["F1", "F_2"],
        "reviewer_orientation": "This is a speed change, not a feature.",
    }
    assert (plan["state"], plan["approved"]["by"]) == ("checked", "Ana")
    assert "warnings" not in plan
    text = Path(plan["path"]).read_text(encoding="utf-8")
    assert "shipyard.record.v1" not in text and text.endswith("GATE standard / effort high\n"), text
    assert len(text.partition("\n\n")[0].splitlines()) == 2 and "its data left out" in text.partition("\n\n")[0]


@both_flavours
async def test_a_bail_needs_no_detail_and_a_later_read_lists_it(held):
    issue = await new_ticket(held)

    saved = await save(issue, bail(), detail="")

    assert (saved["name"], saved["state"]) == (BAIL_ID, "checked"), saved
    (comment,) = await ids(held, issue, "First Person")
    for heading in ("", "# Something else"):
        read = await server.get_issue(issue, heading)
        assert read["records"] == [f"bail {BAIL_ID}: checked, comment {comment} by First Person"]


@both_flavours
async def test_the_answer_of_get_issue_has_no_records_for_a_thread_in_the_old_form(held):
    assert "records" not in await server.get_issue(await ticket_at(held, 3))


@both_flavours
@pytest.mark.parametrize(("name", "for_"), [("Ana", "Ana"), ("Claude", None), (None, None), ("a\tb", None)])
async def test_a_record_names_the_person_git_names_and_never_the_session(held, monkeypatch, name, for_):
    monkeypatch.setattr(record_save, "_git_user", lambda: name)
    issue = await new_ticket(held)
    await save(issue, bail())
    (body,) = await bodies(held, issue)
    assert json.loads(body.split("```json\n")[1].split("\n```")[0])["for"] == for_


# ---- AC1: a broken record is refused, with every fault, and nothing is posted --------------------------------------

LONG = "x" * 70_000
CHECK = SPEC["checks"][1]
SPEC_FAULTS: dict[str, tuple[dict[str, Any], str, str, list[str]]] = {
    "missing": ({"kind": "spec", "fields": {}, "base_version": 4}, HUMAN, DETAIL, ["fields.plan_base_sha: is missing"]),
    "unknown": (spec(4, colour="red"), HUMAN, DETAIL, ["fields.colour: is not a field"]),
    "wrong type": (spec(4, docs="none"), HUMAN, DETAIL, ["fields.docs: "]),
    "duplicate id": (spec(4, checks=[CHECK, CHECK]), HUMAN, DETAIL, ["fields.checks.1.id: `AC1` stands"]),
    "bad SHA": (spec(4, plan_base_sha="5e1f0c9"), HUMAN, DETAIL, ["fields.plan_base_sha: must be a full commit SHA"]),
    "two-line name": ({**spec(4), "approved_by": "Ana\n# Execution Plan v9"}, HUMAN, DETAIL, ["approved_by: must be"]),
    "open fence": (spec(4), "Why.\n\n```\nls", DETAIL, ["`human` hides the data", "a code fence left open"]),
    "too long": (spec(4), HUMAN, LONG, ["characters and the limit is", "never split across comments"]),
    "stale base": (
        spec(3),
        HUMAN,
        DETAIL,
        ["v4 (comment ", " by Earlier Person at ", "then save on it with `base_version: 4`"],
    ),
    "no base": (spec(), HUMAN, DETAIL, ["you gave no `base_version`"]),
    "another heading": (spec(4), "# Execution Plan v4\n\nWhy.", DETAIL, ["human: opens with # Execution Plan v4"]),
    "nothing to do in it": (spec(4), HUMAN, " ", ["agent_detail: is empty"]),
}
BAIL_FAULTS: dict[str, tuple[dict[str, Any], str, str, list[str]]] = {
    "missing": ({"kind": "bail", "fields": {}}, HUMAN, "", ["fields.id: is missing", "fields.head_sha: is missing"]),
    "unknown": (bail(colour="red"), HUMAN, "", ["fields.colour: is not a field"]),
    "wrong type": (bail(pr="seven"), HUMAN, "", ["fields.pr: "]),
    "bad SHA": (bail(head_sha="HEAD"), HUMAN, "", ["fields.head_sha: must be a full commit SHA"]),
    "two-line name": (bail("a\n# Execution Plan v9"), HUMAN, "", ["fields.id: must be an id"]),
    "open fence": (bail(), "Why.\n\n~~~\nls", "", ["`human` hides the data", "a code fence left open"]),
    "too long": (bail(), LONG, "", ["characters and the limit is", "Shorten `human`, `agent_detail` or a field."]),
    "an approval": ({**bail(), "approved_by": "Ana"}, HUMAN, "", ["approved_by: a bail is not approved"]),
}


@both_flavours
@pytest.mark.parametrize(
    "case",
    [*SPEC_FAULTS.values(), *BAIL_FAULTS.values()],
    ids=[*(f"spec, {c}" for c in SPEC_FAULTS), *(f"bail, {c}" for c in BAIL_FAULTS)],
)
async def test_a_broken_record_is_refused_and_nothing_is_posted(held, tmp_path, case):
    record, human, detail, says = case
    issue = await ticket_at(held, 4)

    message = await refused(issue, record, human, detail)

    assert message.startswith("Nothing was posted."), message
    for part in says:
        assert part in message, message
    assert len(await bodies(held, issue)) == 1
    assert copies(tmp_path) == []


@both_flavours
async def test_a_text_with_a_null_character_is_refused(held):
    assert "a NUL character" in await refused(await new_ticket(held), bail(), "a\x00b", "")


@both_flavours
async def test_a_plan_over_the_limit_is_told_that_each_field_counts_twice_and_still_never_to_split(held):
    checks = [{**CHECK, "id": f"AC{n}", "check": "x" * 160, "evidence": "y" * 160} for n in range(90)]
    message = await refused(await new_ticket(held), spec(checks=checks))
    for part in (
        "Each field counts twice, as text and as data.",
        "Shorten `human`, `agent_detail` or",
        "never split across",
    ):
        assert part in message, message


@pytest.mark.parametrize("flavour", ["markdown"])
async def test_html_left_open_in_either_half_is_refused_and_html_that_ends_is_not(held):
    issue = await new_ticket(held)
    assert "`human` hides what stands below its line `<!-- note`" in await refused(issue, spec(), "Why.\n\n<!-- note")
    assert "`agent_detail` hides what stands below its line `<pre>`" in await refused(
        issue, spec(), HUMAN, "<pre>\n1. Edit"
    )
    ends = "Why.\n\n<!-- note -->\n\n```html\n<!-- x\n```\n\n<pre>\nx\n</pre>"
    assert (await save(issue, spec(), ends))["state"] == "checked"


@pytest.mark.parametrize("flavour", ["markdown"])
async def test_a_fence_closed_with_less_indent_is_refused_with_the_rule_it_breaks(held):
    message = await refused(await new_ticket(held), spec(), HUMAN, "1. Run\n\n  ```bash\nls\n```\n\nmore")
    assert "close it with its own marker, indented at least as far" in message, message


@pytest.mark.parametrize("flavour", ["rich"])
async def test_a_second_boundary_that_only_the_tracker_makes_exact_is_refused(held):
    """No check of the given text sees this one, and a reader would cut the comment at it."""
    near = server._AGENT_DETAIL_TAG.replace("<details>", '<details adf="expand">')
    message = await refused(await new_ticket(held), spec(), f"{near}\n\nx\n\n</details>")
    assert "`human` hides the data below it" in message, message


@both_flavours
async def test_all_faults_of_a_record_and_its_halves_are_in_one_message(held):
    issue = await ticket_at(held, 4)
    message = await refused(issue, spec(4, plan_base_sha="x", colour="red", docs=None), "# Execution Plan v7", "")
    for part in ("fields.plan_base_sha", "fields.colour", "fields.docs", "human: opens with", "agent_detail: is empty"):
        assert part in message, message
    assert message.endswith("post without `record`, with `# Execution Plan v5` as the first line of `human`.")


@both_flavours
@pytest.mark.parametrize(
    ("record", "ending"),
    [
        (spec(3, colour="red"), "then save on it with `base_version: 4`."),
        (spec(3), "then save on it with `base_version: 4`."),
        ({**spec(), "base_version": "four"}, "with `# Execution Plan v<N>` as the first line of `human`."),
        (bail(colour="red"), f"with `# Bail to spec — {BAIL_ID}` as the first line of `human`."),
        (bail("two words"), "with `# Bail to spec — <id>` as the first line of `human`."),
    ],
    ids=["a fault on a stale base", "a stale base", "a base that is no number", "a bail", "a bail without a good id"],
)
async def test_the_old_form_is_offered_for_faults_in_the_fields_and_never_on_a_stale_base(held, record, ending):
    message = await refused(await ticket_at(held, 4), record)
    assert message.endswith(ending), message
    assert ("post without `record`" in message) is ("v4" not in ending and "`base_version: 4`" not in ending)


LABELS = (
    "plan base: PLAN_BASE_SHA",
    "resolves bail",
    "carried fixes",
    "standards exceptions",
    "docs requiring updates",
    "visual-debug obligations",
    "pre-gate checkpoint",
    "reviewer orientation",
    "reference",
    "verification obligations",
    "tests and acceptance criteria",
    "Approach: ",
    "/sy:ship <task>",
    "START <model> / BUILD <model> / GATE <model> / effort <tier>",
)
"""What the next step looks for in a plan without data."""


@both_flavours
async def test_the_offer_to_go_on_without_a_record_says_where_each_field_goes(held):
    issue = await ticket_at(held, 4)
    message = await refused(issue, spec(4, colour="red"))
    assert "Put every field into `agent_detail`: " in message
    assert [label for label in LABELS if f"`{label}" not in message] == [], message
    message = await refused(issue, bail(colour="red"))
    assert "into `agent_detail`: a fenced YAML block, `bail:` with every field" in message, message


@both_flavours
async def test_a_thread_that_cannot_be_read_is_unresolved_and_nothing_is_posted(held):
    issue = await ticket_at(held, 4)
    for record in (spec(4), bail()):
        held.fail_reads()
        message = await refused(issue, record)
        assert message.startswith("Nothing was posted: ") and "unresolved" in message, message
        assert "after 30s" in message or "within 30s" in message, "the tracker's own message is there too"
    assert len(await bodies(held, issue)) == 1


@both_flavours
async def test_a_cut_thread_refuses_a_plan_and_still_takes_a_bail(held, monkeypatch):
    issue = await ticket_at(held, 4)
    whole = held.read_comments

    async def cut(issue: str) -> dict:
        return {**await whole(issue), "comments_truncated": True}

    monkeypatch.setattr(held, "read_comments", cut)

    message = await refused(issue, spec(4))

    assert message.startswith("Nothing was posted: ") and "unresolved" in message
    assert (await save(issue, bail()))["state"] == "checked"
    held.fail_post()
    await refused(issue, bail(), "Other words.")
    message = await refused(issue, bail(), "Other words.")
    assert "this save was sent before" in message and len(await bodies(held, issue)) == 2


@both_flavours
async def test_a_plan_on_a_ticket_whose_thread_never_comes_whole_has_a_way_on(held, monkeypatch):
    issue = await ticket_at(held, 4)
    read = {**await held.read_comments(issue), "comments_truncated": True}

    async def cut(issue: str) -> dict:
        return read

    monkeypatch.setattr(held, "read_comments", cut)

    message = await refused(issue, spec(4))

    assert "If the person has looked at the ticket and names its newest version" in message, message
    assert "`plan base: PLAN_BASE_SHA <sha>`" in message, message
    assert message.endswith("post without `record`, with `# Execution Plan v<N>` as the first line of `human`.")


# ---- AC4: two writers at one version -------------------------------------------------------------------------------


@both_flavours
async def test_two_writers_at_one_version_are_both_named_and_the_next_version_clears_it(held, tmp_path):
    """Writer two saves v5 between the first writer's comparison and its post, as from another machine."""
    issue = await ticket_at(held, 4)
    second = held.as_user("Second Person")
    held.before_post(lambda: second.post_comment(issue, old_plan(5)))

    saved = await save(issue, spec(4))

    (mine,), (theirs,) = await ids(held, issue, "First Person"), await ids(held, issue, "Second Person")
    assert saved["state"] == "clash", saved
    (warning,) = saved["warnings"]
    for part in (mine, theirs, "First Person", "Second Person", "None of them is chosen", f"Yours is comment {mine}"):
        assert part in warning, warning
    assert len(await bodies(held, issue)) == 3
    (line,) = (await server.get_issue(issue))["records"][-1:]
    assert line.startswith("spec v5: clash, ") and mine in line and theirs in line, line
    with pytest.raises(server.ToolError, match="2 execution plan comments at v5"):
        await server.plan_file(issue)

    assert (await save(issue, spec(5)))["state"] == "checked"

    lines = (await server.get_issue(issue))["records"]
    assert [line.split(",")[0] for line in lines] == ["spec v5: checked", "spec v6: checked"], lines
    newest = json.loads((await bodies(held, issue))[-1].split("```json\n")[1].split("\n```")[0])
    assert newest["replaces"] == [{"version": 5, "comment": theirs}, {"version": 5, "comment": mine}]
    assert (await server.plan_file(issue))["version"] == 6


WRITER = """
import asyncio, json, os, sys, time
from pathlib import Path
from sy_tools import server
from sy_tools.tests.test_records import SPEC
from sy_tools.tests.tracker.test_stand_in import stand_in

async def main(folder, flavour, user, issue, meet):
    held = stand_in(Path(folder), flavour, user)
    server.tracker.adapter = lambda: held
    here = Path(meet)

    async def wait_for_the_other():
        (here / user).touch()
        until = time.monotonic() + 30
        while len(list(here.iterdir())) < 2 and time.monotonic() < until:
            await asyncio.sleep(0.01)

    if os.environ.get("MEET") == "at the post":
        held.before_post(wait_for_the_other)
    else:
        await wait_for_the_other()
    record = {"kind": "spec", "fields": {**SPEC, "resolves_bail": None}, "base_version": 4}
    try:
        answer = await server.post_comment(issue, f"The text of {user}.", f"The changes of {user}.", record)
    except server.ToolError as exc:
        answer = {"refused": str(exc)}
    print(json.dumps(answer))

asyncio.run(main(*sys.argv[1:]))
"""


@both_flavours
@pytest.mark.parametrize("machines", [1, 2])
async def test_two_processes_that_save_version_5_at_once_lose_nothing(held, flavour, machines, tmp_path):
    """On one machine the lock lets one save and refuses the other. On two, both save, and the clash is named."""
    issue = await ticket_at(held, 4)
    meet = tmp_path / "meet"
    meet.mkdir()
    writers = {}
    for user in ("one", "two"):
        home = tmp_path if machines == 1 else tmp_path / user
        env = {**os.environ, "HOME": str(home), "MEET": "at the start" if machines == 1 else "at the post"}
        command = [sys.executable, "-c", WRITER, str(held.folder), flavour, user, issue, str(meet)]
        writers[user] = subprocess.Popen(command, cwd=PLUGIN_ROOT, env=env, stdout=subprocess.PIPE, text=True)
    answers = {user: json.loads(writer.communicate(timeout=60)[0]) for user, writer in writers.items()}

    posted = await bodies(held, issue)
    if machines == 1:
        (loser,) = [user for user, answer in answers.items() if "refused" in answer]
        (winner,) = set(answers) - {loser}
        assert answers[winner]["state"] == "checked"
        assert f"by {winner}" in answers[loser]["refused"] and "Nothing was posted" in answers[loser]["refused"]
        assert len(posted) == 2 and f"The text of {winner}." in posted[1]
        return
    assert len(posted) == 3
    assert all(any(f"The text of {user}." in body for body in posted) for user in answers)
    clashes = [answer["warnings"][0] for answer in answers.values() if answer["state"] == "clash"]
    assert clashes and all("by one" in warning and "by two" in warning for warning in clashes), answers
    assert (await server.get_issue(issue))["records"][-1].startswith("spec v5: clash, ")


# ---- AC5: parallel saves, and every way to lose a reply ------------------------------------------------------------


@both_flavours
async def test_two_parallel_saves_on_one_ticket_in_one_server_both_finish(held, monkeypatch):
    monkeypatch.setattr(record_save, "LOCK_STEP", 0.001)
    issue = await ticket_at(held, 4)
    answers: dict[str, Any] = {}

    async def one(name: str, record: dict[str, Any]) -> None:
        try:
            answers[name] = (await save(issue, record, f"The text of {name}."))["state"]
        except server.ToolError as exc:
            answers[name] = str(exc)

    with anyio.fail_after(20):
        async with anyio.create_task_group() as tasks:
            for name, record in (("plan a", spec(4)), ("plan b", spec(4)), ("bail", bail())):
                tasks.start_soon(one, name, record)

    assert answers["bail"] == "checked"
    plans = sorted((answers["plan a"], answers["plan b"]), key=len)
    assert plans[0] == "checked" and plans[1].startswith("Nothing was posted. The newest spec on the ticket is v5")
    assert len(await bodies(held, issue)) == 3


@both_flavours
async def test_a_save_that_never_gets_the_lock_is_refused_and_leaves_the_event_loop_free(held, monkeypatch, tmp_path):
    fcntl = pytest.importorskip("fcntl")
    monkeypatch.setattr(record_save, "LOCK_WAIT", 0.2)
    monkeypatch.setattr(record_save, "LOCK_STEP", 0.01)
    issue = await ticket_at(held, 4)
    await save(issue, bail())
    (lock,) = tmp_path.rglob("records/.lock")
    turns = 0

    async def count() -> None:
        nonlocal turns
        while True:
            await anyio.sleep(0.01)
            turns += 1

    with lock.open() as other:
        fcntl.flock(other, fcntl.LOCK_EX)
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(count)
            message = await refused(issue, spec(4))
            tasks.cancel_scope.cancel()

    assert message.startswith("Nothing was posted: another save on this ticket"), message
    assert turns > 3
    assert (await save(issue, spec(4)))["state"] == "checked"


class FullDisk:
    """A file handle whose changes no longer fit on the disk."""

    def __init__(self, handle: Any) -> None:
        self._handle = handle

    def __getattr__(self, name: str) -> Any:
        return getattr(self._handle, name)

    def truncate(self, size: int) -> None:
        raise OSError(errno.ENOSPC, "No space left on device")

    def close(self) -> None:
        self._handle.close()
        raise OSError(errno.ENOSPC, "No space left on device")


@both_flavours
async def test_a_disk_that_fills_up_at_the_end_of_a_save_hides_neither_an_id_nor_the_kept_text(held, monkeypatch):
    issue = await ticket_at(held, 4)
    real = Path.open
    lock = lambda path, *args, **more: (  # noqa: E731
        FullDisk(real(path, *args, **more)) if path.name == ".lock" else real(path, *args, **more)
    )
    monkeypatch.setattr(Path, "open", lock)

    held.fail_post()
    message = await refused(issue, spec(4))

    assert message.startswith("It is not known whether") and "The text is kept in " in message, message
    saved = await save(issue, bail())
    assert saved["state"] == "checked" and saved["comment_id"], saved


@both_flavours
async def test_the_same_call_after_a_confirmed_save_answers_with_it_and_posts_nothing(held, tmp_path):
    issue = await ticket_at(held, 4)
    for record in (spec(4), bail()):
        first = await save(issue, record)
        again = await save(issue, record)
        assert again == {**first, "already_saved": True, "scrub": again["scrub"]}
    assert len(await bodies(held, issue)) == 3 and copies(tmp_path) == []
    left = [path.read_text(encoding="utf-8") for path in tmp_path.rglob("records/saved/*")]
    assert len(left) == 2 and HUMAN not in "".join(left), "no text of a saved comment stays on disk"


@both_flavours
async def test_the_same_call_says_what_became_of_the_comment_since_it_was_saved(held, monkeypatch):
    issue = await ticket_at(held, 4)
    await save(issue, spec(4))
    await held.as_user("Second Person").post_comment(issue, old_plan(6))
    (first,) = await ids(held, issue, "First Person")

    (above,) = (await save(issue, spec(4)))["warnings"]
    held.edit_comment(issue, first, _cut_block((await bodies(held, issue))[1]))
    cut = await save(issue, spec(4))

    assert above == "v6 stands above it by now: read that before you go on."
    assert (cut["state"], cut["already_saved"]) == ("broken", True) and "damaged or cut" in cut["warnings"][0], cut
    whole = held.read_comments

    async def without_it(issue: str) -> dict:
        read = await whole(issue)
        return {**read, "comments": [c for c in read["comments"] if c["id"] != first]}

    monkeypatch.setattr(held, "read_comments", without_it)
    assert "The newest spec on the ticket is v6" in await refused(issue, spec(4)), "one that is gone counts no more"


@both_flavours
async def test_the_same_call_is_not_sent_again_when_a_cut_read_misses_the_comment_it_saved(held, monkeypatch):
    issue = await ticket_at(held, 4)
    read = {**await held.read_comments(issue), "comments_truncated": True}
    await save(issue, bail())

    async def cut(issue: str) -> dict:
        return read

    with monkeypatch.context() as patch:
        patch.setattr(held, "read_comments", cut)
        message = await refused(issue, bail())

    assert "this save was sent before" in message and "unresolved" in message, message
    assert len(await bodies(held, issue)) == 2


@both_flavours
async def test_a_credential_that_came_after_the_copy_was_made_is_out_of_the_second_try(held, monkeypatch):
    issue = await ticket_at(held, 4)
    human = "It opens with hunter2hunter2."
    held.fail_post()
    await refused(issue, spec(4), human)
    monkeypatch.setenv("SY_TEST_TOKEN", "hunter2hunter2")

    saved = await save(issue, spec(4), human)

    assert saved["state"] == "checked" and saved["scrub"]["scrubbed_vars"] == ["SY_TEST_TOKEN"], saved
    assert "hunter2hunter2" not in (await bodies(held, issue))[-1]


async def urls(held: StandIn, issue: str) -> list[str]:
    """The urls of the first person's comments, oldest first."""
    return [c["url"] for c in (await held.read_comments(issue))["comments"] if c["author"] == "First Person"]


@both_flavours
@pytest.mark.parametrize("record", [spec(4), bail()], ids=["spec", "bail"])
@pytest.mark.parametrize("secret", ["hunter2hunter2", 'hunt_er"2*x'])
@pytest.mark.parametrize("how", ["the reply was lost", "it was confirmed", "no read shows it"])
async def test_a_credential_that_came_after_the_comment_stood_is_named_with_the_comment_that_shows_it(
    held, monkeypatch, how, secret, record
):
    issue = await ticket_at(held, 4)
    human = f"It opens with {secret} today."
    if how == "the reply was lost":
        held.lose_reply()
        await refused(issue, record, human)
    else:
        if how == "no read shows it":
            held.delay_comment(50)
        assert "A credential" not in str(await save(issue, record, human))
    monkeypatch.setenv("SY_TEST_TOKEN", secret)

    for _ in range(2):  # the first answer after a lost reply confirms the save, and the next one comes from that
        saved = await save(issue, record, human)
        assert saved["already_saved"] and saved["scrub"]["scrubbed_vars"] == ["SY_TEST_TOKEN"], saved
        told = saved["warnings"][0]
        assert told.startswith(f"A credential that `scrub` names stands in {saved['url']}, "), told
        assert secret not in str(saved)
    monkeypatch.delenv("SY_TEST_TOKEN")
    assert "A credential" not in str(await save(issue, record, human))


@both_flavours
@pytest.mark.parametrize("record", [spec(4), bail()], ids=["spec", "bail"])
async def test_an_earlier_try_that_shows_late_is_the_comment_named_for_its_credential(held, monkeypatch, record):
    issue = await ticket_at(held, 4)
    human = "It opens with hunter2hunter2."
    held.delay_comment(1)
    held.lose_reply()
    await refused(issue, record, human)
    monkeypatch.setenv("SY_TEST_TOKEN", "hunter2hunter2")

    for _ in range(2):
        told = (await save(issue, record, human))["warnings"][0]
        early, clean = await urls(held, issue)
        assert "A credential" in told and f"{early}," in told and f"{clean}," not in told, told


@both_flavours
@pytest.mark.parametrize("record", [spec(4), bail()], ids=["spec", "bail"])
async def test_each_comment_of_a_save_that_was_posted_twice_is_named_for_its_credential(held, monkeypatch, record):
    issue = await ticket_at(held, 4)
    human = "It opens with hunter2hunter2."
    held.delay_comment(1)
    held.lose_reply()
    await refused(issue, record, human)
    assert (await save(issue, record, human))["state"] == "checked"
    monkeypatch.setenv("SY_TEST_TOKEN", "hunter2hunter2")

    told = (await save(issue, record, human))["warnings"][0]

    assert len(await urls(held, issue)) == 2 and ", ".join(await urls(held, issue)) in told, told


@both_flavours
async def test_a_comment_that_the_credential_was_taken_out_of_is_not_named_again(held, monkeypatch):
    issue = await ticket_at(held, 4)
    human = "It opens with hunter2hunter2."
    await save(issue, bail(), human)
    monkeypatch.setenv("SY_TEST_TOKEN", "hunter2hunter2")
    (mine,) = await ids(held, issue, "First Person")
    held.edit_comment(issue, mine, (await bodies(held, issue))[-1].replace("hunter2hunter2", "it"))

    assert "A credential" not in str(await save(issue, bail(), human))


@both_flavours
async def test_a_colleagues_comment_with_the_heading_alone_is_not_taken_for_a_lost_save(held):
    issue = await ticket_at(held, 4)
    held.fail_post()
    await refused(issue, bail())
    await held.as_user("Second Person").post_comment(issue, f"# Bail to spec — {BAIL_ID}")

    saved = await save(issue, bail())

    assert saved["state"] == "checked" and "already_saved" not in saved, saved


@both_flavours
@pytest.mark.parametrize("damage", [{"body": None}, {"body": "no record"}, {"posted": {}}, {"write": 7}], ids=str)
async def test_a_damaged_copy_stops_no_save(held, tmp_path, damage):
    issue = await ticket_at(held, 4)
    held.fail_post()
    await refused(issue, bail())
    (copy,) = copies(tmp_path)
    copy.write_text(json.dumps(json.loads(copy.read_text(encoding="utf-8")) | damage), encoding="utf-8")

    for record in (spec(4), bail()):
        saved = await save(issue, record)
        assert saved["state"] == "checked", saved
        (left,) = [p for p in tmp_path.rglob("records/saved/*.json") if saved["comment_id"] in p.read_text("utf-8")]
        left.write_text(json.dumps(json.loads(left.read_text(encoding="utf-8")) | {"at": None}), encoding="utf-8")
    assert "already_saved" not in await save(issue, bail())


@both_flavours
@pytest.mark.parametrize("record", [spec(4), bail()], ids=["spec", "bail"])
@pytest.mark.parametrize("arrived", [True, False], ids=["it had arrived", "it had not"])
async def test_the_same_call_after_a_lost_reply_gives_one_comment(held, tmp_path, record, arrived):
    issue = await ticket_at(held, 4)
    (held.lose_reply if arrived else held.fail_post)()
    message = await refused(issue, record)
    assert message.startswith("It is not known whether") and "Make the same call again" in message, message
    (copy,) = copies(tmp_path)
    assert str(copy) in message and HUMAN in json.loads(copy.read_text())["body"]

    saved = await save(issue, record)

    assert saved["state"] == "checked" and saved.get("already_saved", False) is arrived, saved
    assert saved["url"] == (await held.read_comments(issue))["comments"][-1]["url"]
    assert len(await bodies(held, issue)) == 2
    assert copies(tmp_path) == []


@both_flavours
async def test_the_same_call_after_a_lost_reply_still_names_a_colleagues_plan_at_its_version(held):
    issue = await ticket_at(held, 4)
    held.lose_reply()
    await refused(issue, spec(4))
    await held.as_user("Second Person").post_comment(issue, old_plan(5))

    saved = await save(issue, spec(4))

    assert (saved["state"], saved["already_saved"]) == ("clash", True), saved
    assert "First Person" in saved["warnings"][0] and "Second Person" in saved["warnings"][0]
    assert len(await bodies(held, issue)) == 3


@both_flavours
async def test_changed_text_after_a_lost_reply_is_refused_for_a_plan_and_posted_for_a_bail(held):
    issue = await ticket_at(held, 4)
    held.lose_reply(always=True)
    await refused(issue, spec(4))
    await refused(issue, bail())
    held.clear_faults()

    message = await refused(issue, spec(4), "Other words.")

    assert "v5" in message and "your own earlier save" in message and "`base_version: 5`" in message, message
    assert (await save(issue, bail(), "Other words."))["state"] == "checked"
    assert len(await bodies(held, issue)) == 4


@both_flavours
async def test_the_next_save_is_posted_while_the_one_before_is_still_unconfirmed(held):
    issue = await ticket_at(held, 4)
    held.lose_reply(always=True)
    await refused(issue, bail("PROJ-1-v5-GATE-r1"))
    await refused(issue, spec(4))
    held.clear_faults()

    assert (await save(issue, bail("PROJ-1-v5-GATE-r2")))["state"] == "checked"
    assert (await save(issue, spec(5)))["version"] == 6
    again = await save(issue, spec(4))
    assert (again["version"], again["state"], again["already_saved"]) == (5, "checked", True)
    assert again["warnings"] == ["v6 stands above it by now: read that before you go on."]
    assert len(await bodies(held, issue)) == 5


@both_flavours
async def test_the_same_call_after_a_colleague_took_the_version_is_refused_and_makes_no_clash(held):
    issue = await ticket_at(held, 4)
    held.fail_post()
    await refused(issue, spec(4))
    await held.as_user("Second Person").post_comment(issue, old_plan(5))

    message = await refused(issue, spec(4))

    assert message.startswith("Nothing was posted.") and "Second Person" in message and "own" not in message, message
    assert "clash" not in str((await server.get_issue(issue)).get("records"))


@both_flavours
async def test_a_comment_that_does_not_show_yet_is_unconfirmed_and_is_not_posted_again(held, tmp_path):
    issue = await ticket_at(held, 4)
    held.delay_comment(2)

    saved = await save(issue, spec(4))

    assert saved["state"] == "unconfirmed" and saved["comment_id"] in saved["warnings"][0], saved
    assert len(copies(tmp_path)) == 1
    assert (await save(issue, spec(4)))["state"] == "unconfirmed"
    assert (await save(issue, spec(4)))["state"] == "checked"
    assert len(await bodies(held, issue)) == 2


@both_flavours
async def test_another_save_of_this_version_that_was_posted_and_does_not_show_yet_is_named_as_a_clash(held, tmp_path):
    issue = await ticket_at(held, 4)
    held.delay_comment(50)
    first = await save(issue, spec(4))
    held.clear_faults()
    assert first["state"] == "unconfirmed"

    for _ in range(2):  # the second time from what the confirmed save left
        second = await save(issue, spec(4), "Other words.")
        assert second["state"] == "clash" and second["comment_id"] != first["comment_id"], second
        (copy,) = copies(tmp_path)
        for part in (f"comment {first['comment_id']}, ", first["url"], "None of them is chosen", str(copy)):
            assert part in second["warnings"][0], second
    assert (await save(issue, bail()))["state"] == "checked", "a bail has no version to clash at"
    copy.unlink()
    assert (await save(issue, spec(4), "Other words."))["state"] == "checked"


@both_flavours
async def test_a_read_back_that_fails_is_unconfirmed_and_says_why(held, monkeypatch):
    issue = await ticket_at(held, 4)
    held.before_post(lambda: held.fail_reads())

    saved = await save(issue, spec(4))

    assert saved["state"] == "unconfirmed" and saved["comment_id"], saved
    assert "reading it back failed: " in saved["warnings"][0]
    assert (await save(issue, spec(4)))["state"] == "checked"


@both_flavours
async def test_a_refusal_of_the_tracker_is_not_saved_and_leaves_no_copy(held, tmp_path):
    issue = await ticket_at(held, 4)
    held.refuse_over(10)
    message = await refused(issue, spec(4))
    assert message.startswith("Nothing was posted: the tracker refused") and "too long" in message, message
    assert copies(tmp_path) == []

    held.fail_post()
    await refused(issue, spec(4))
    held.refuse_over(10)
    message = await refused(issue, spec(4))
    assert "Whether the earlier attempt" in message and len(copies(tmp_path)) == 1, message


@both_flavours
@pytest.mark.parametrize("record", [spec(4), bail()], ids=["spec", "bail"])
async def test_a_comment_the_tracker_cut_is_broken_and_its_whole_text_stays_on_disk(held, tmp_path, record):
    issue = await ticket_at(held, 4)
    held.cut_comment(700)
    held.lose_reply()
    await refused(issue, record)

    for _ in range(2):
        saved = await save(issue, record)
        assert (saved["state"], saved["already_saved"]) == ("broken", True), saved
        (copy,) = copies(tmp_path)
        assert str(copy) in saved["warnings"][0]
        assert DETAIL in json.loads(copy.read_text())["body"]
    assert len(await bodies(held, issue)) == 2
    assert record["kind"] == "bail" or "`base_version: 5`" in saved["warnings"][0]


@both_flavours
async def test_a_comment_that_was_cut_above_its_data_says_so(held):
    issue = await ticket_at(held, 4)
    held.cut_comment(60)
    held.lose_reply()
    await refused(issue, bail())
    saved = await save(issue, bail())
    assert saved["state"] == "broken" and "does not count: it was cut above its data. The " in saved["warnings"][0]


# ---- AC6: one ticket's spellings, a project's key in a variable, and damage ----------------------------------------

SPELLINGS = {"rich": ["proj-1", "PROJ-1"], "markdown": ["1", "#1", f"{REPO}/issues/1"]}


@both_flavours
async def test_a_record_reads_as_checked_whatever_way_the_ticket_was_named(held, flavour):
    await new_ticket(held)
    for base, spelling in enumerate(SPELLINGS[flavour]):
        assert (await save(spelling, spec(base or None)))["state"] == "checked"
        held.fail_post()
        await refused(spelling, bail(f"PROJ-1-v3-GATE-r{base}"))
        assert (await save(SPELLINGS[flavour][-1], bail(f"PROJ-1-v3-GATE-r{base}")))["state"] == "checked"
    for spelling in SPELLINGS[flavour]:
        plan = await server.plan_file(spelling)
        assert (plan["state"], plan["version"]) == ("checked", len(SPELLINGS[flavour])), plan
        assert all(": checked, " in line for line in (await server.get_issue(spelling))["records"])


@both_flavours
async def test_a_variable_that_holds_the_projects_key_breaks_no_record(held, flavour, monkeypatch):
    issue = await new_ticket(held)
    key = {"rich": f"{PROJECT}-1", "markdown": "octocat/repo"}[flavour]
    monkeypatch.setenv("SY_TEST_PROJECT_KEY", key)
    name = f"{key}-v1-GATE-r2"

    plan = await save(issue, spec(), f"# Execution Plan v1\n\nFor {key}.")
    stop = await save(issue, bail(name), f"# Bail to spec — {name}\n\nFor {key}.", "")

    assert (plan["state"], stop["state"], stop["name"]) == ("checked", "checked", name)
    assert plan["scrub"]["scrubbed_vars"] == stop["scrub"]["scrubbed_vars"] == ["SY_TEST_PROJECT_KEY"]
    assert [line.split(", ")[0] for line in (await server.get_issue(issue))["records"]] == [
        "spec v1: checked",
        f"bail {name}: checked",
    ]


@both_flavours
async def test_a_credential_is_redacted_in_every_text_even_with_a_quote_in_it(held, monkeypatch):
    issue = await new_ticket(held)
    secret = 'pa"ss\\wörd-1'
    monkeypatch.setenv("SY_TEST_TOKEN", secret)
    checks = [{**CHECK, "check": f"it logs in with {secret}"}]

    saved = await save(issue, spec(docs=[f"docs/{secret}"], checks=checks), f"Uses {secret}.", f"Set {secret}.")

    assert saved["state"] == "checked" and saved["scrub"]["redactions"] == 4, saved
    (body,) = await bodies(held, issue)
    assert secret not in body and json.dumps(secret, ensure_ascii=False)[1:-1] not in body
    message = await refused(issue, {**spec(1), "approved_by": secret})
    assert "approved_by: must be one person's name" in message and secret not in message


@both_flavours
async def test_a_credential_that_only_the_finished_text_holds_is_refused_and_the_old_form_offered(held, monkeypatch):
    issue = await new_ticket(held)
    monkeypatch.setenv("SY_TEST_TOKEN", "pre-gate checkpoint: draft")
    message = await refused(issue, spec())
    assert message.startswith("Nothing was posted.") and "A credential this process holds" in message
    assert message.endswith("with `# Execution Plan v1` as the first line of `human`.")
    assert await bodies(held, issue) == []


FREE_TEXT = [
    lambda text: (spec(reviewer_orientation=text), HUMAN, DETAIL),
    lambda text: (spec(docs=[text]), HUMAN, DETAIL),
    lambda text: (spec(checks=[{**CHECK, "check": text}]), HUMAN, DETAIL),
    lambda text: ({**spec(), "sources": [{"what": text, "ref": "https://a.example/x"}]}, HUMAN, DETAIL),
    lambda text: ({**spec(), "sources": [{"what": "room answers", "ref": text}]}, HUMAN, DETAIL),
    lambda text: (bail(reason=text), HUMAN, ""),
    lambda text: (bail(owner_options=[text]), HUMAN, ""),
    lambda text: (spec(), text, DETAIL),
    lambda text: (spec(), HUMAN, text),
]
MORE_HOSTILE = [
    "<!-- left open",
    "a\n\n- ```bash\n  ls\n  ```",
    "a\n\n~~~ `x`\nls",
    "# Execution Plan v1",
    "# Execution Plan v9\n\nlater",
    server._AGENT_DETAIL_OPEN,
    "<details>\n<summary>Below this line: for a future agent session, not for your judgment.</summary>\n\nx",
    "</details>\n\nafter",
    '```json\n{"schema": "shipyard.record.v1"}\n```',
    "\x00\x1b[31m",
    "\ud800",
    "> quoted\n> ```\n> open",
]


@both_flavours
@pytest.mark.parametrize("text", [*HOSTILE, *MORE_HOSTILE])
async def test_hostile_text_is_saved_whole_or_refused_and_never_stops_a_reader(held, text):
    """Whatever the text, the answer is `checked` and the readers agree, or nothing was posted."""
    for made in FREE_TEXT:
        issue = await new_ticket(held)
        record, human, detail = made(text)
        try:
            saved = await save(issue, record, human, detail)
        except server.ToolError as exc:
            assert str(exc).startswith("Nothing was posted. Correct this"), exc
            assert await bodies(held, issue) == []
            continue
        assert saved["state"] == "checked", saved
        assert ": checked, " in (await server.get_issue(issue))["records"][0]
        if record["kind"] == "spec":
            plan = await server.plan_file(issue)
            assert plan["fields"]["plan_base_sha"] == SHA
            assert "GATE standard / effort high\n" in Path(plan["path"]).read_text(encoding="utf-8")


def _cut_block(body: str) -> str:
    """The body with its data block cut short, and the section still closed."""
    return body[: body.index('"write"')] + "\n```\n\n</details>\n"


def _newer(body: str) -> str:
    return body.replace('"form": 1', '"form": 2')


def _next_version(body: str) -> str:
    """What a session of release 1.64.0 posts when it writes v6 from the text of v5, its data included."""
    return body.replace("# Execution Plan v5", "# Execution Plan v6", 1)


DAMAGE: dict[str, tuple[Callable[[str], str], bool, str, str]] = {
    "a cut block": (_cut_block, False, "broken", "damaged or cut"),
    "a newer form": (_newer, False, "newer", "update Shipyard"),
    "an edited comment": (lambda body: body, True, "checked", "edited after it was saved"),
    "an old block under the next version": (_next_version, False, "copied", "under the heading of v6"),
}


@both_flavours
@pytest.mark.parametrize(("change", "edit", "state", "says"), DAMAGE.values(), ids=DAMAGE)
async def test_a_damaged_plan_gives_no_fields_and_no_approval_and_stops_nobody(held, change, edit, state, says):
    issue = await ticket_at(held, 4)
    await save(issue, spec(4))
    posted = (await bodies(held, issue))[-1] + "\n"
    if change is _next_version:
        await held.post_comment(issue, change(posted))
    else:
        held.edit_comment(issue, (await ids(held, issue, "First Person"))[0], change(posted))
        if not edit:  # as if it had been posted so
            _forget_the_edit(held)
    await held.set_status(issue, "ready")

    plan = await server.plan_file(issue)

    assert plan["state"] == state and "fields" not in plan and "approved" not in plan, plan
    assert len(plan["warnings"]) == 1 and says in plan["warnings"][0], plan
    assert "`PLAN_BASE_SHA`" in Path(plan["path"]).read_text(encoding="utf-8")
    assert says in "\n".join((await server.get_issue(issue))["records"])


def _forget_the_edit(held: StandIn) -> None:
    with held._state() as state:
        for record in state["issues"].values():
            for comment in record["comments"]:
                comment["edited"] = False


@both_flavours
async def test_a_block_copied_to_another_ticket_gives_no_fields_there(held):
    first, second = await new_ticket(held), await new_ticket(held)
    await save(first, spec())
    await held.post_comment(second, (await bodies(held, first))[0] + "\n")

    plan = await server.plan_file(second)

    assert plan["state"] == "copied" and "fields" not in plan
    assert any("moved or copied" in warning for warning in plan["warnings"]), plan


@both_flavours
async def test_a_plan_is_told_of_a_later_bail_that_it_does_not_answer(held):
    issue = await new_ticket(held)
    await held.set_status(issue, "ready")
    await save(issue, bail("PROJ-1-v1-START-r0"), detail="")
    await save(issue, spec(resolves_bail="PROJ-1-v1-START-r0"))
    await save(issue, bail("PROJ-1-v1-START-r0"), "Said again.", "")
    assert "warnings" not in await server.plan_file(issue), "the plan answers that one"

    await save(issue, bail("PROJ-1-v1-GATE-r1"), detail="")

    plan = await server.plan_file(issue)
    (warning,) = plan["warnings"]
    assert warning.startswith("Bail PROJ-1-v1-GATE-r1 (comment ") and "does not answer it" in warning
    assert "fields" in plan


@both_flavours
async def test_a_plan_whose_data_does_not_count_is_still_told_of_a_later_bail_in_a_line_that_can_be_shown(held):
    issue = await new_ticket(held)
    await held.set_status(issue, "ready")
    await save(issue, spec())
    (first,) = await ids(held, issue, "First Person")
    held.edit_comment(issue, first, (await bodies(held, issue))[0] + "\n")
    await held.post_comment(issue, "# Bail to spec — X\u202e" + "y" * 20_000 + "\n\nWhy.")

    plan = await server.plan_file(issue)

    assert "fields" not in plan and len(plan["warnings"]) == 2, plan
    line = plan["warnings"][1]
    assert line.startswith("Bail 'X\\u202ey") and "is newer than this plan, whose data does not count." in line, line
    assert "Unless `resolves bail` in its file names that bail, run /sy:spec on it first" in line
    assert len(line) < 500 and line.isprintable(), line


@both_flavours
async def test_a_plan_on_a_cut_page_is_judged_on_the_whole_thread_or_gives_no_fields(held, monkeypatch):
    """The newest page has only v6, which a session of release 1.64.0 made from v5's text, data and version included."""
    issue = await ticket_at(held, 4)
    await held.set_status(issue, "ready")
    await save(issue, spec(4))
    v5 = (await bodies(held, issue))[-1] + "\n"
    await held.post_comment(issue, _next_version(v5).replace('"version": 5', '"version": 6'))
    whole, thread = held.get_issue, held.read_comments

    async def newest(issue: str) -> dict:
        read = await whole(issue)
        return {**read, "comments": [c for c in read["comments"] if "Plan v6" in c["body"]], "comments_truncated": True}

    async def cut(issue: str) -> dict:
        return {**await thread(issue), "comments_truncated": True}

    async def fails(issue: str) -> dict:
        raise TrackerError("the read timed out")

    monkeypatch.setattr(held, "get_issue", newest)
    plan = await server.plan_file(issue)
    assert (plan["version"], plan["state"], plan["comments_truncated"]) == (6, "copied", True), plan
    assert "fields" not in plan and "copied from comment " in plan["warnings"][0], plan
    for read in (cut, fails):
        monkeypatch.setattr(held, "read_comments", read)
        plan = await server.plan_file(issue)
        assert plan["version"] == 6 and not {"fields", "approved"} & set(plan), plan
        assert sum("whole thread could not be read" in warning for warning in plan["warnings"]) == 1, plan


@both_flavours
async def test_a_plan_on_a_cut_page_keeps_its_fields_when_the_whole_thread_says_they_are_its_own(held, monkeypatch):
    issue = await ticket_at(held, 4)
    await held.set_status(issue, "ready")
    await save(issue, spec(4))
    whole = held.get_issue

    async def newest(issue: str) -> dict:
        read = await whole(issue)
        return {**read, "comments": [c for c in read["comments"] if "Plan v5" in c["body"]], "comments_truncated": True}

    monkeypatch.setattr(held, "get_issue", newest)
    plan = await server.plan_file(issue)
    assert plan["fields"]["plan_base_sha"] == SHA and "warnings" not in plan, plan


@both_flavours
async def test_a_plan_edited_without_its_last_line_end_is_read_by_its_text(held):
    issue = await new_ticket(held)
    await held.set_status(issue, "ready")
    await save(issue, spec())
    (first,) = await ids(held, issue, "First Person")
    changed = (await bodies(held, issue))[0].rstrip().replace("Edit `app.py`", "Edit `main.py`")
    held.edit_comment(issue, first, changed)

    plan = await server.plan_file(issue)

    assert plan["state"] == "checked" and "fields" not in plan, plan
    text = Path(plan["path"]).read_text(encoding="utf-8")
    assert "Edit `main.py`" in text and text.endswith("GATE standard / effort high\n"), text


@both_flavours
async def test_one_save_that_landed_twice_is_one_plan_and_its_oldest_comment_is_the_pin(held):
    """A lost reply and a tracker that shows the comment late: the second try cannot know of the first."""
    issue = await ticket_at(held, 4)
    held.lose_reply()
    held.delay_comment(2)
    await refused(issue, spec(4))
    await save(issue, spec(4))
    first, second = await ids(held, issue, "First Person")

    plan = await server.plan_file(issue)

    assert (plan["comment_id"], plan["state"]) == (first, "checked") and first != second
    lines = (await server.get_issue(issue))["records"]
    assert lines == [f"spec v5: checked, comment {first} by First Person"]
    assert (await save(issue, spec(5)))["version"] == 6


# ---- record_check --------------------------------------------------------------------------------------------------


@both_flavours
async def test_record_check_says_what_post_comment_would_and_posts_nothing(held, monkeypatch):
    issue = await ticket_at(held, 4)
    monkeypatch.setattr(held, "post_comment", None)
    good = await server.record_check(spec(4), issue, HUMAN, DETAIL)
    bad = await server.record_check(spec(4, plan_base_sha="x"), issue, "", DETAIL)
    long = await server.record_check(spec(4), issue, HUMAN, LONG)
    early = await server.record_check(spec(), "", HUMAN, DETAIL)
    monkeypatch.undo()

    assert (good["valid"], good["errors"], good["limit"]) == (True, [], held.body_limit)
    text = Path(good["path"]).read_text(encoding="utf-8")
    assert text.startswith("# Execution Plan v5\n\nSupersedes: v4\n\nApproach: spec\n\nApproved by Ana, as the agent")
    assert len(text) == good["length"] and '"schema": "shipyard.record.v1"' in text
    assert bad["valid"] is False and len(bad["errors"]) == 2 and "path" not in bad
    assert long["valid"] is False and "characters and the limit" in long["errors"][0] and Path(long["path"]).is_file()
    assert early["valid"] is True and "/sy:ship `<task>`" in Path(early["path"]).read_text(encoding="utf-8")


@both_flavours
async def test_record_check_writes_no_file_for_a_text_that_holds_a_credential(held, monkeypatch, tmp_path):
    monkeypatch.setenv("SY_TEST_TOKEN", "pre-gate checkpoint: draft")
    read = await server.record_check(spec(), "", HUMAN, DETAIL)
    assert read["valid"] is False and "A credential this process holds" in read["errors"][0]
    assert "path" not in read and list(tmp_path.rglob("record-check-*")) == []


@pytest.mark.parametrize("flavour", ["markdown"])
async def test_record_check_says_when_a_fault_may_come_from_a_value_that_post_comment_leaves_in(held, monkeypatch):
    issue = await new_ticket(held)
    monkeypatch.setenv("GH_AUTH_ORG", "octocat")
    given = spec(resolves_bail="octocat-1-v1-GATE-r0")

    short = await server.record_check(given, "1", HUMAN, DETAIL)
    whole = await server.record_check(given, issue, HUMAN, DETAIL)

    assert short["valid"] is False and short["errors"][0].startswith("fields.resolves_bail: "), short
    assert "The value of GH_AUTH_ORG was taken out first." in short["errors"][-1], short
    assert whole["valid"] is True and (await save("1", given))["state"] == "checked"
    named = await server.record_check(spec(docs=None), "1", HUMAN, DETAIL)
    assert len(named["errors"]) == 1, "with nothing redacted there is nothing to add"


# ---- what a person writes into a saved comment ---------------------------------------------------------------------


@both_flavours
@pytest.mark.parametrize("newer", [True, False], ids=["a newer form", "the last plan's data"])
async def test_a_plan_with_text_below_data_that_does_not_count_says_so_and_names_a_later_bail(held, newer):
    """Release 1.64.0 carries a comment on to the next version and ends it with its own lines."""
    issue = await new_ticket(held)
    await save(issue, spec())
    await held.set_status(issue, "ready")
    half = server._agent_half((await bodies(held, issue))[0])
    if newer:
        half = half.replace('"form": 1', '"form": 2')
    said = f"# Execution Plan v{1 if newer else 2}\n\nWhy."
    body = server._two_part("human", said, f"{half}\n\n/sy:ship X\n\nSTART a / BUILD b / GATE c / effort high")
    if newer:
        (first,) = await ids(held, issue, "First Person")
        held.edit_comment(issue, first, body)
    else:
        await held.as_user("Second Person").post_comment(issue, body)
    await save(issue, bail("PROJ-1-v2-GATE-r1"))

    plan = await server.plan_file(issue)

    assert plan["state"] == ("newer" if newer else "copied") and "fields" not in plan, plan
    assert "Bail PROJ-1-v2-GATE-r1 " in plan["warnings"][-1], plan
    about = [line for line in (await server.get_issue(issue))["records"] if line.startswith("spec")][-1]
    assert (": newer, " if newer else ": copied, ") in about, about


@both_flavours
@pytest.mark.parametrize(
    "above", ["Why this way.", "## Changes", "- docs requiring updates", "Approach: spec\n\n/sy:ship", "```json\n{"]
)
async def test_a_persons_text_anywhere_above_the_block_reaches_the_next_step(held, above):
    issue = await new_ticket(held)
    await held.set_status(issue, "ready")
    await save(issue, spec())
    (first,) = await ids(held, issue, "First Person")
    (body,) = await bodies(held, issue)
    head, found, rest = body.rpartition(above)
    assert found
    held.edit_comment(issue, first, f"{head}By hand.\n\n{found}{rest}")

    plan = await server.plan_file(issue)

    assert "edited after it was saved" in plan["warnings"][0] and "fields" not in plan, plan
    # The first of these is the half that a person reads, and the file holds the other one.
    assert ("By hand." in Path(plan["path"]).read_text(encoding="utf-8")) is (above != "Why this way.")


# ---- what a message says of a value from outside -------------------------------------------------------------------

ODD = "\u202eX\n# Execution Plan v9 " + "y" * 20_000


async def _by_an_odd_author(held: StandIn, issue: str, monkeypatch) -> str:
    await held.as_user(ODD).post_comment(issue, old_plan(4))
    return await refused(issue, spec(3))


async def _an_odd_time(held: StandIn, issue: str, monkeypatch) -> str:
    await held.post_comment(issue, old_plan(4))
    _odd_reads(held, monkeypatch, created=ODD, id=ODD)
    return await refused(issue, spec(3))


async def _a_read_that_fails(held: StandIn, issue: str, monkeypatch) -> str:
    monkeypatch.setattr(held, "read_comments", _failing(False))
    return await refused(issue, spec())


async def _a_post_that_fails(held: StandIn, issue: str, monkeypatch) -> str:
    monkeypatch.setattr(held, "post_comment", _failing(False))
    return await refused(issue, spec())


async def _a_post_that_is_refused(held: StandIn, issue: str, monkeypatch) -> str:
    monkeypatch.setattr(held, "post_comment", _failing(True))
    return await refused(issue, spec())


async def _a_post_that_is_refused_after_one_that_failed(held: StandIn, issue: str, monkeypatch) -> str:
    held.fail_post()
    await refused(issue, spec())
    return await _a_post_that_is_refused(held, issue, monkeypatch)


async def _a_read_back_that_fails(held: StandIn, issue: str, monkeypatch) -> str:
    post = held.post_comment

    async def then_no_read(issue: str, body: str) -> dict:
        monkeypatch.setattr(held, "read_comments", _failing(False))
        return await post(issue, body)

    monkeypatch.setattr(held, "post_comment", then_no_read)
    return _warned(await save(issue, spec()), "unconfirmed")


async def _an_odd_answer_to_a_post(held: StandIn, issue: str, monkeypatch) -> str:
    _odd_posts(held, monkeypatch)
    held.delay_comment(50)
    return _warned(await save(issue, spec()), "unconfirmed")


async def _an_odd_answer_to_an_earlier_post(held: StandIn, issue: str, monkeypatch) -> str:
    await _an_odd_answer_to_a_post(held, issue, monkeypatch)
    return _warned(await save(issue, spec(), "Other words."), "clash")


async def _a_clash_of_odd_comments(held: StandIn, issue: str, monkeypatch) -> str:
    held.before_post(lambda: held.as_user("Second Person").post_comment(issue, old_plan(1)))
    _odd_reads(held, monkeypatch, id=ODD)
    return _warned(await save(issue, spec()), "clash")


async def _a_credential_at_an_odd_url(held: StandIn, issue: str, monkeypatch) -> str:
    await save(issue, bail(), "It opens with hunter2hunter2.")
    monkeypatch.setenv("SY_TEST_TOKEN", "hunter2hunter2")
    _odd_reads(held, monkeypatch, url=ODD)
    return _warned(await save(issue, bail(), "It opens with hunter2hunter2."), "checked")


async def _an_odd_name(held: StandIn, issue: str, monkeypatch) -> str:
    return await refused(issue, bail("X\u202e" + "y" * 20_000), "# Bail to spec \u2014 other\n\nWhy.")


async def _html_left_open(held: StandIn, issue: str, monkeypatch) -> str:
    return await refused(issue, spec(), "<!-- \u202e" + "y" * 200)


async def _a_fence_that_hides(held: StandIn, issue: str, monkeypatch) -> str:
    return await refused(issue, spec(), "~~~ `\u202e`" + "y" * 200)


def _failing(refused: bool) -> Callable[..., Any]:
    async def fail(*args: object) -> dict:
        failure = TrackerError(ODD)
        failure.refused = refused
        raise failure

    return fail


def _odd_reads(held: StandIn, monkeypatch, **odd: str) -> None:
    whole = held.read_comments

    async def read(issue: str) -> dict:
        thread = await whole(issue)
        comments = [comment | {k: f"{n} {v}" for k, v in odd.items()} for n, comment in enumerate(thread["comments"])]
        return {**thread, "comments": comments}

    monkeypatch.setattr(held, "read_comments", read)


def _odd_posts(held: StandIn, monkeypatch) -> None:
    post = held.post_comment

    async def answered(issue: str, body: str) -> dict:
        return {**await post(issue, body), "comment_id": ODD, "url": ODD}

    monkeypatch.setattr(held, "post_comment", answered)


def _warned(saved: dict[str, Any], state: str) -> str:
    assert saved["state"] == state, saved
    return " ".join(saved["warnings"])


@both_flavours
@pytest.mark.parametrize(
    "message",
    [
        _by_an_odd_author,
        _an_odd_time,
        _a_read_that_fails,
        _a_post_that_fails,
        _a_post_that_is_refused,
        _a_post_that_is_refused_after_one_that_failed,
        _a_read_back_that_fails,
        _an_odd_answer_to_a_post,
        _an_odd_answer_to_an_earlier_post,
        _a_clash_of_odd_comments,
        _a_credential_at_an_odd_url,
        _an_odd_name,
        _html_left_open,
        _a_fence_that_hides,
    ],
)
async def test_a_value_from_outside_stands_in_a_message_as_one_line_that_is_cut_and_escaped(held, monkeypatch, message):
    said = await message(held, await new_ticket(held), monkeypatch)
    assert said.isprintable() and "\\u202e" in said and len(said) < 8_000, said[:3_000]


@pytest.mark.parametrize("flavour", ["markdown"])
async def test_a_url_and_a_trackers_message_of_a_usual_length_stand_whole_in_a_message(held, monkeypatch):
    long = "https://github.com/" + "o" * 39 + "/" + "r" * 100 + "/issues/123456#issuecomment-1234567890"
    issue, post = await new_ticket(held), held.post_comment

    async def answered(issue: str, body: str) -> dict:
        return {**await post(issue, body), "url": long}

    monkeypatch.setattr(held, "post_comment", answered)
    held.delay_comment(50)
    assert f"look at {long}; " in (await save(issue, spec()))["warnings"][0]

    async def fails(*args: object) -> dict:
        raise TrackerError("x" * 2_300 + " Fix the token.")

    monkeypatch.setattr(held, "post_comment", fails)
    assert "x Fix the token. " in await refused(issue, bail())


@both_flavours
async def test_what_a_save_tells_its_caller_in_code_stays_out_of_the_tools_answer(held):
    issue = await ticket_at(held, 4)
    second = held.as_user("Second Person")
    for state in ("checked", "clash"):
        if state == "clash":
            held.before_post(lambda: second.post_comment(issue, old_plan(6)))
        version = 4 if state == "checked" else 5
        saved = await save(issue, spec(version))
        assert saved["state"] == state, saved
        told = {"warnings"} if state == "clash" else set()
        assert set(saved) == {"id", "comment_id", "url", "kind", "version", "state", "scrub"} | told
