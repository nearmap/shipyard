"""Two writers on one ticket, in random order, with lost replies, late comments and failed reads.

`race` plays one seed and checks what must hold whatever happened: each text is on the ticket, in a copy on disk or
was refused with nothing posted; a retry adds no second comment that a reader would count; and each version that
stands twice is named by a later read.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from contextvars import ContextVar
from functools import partial
import inspect
import json
from pathlib import Path
import random
import re
from typing import Any
import uuid

import anyio
import pytest

from sy_tools import config, record_save, server
from sy_tools.tests.test_records import BAIL, SPEC
from sy_tools.tests.tracker.test_record_save import answer, review, save, spec
from sy_tools.tests.tracker.test_stand_in import StandIn, bodies, new_ticket, stand_in, use_config

SEEDS = 40


class Slow:
    """A writer's own view of the tracker: each call takes a random number of turns before and after it acts."""

    def __init__(self, held: StandIn, rng: random.Random) -> None:
        self.held, self.rng = held, rng
        self.last_read = ""
        self.wrong: list[str] = []
        """What a post broke. Kept, not raised: a save answers for any error of its tracker."""

    def __getattr__(self, name: str) -> Any:
        found = getattr(self.held, name)
        if not inspect.iscoroutinefunction(found):
            return found

        async def call(*args: Any) -> Any:
            await self.turns()
            if name == "post_comment":
                self.check_post(args[1])
            try:
                answer = await found(*args)
                if name == "read_comments":
                    self.last_read = "\n".join(comment["body"] for comment in answer["comments"])
                return answer
            finally:
                await self.turns()

        return call

    def check_post(self, body: str) -> None:
        """What is about to be posted is new to the thread as this writer last read it."""
        if re.findall(r'"write": "\w+"', body)[0] in self.last_read:
            self.wrong.append("it posts again what it was shown")
        shown = [int(version) for version in re.findall(r"^# Execution Plan v(\d+)", self.last_read, re.MULTILINE)]
        for version in re.findall(r"^# Execution Plan v(\d+)", body, re.MULTILINE):
            if int(version) != max(shown) + 1:
                self.wrong.append("it posts a plan on another version than the newest it was shown")

    async def turns(self) -> None:
        for _ in range(self.rng.randrange(8)):
            await anyio.sleep(0)


class Inline:
    """`anyio.to_thread` without a thread, so that a seed always plays the same."""

    @staticmethod
    async def run_sync(function: Any) -> Any:
        return function()


ADAPTER: ContextVar[Any] = ContextVar("ADAPTER")
MACHINE: ContextVar[Path] = ContextVar("MACHINE")


def everything(held: StandIn) -> list[dict[str, Any]]:
    """Every stored comment, those no read shows yet included."""
    with held._state() as state:
        (record,) = state["issues"].values()
        return [{**comment, "body": held._markdown(comment["body"])} for comment in record["comments"]]


def kept(folder: Path) -> str:
    return "".join(path.read_text(encoding="utf-8") for path in folder.rglob("records/*.json"))


