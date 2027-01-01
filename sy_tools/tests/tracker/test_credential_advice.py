"""What a record on a ticket is told of a text that looks like a credential, and what a bail's fixes come back as."""

from __future__ import annotations

from typing import Any

import pytest

from sy_tools import server
from sy_tools.tests.tracker.test_trail import (  # noqa: F401
    AFTER,
    a_task,
    anyio_backend,
    bail_of,
    run_of,
    spec,
    world,
)

pytestmark = [pytest.mark.anyio, pytest.mark.parametrize("flavour", ["rich", "markdown"])]

LOGIN = "postgres://app:n0rth-9-south@db.example.test/app"
FIX = """FINDING: F_1; SOURCE: gate; DISPOSITION: accept; ROOT_CAUSE_KEY: lock-not-freed
FIX: `app/store.py:41`: `with lock:` for `acquire()` -> `release()`; a < b && c > d; `<details>` ends in `</details>`
  - see <!-- here -->
ENUMERATE: `grep -n 'acquire(' app/*.py` -> 2 hits
ESCALATE: none"""


@pytest.mark.parametrize(
    ("kind", "fields"),
    [("spec", spec("AC1")), ("bail", bail_of()), ("run", run_of()), ("mvp-reference", AFTER["mvp-reference"][1])],
)
async def test_a_text_like_a_credential_is_named_before_and_after_the_save_and_stops_nothing(
    world: Any,  # noqa: F811
    kind: str,
    fields: dict[str, Any],
) -> None:
    _, (_, issue) = world.now("Ana"), await a_task(world)
    record = {"kind": kind, "fields": fields}
    checked = await server.record_check(record, issue, "Words.", f"It needs {LOGIN} to run.")
    saved = await server.post_comment(issue, "Words.", f"It needs {LOGIN} to run.", record)
    again = await server.post_comment(issue, "Words.", f"It needs {LOGIN} to run.", record)
    assert (checked["valid"], saved["state"], again["already_saved"]) == (True, "checked", True)
    for told in (checked, saved, again):
        (warning,) = [one for one in told["warnings"] if "looks like a credential" in one]
        assert warning.startswith("agent_detail: holds what looks like a credential, `needs (credential) ")
        assert "n0rth" not in str(told["warnings"])


async def test_what_this_process_took_out_already_is_not_named_again(
    world: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SHOP_API_TOKEN", "n0rth-9-south")
    _, (_, issue) = world.now("Ana"), await a_task(world)
    saved = await server.post_comment(issue, "Words.", LOGIN, {"kind": "bail", "fields": bail_of()})
    assert saved["scrub"]["redactions"] == 1 and "warnings" not in saved, saved


async def test_the_fixes_of_a_bail_come_back_word_for_word(world: Any) -> None:  # noqa: F811
    held, (_, issue) = world.now("Ana"), await a_task(world)
    saved = await server.post_comment(issue, "Words.", f"```text\n{FIX}\n```", {"kind": "bail", "fields": bail_of()})
    body = (await held.read_comments(issue))["comments"][-1]["body"]
    assert saved["state"] == "checked" and FIX in body.replace("\r\n", "\n"), body
