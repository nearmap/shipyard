"""A working context from the state files to the ticket and back, over the stand-in tracker in both flavours."""

from __future__ import annotations

from functools import partial
import json
from pathlib import Path
import subprocess
from typing import Any

import pytest

from sy_tools import config, record_save, records, run_state, server, working_context
from sy_tools.tests.test_records import HOSTILE
from sy_tools.tests.test_working_context import PRIVATE_TEXT, SECRETS, SHA, USEFUL, full_run_state, leaks
from sy_tools.tests.tracker.test_stand_in import StandIn, new_ticket, stand_in, use_config

both_flavours = pytest.mark.parametrize("flavour", ["rich", "markdown"])
pytestmark = pytest.mark.anyio

BLOCKS = [
    "```\ncode\n```",
    "```py\nx = 1",
    "~~~\nopen",
    "# Working context v9\n\n## b",
    "# Execution Plan v9",
    "- a\n- b\n  - c\n1. d",
    "a\n===\n---",
    "| a | b |\n|---|---|",
    server._AGENT_DETAIL_OPEN,
    server._AGENT_DETAIL_CLOSE,
    server._LEGACY_AGENT_DETAIL_TAG,
    "a <!-- b\n\n\n<pre>",
    '```json\n{"schema": "shipyard.record.v1", "kind": "context"}\n```',
    "ends with a\\",
]


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def held(tmp_path, monkeypatch, flavour: str) -> StandIn:
    use_config(monkeypatch, tmp_path, flavour)
    for name, value in SECRETS.items():
        monkeypatch.setenv(name, value)
    subprocess.run(["git", "config", "user.name", "ana@example.com"], cwd=tmp_path / "repo", check=True)
    return stand_in(tmp_path / "state", flavour, "First Person")


async def share(held: StandIn, issue: str, made: working_context.Projection) -> dict[str, Any]:
    scrub = server._Scrub()
    request = record_save.Request(
        {"kind": "context", "fields": made.fields, "sources": made.sources}, made.human, agent_detail=""
    )
    finish = partial(server._finished, held, scrub.clean)
    return await record_save.save(held, issue, request, clean=scrub.clean, finish=finish)


def projected(tmp_path: Path, issue: str, name: str, text: str) -> working_context.Projection:
    """A share of the state file `name`, which holds `text` in each free field, with the real places and scrub."""
    folder = config.scratch_dir(issue)
    run = {**full_run_state(text), "repo": config.repo_name()}
    (folder / run_state.FILENAME).write_text(json.dumps(run), encoding="utf-8")
    ship = {
        "worktree": str(tmp_path / "repo"),
        "accepted_deviations": [text, {"source": "owner_ruling", "finding": text, "choice": text}],
        "pending_question": full_run_state(text)["pending_question"],
        "pregate_checkpoint_request_text": text,
        "worker_runs": [{"account": "ana-work", "attempts": [{"session_id": "session_01AbCdEf"}]}],
    }
    # JSON is YAML too, and keeps a text that YAML's own writer folds.
    (folder / run_state.SHIP_FILENAME).write_text(json.dumps(ship), encoding="utf-8")
    found = working_context.choose(folder, "ship" if name == run_state.SHIP_FILENAME else "spec", config.repository())
    measured = {"pushed_head": SHA, "unmerged_slices": [text]}
    return working_context.project(
        found,
        issue,
        scrub=server._Scrub().clean,
        places=working_context.places(found),
        measured=measured,
        ruled_out=[{"option": text, "why": text}],
        findings=[{"text": text, "link": "https://example.com/a_b"}],
        questions=[{"question": text, "options": [{"label": text, "description": text}], "context": text}],
    )


@both_flavours
@pytest.mark.parametrize("name", [run_state.FILENAME, run_state.SHIP_FILENAME])
async def test_no_private_value_reaches_the_ticket_and_the_useful_text_does(held, tmp_path, name):
    issue = await new_ticket(held)
    text = PRIVATE_TEXT.replace("/srv/w/repo/", f"{tmp_path}/repo/")
    text = text.replace("/srv/scratch/T-1/", f"{config.scratch_dir(issue)}/").replace("/srv/w/", f"{tmp_path}/")
    text = text.replace("the work account", "a seat")

    saved = await share(held, issue, projected(tmp_path, issue, name, text))

    assert (saved["version"], saved["state"]) == (1, "checked"), saved
    (comment,) = (await held.read_comments(issue))["comments"]
    body = comment["body"]
    assert leaks(body) == [] and str(tmp_path) not in body, "in the text and in the data"
    record = records.parse(body)
    assert record and record.record and record.record.for_ is None, "an e-mail address is no person's name"
    data = json.dumps(record.record.model_dump(by_alias=True), ensure_ascii=False)
    printed = body.split("```json")[0].replace("\\", "").replace("`", "")
    for part in USEFUL:
        assert part in data and part in printed, part


@both_flavours
@pytest.mark.parametrize("name", [run_state.FILENAME, run_state.SHIP_FILENAME])
@pytest.mark.parametrize("text", [*(text for text in HOSTILE if len(text) < 1_000), *BLOCKS])
async def test_hostile_text_in_every_field_is_saved_and_reads_back_whole(held, tmp_path, name, text):
    issue = await new_ticket(held)
    made = projected(tmp_path, issue, name, text)

    saved = await share(held, issue, made)

    assert saved["state"] == "checked", saved
    (comment,) = (await held.read_comments(issue))["comments"]
    found = records.parse(comment["body"])
    assert found and found.record
    assert found.record.body.model_dump(by_alias=True) == made.fields
    if name == run_state.FILENAME:
        assert made.fields["open_threads"] == [text.strip()], "the data keeps the lines"


@both_flavours
async def test_the_copy_of_a_draft_keeps_its_layout_and_loses_what_is_private(held, tmp_path):
    folder = config.scratch_dir("T-1")
    (folder / run_state.FILENAME).write_text(json.dumps({"repo": config.repo_name()}), encoding="utf-8")
    found = working_context.places(working_context.choose(folder, "spec", config.repository()))
    code = f"```sh\ncat {tmp_path}/repo/app.py {folder}/r2.md\n```"
    draft = f"# Plan\n\n{code}\n\n- /home/bob/x\n\n1. {SECRETS['EXAMPLE_TOKEN']}\n"

    made, count = working_context.shareable(draft, scrub=server._Scrub().clean, places=found)

    assert made == (
        "# Plan\n\n```sh\ncat app.py `r2.md` (only on the first machine)\n```\n\n- (local path)\n\n"
        "1. <REDACTED:EXAMPLE_TOKEN>\n"
    )
    assert count == 3