async def write(
    held: StandIn, issue: str, name: str, rng: random.Random, folder: Path, seen: Counter[str], *, late: bool
) -> None:
    """One agent: it saves a few texts, and after each answer does what the answer says."""
    mine = Slow(held, rng)
    ADAPTER.set(mine)
    MACHINE.set(folder)
    base: int | None = 4
    for number in range(rng.randrange(1, 4)):
        text = f"text-{name}-{number}"
        plan, unconfirmed = rng.random() < 0.7, False
        for _ in range(6):
            for fault, chance in (("lose_reply", 0.2), ("fail_post", 0.1), ("fail_reads", 0.1)):
                if rng.random() < chance:
                    getattr(held, fault)()
            if late and rng.random() < 0.25:
                held.delay_comment(rng.randrange(1, 6))
            record: dict[str, Any] = {"kind": "bail", "fields": {**BAIL, "id": f"PROJ-1-{name}-v3-GATE-r{number}"}}
            if plan:
                record = {"kind": "spec", "fields": SPEC, "base_version": base}
            before = sum(text in comment["body"] for comment in everything(held))
            try:
                answer = await server.post_comment(issue, text, f"changes of {text}", record)
            except server.ToolError as exc:
                message = str(exc)
                after = sum(text in comment["body"] for comment in everything(held))
                if message.startswith("Nothing was posted"):
                    seen["nothing posted"] += 1
                    assert after == before, f"it said nothing was posted: {message}"
                    if "your own earlier save" in message:
                        break
                    listed = set(re.findall(r"comment (\S+) by", message))
                    own = {held._read_id(comment) for comment in everything(held) if text in comment["body"]}
                    assert not listed & own, "it did not say that the newest plan is this writer's own"
                    if newest := re.search(r"with `base_version: (\d+)`", message):
                        base = int(newest[1])
                else:
                    seen["not known"] += 1
                    assert after or text in kept(folder), f"{text} is nowhere: {message}"
                continue
            finally:
                held.clear_faults()
                assert not mine.wrong, mine.wrong
            seen[answer["state"]] += 1
            after = sum(text in comment["body"] for comment in everything(held))
            assert not (unconfirmed and after > before), "a post the tracker had confirmed was sent again"
            unconfirmed = answer["state"] == "unconfirmed"
            assert answer["state"] in {"checked", "clash", "unconfirmed"}, answer
            seen["already saved"] += answer.get("already_saved", False)
            assert any(text in comment["body"] for comment in everything(held)), answer
            if answer["state"] == "checked":
                base = answer.get("version", base)
                break
            if answer["state"] == "clash":
                assert "None of them is chosen" in answer["warnings"][0]
                base = answer["version"]
                break


async def race(seed: int, flavour: str, folder: Path) -> Counter[str]:
    """Play one seed, check the ticket it leaves, and count what happened."""
    rng, seen = random.Random(seed), Counter[str]()
    held = stand_in(folder / "state", flavour, "Earlier Person")
    issue = (await held.create_issue("task", "A task"))["id"]
    await held.post_comment(issue, server._two_part("human", "# Execution Plan v4\n\nWhy.", "- resolves bail: none"))
    machines = [folder / "machine-1", folder / rng.choice(["machine-1", "machine-2"])]
    late = rng.random() < 0.5
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(server.tracker, "adapter", ADAPTER.get)
        patch.setattr(record_save, "to_thread", Inline)
        patch.setattr(record_save, "LOCK_STEP", 0)
        patch.setattr(record_save.uuid, "uuid4", lambda: uuid.UUID(int=rng.getrandbits(128)))

        def scratch(name: str) -> Path:
            made = MACHINE.get() / re.sub(r"\W+", "-", name)
            made.mkdir(parents=True, exist_ok=True)
            return made

        patch.setattr(config, "scratch_dir", scratch)
        with anyio.fail_after(60):
            async with anyio.create_task_group() as tasks:
                for name, machine in zip(("one", "two"), machines, strict=True):
                    tasks.start_soon(partial(write, late=late), held.as_user(name), issue, name, rng, machine, seen)
        ADAPTER.set(held)
        MACHINE.set(folder / "reader")
        await check(held, issue, seen, one_machine=machines[0] == machines[1], late=late)
    return seen


async def check(held: StandIn, issue: str, seen: Counter[str], *, one_machine: bool, late: bool) -> None:
    for _ in range(6):  # until each late comment shows
        await held.read_comments(issue)
    comments = everything(held)
    writes, plans = defaultdict(list), defaultdict(dict)
    replaced: dict[int, set[str]] = defaultdict(set)
    for comment in comments[1:]:
        data = json.loads(comment["body"].split("```json\n")[1].split("\n```")[0])
        writes[data["write"]].append(comment)
        if data["kind"] == "spec":
            plans[data["version"]].setdefault(data["write"], held._read_id(comment))
            for one in data["replaces"]:
                replaced[one["version"]].add(one["comment"])
    texts = Counter(re.search(r"text-\w+-\d+", comment["body"])[0] for comment in comments[1:])  # ty: ignore[not-subscriptable]
    seen["comments"] += len(comments) - 1
    # A second comment of one save is possible only where the first was still hidden and its answer had been lost.
    for same in writes.values():
        seen["one save twice, joined"] += len(same) > 1
        assert len({comment["body"] for comment in same}) == 1
        assert late or len(same) == 1, "a retry posted a second comment"
    for text, count in texts.items():
        ids = {write: same[0]["body"].partition("\n")[0] for write, same in writes.items() if text in same[0]["body"]}
        assert late or len(set(ids.values())) == len(ids), "one call made two saves"
        seen["one text under two versions"] += len(ids) > 1
        assert count == sum(len(writes[write]) for write in ids)

    read = await server.get_issue(issue)
    lines = read.get("records", [])
    assert len(lines) == len(writes), "a reader counts each save once"
    for version, saves in plans.items():
        assert late or not one_machine or len(saves) == 1, "the lock and the second read let no clash through"
        here = [line for line in lines if line.startswith(f"spec v{version}: ")]
        if len(saves) > 1 and not set(saves.values()) <= replaced[version]:
            seen["clashes left standing"] += 1
            for line in here:
                assert ": clash, " in line and all(one in line for one in saves.values()), line
        else:
            seen["clashes cleared by a later version"] += len(saves) > 1
            assert all(": checked, " in line for line in here), here
    newest = max(plans, default=4)
    if len(plans.get(newest, {})) > 1:
        with pytest.raises(server.ToolError, match=f"execution plan comments at v{newest}"):
            await server.plan_file(issue)
    else:
        assert (await server.plan_file(issue))["version"] == newest
    seen["seeds on one machine"] += one_machine


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.mark.anyio
@pytest.mark.parametrize("flavour", ["rich", "markdown"])
async def test_no_text_is_lost_and_no_clash_goes_unnamed_whatever_the_order(tmp_path, monkeypatch, flavour):
    use_config(monkeypatch, tmp_path, flavour)
    seen = Counter[str]()
    for seed in range(SEEDS):
        seen += await race(seed, flavour, tmp_path / str(seed))
    # The run is worth something only when each of these came up.
    for outcome in ("checked", "clash", "unconfirmed", "not known", "nothing posted", "already saved"):
        assert seen[outcome], seen


@pytest.mark.anyio
@pytest.mark.parametrize("flavour", ["rich", "markdown"])
async def test_a_review_that_lands_between_the_sign_off_and_the_save_is_never_skipped(tmp_path, monkeypatch, flavour):
    use_config(monkeypatch, tmp_path, flavour)
    held = stand_in(tmp_path / "state", flavour, "Ana")
    monkeypatch.setattr(server.tracker, "adapter", lambda: held)
    ben, issue = held.as_user("Ben"), await new_ticket(held)
    first = await save(issue, spec())
    signed_off = spec(1, docs=["docs/usage.md"])

    async def ben_reviews(number: int) -> str:
        await save(issue, review(first["comment_id"], number=number), f"Review {number}.", "", by=ben)
        return (await held.read_comments(issue))["comments"][-1]["id"]

    comment = await ben_reviews(1)
    with pytest.raises(server.ToolError, match=r"leaves out F1, F2\..* ask for the sign-off again"):
        await save(issue, signed_off)
    assert len(await bodies(held, issue)) == 2

    # Sent, with an answer that was lost: a review that lands then is named too, and nobody is told that no plan stands.
    answered = spec(1, answers=[answer(comment, "F1"), answer(comment, "F2")])
    held.fail_post()
    with pytest.raises(server.ToolError, match="not known whether the comment was posted"):
        await save(issue, answered)
    second = await ben_reviews(2)
    with pytest.raises(server.ToolError, match="was also sent before, and whether that stands is not known"):
        await save(issue, answered)

    # One that lands while the save is under way is behind its check: the plan stands, and the review stays open.
    answered["fields"]["answers"] += [answer(second, "F1"), answer(second, "F2")]
    # Ben is on a machine of his own, which the lock of this one does not hold.
    third = (await held.read_comments(issue))["comments"][-1]["body"].replace("v1-r2", "v1-r3")
    third = re.sub(r'"write": "\w+"', '"write": "another"', third)
    held.before_post(lambda: ben.post_comment(issue, third))
    held.lose_reply()
    with pytest.raises(server.ToolError, match="not known whether the comment was posted"):
        await save(issue, answered)
    saved = await save(issue, answered)
    assert saved["already_saved"] is True and saved["version"] == 2, "sent twice, it is one record"
    assert sum(body.startswith("# Execution Plan v2") for body in await bodies(held, issue)) == 1
    await held.set_status(issue, "ready")
    (late,) = [c["id"] for c in (await held.read_comments(issue))["comments"] if "v1-r3" in c["body"]]
    (warning,) = (await server.plan_file(issue))["warnings"]
    assert warning.startswith(f"Review {late} has findings that no plan or build answers: F1, F2.")
