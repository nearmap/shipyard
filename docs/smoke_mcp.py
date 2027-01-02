#!/usr/bin/env python3
"""smoke_mcp.py — end-to-end exercise of the canonical verb surface, over a real MCP connection.

WARNING: THIS CREATES REAL ISSUES (an Epic + 3 Tasks), real comments, a real attachment, and real
         board moves in whatever project `.shipyard/config.json` resolves to. Point it at a SCRATCH
         project, never a production one. It refuses to run until you set SMOKE_LIVE=1.

Run it from the consuming project: the server resolves configuration from its own working directory,
so that project's board is the one smoked. This file names no tracker and imports no adapter, and
`validate_config` runs first so the transcript reports whichever one the server resolved.

Verbs exercised: preflight, create-issue, create-child, get-issue, update-issue, add-line, find-issues,
  set-status, assign, link-parent, add-dependency, remove-dependency, add-link, add-label, post-comment, post-log,
  link-pr, attach-artifact, type-convert, attachment-download, attachment-update.

Also exercised, serving no canonical verb: `plan_file` — posted a two-part plan comment and recovered
its agent-facing half off the live tracker, which is the only place that round trip is really proven; and
`report-ledger`, whose second entry must keep what the first one recorded.

Cleanup: created issues are left in place unless SMOKE_CLEANUP=1 moves them to `done`; the canonical
verb surface has no delete verb, so removal is manual. Nothing this run did not create is touched.

Commands:
  run          # SMOKE_LIVE=1 required; spawns the server and drives every verb live
  self-test    # offline: parser and scenario tool-name structure, no server, no network
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import io
import json
import os
from pathlib import Path
import re
import tempfile
import time
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import mcp

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
OPT_IN_ENV = "SMOKE_LIVE"
CLEANUP_ENV = "SMOKE_CLEANUP"
PR_PLACEHOLDER = "https://example.invalid/repo/pull/1"
SMOKE_LABEL = "documentation"
"""A label a scratch project already has: `add-label` refuses to create a missing one, since inventing
one would hide a typo in a real caller."""
REFUSAL_MARKER = "a kind this adapter does not support"
STATUSES = ("backlog", "ready", "in-progress", "in-review", "done")

LEDGER_FIRST: dict[str, Any] = {
    "version": 1,
    "rigour": "quick",
    "phase": "INTAKE",
    "sign_off": "none",
    "comment_mode": "live",
    "layers": {},
    "brief": "Smoke-test brief with `code`, some_name and </details>. Safe to delete.",
    "style_contract": None,
    "record_extras": [],
    "decisions": [],
    "assumptions": [],
    "artifacts": [],
    "data": [],
    "checks": [],
    "head": None,
}

PLAN_HUMAN = "# Execution Plan v2\nSupersedes: v1\n\nTL;DR: smoke-test plan comment. Safe to delete."
"""The human half of a plan comment in the old form, which `post-comment` still takes without `record`.

A v2 with `Supersedes:` on the line directly under the heading, no blank line between them, because plans
posted in that form are on real boards and `plan_file` must go on reading them. What that buys is narrow
enough to be worth stating rather than overclaiming: a `version` of 2 read back proves the heading's
version number parses off this shape after a real store and read. It proves nothing about the human
half's own round trip — `plan_file` materialises the agent-facing half alone, so no assertion on this path
can reach the `Supersedes:` line at all."""

PLAN_AGENT_HALF = (
    "## For /sy:ship\n\n"
    "Edit sy_tools/server.py and see [the contract](https://example.invalid/a_b) "
    "before touching _AGENT_DETAIL_TAG.\n"
)
"""The agent-facing half `plan_file` has to recover. Deliberately carries un-backticked `_` and `[`.

An escape-free half would read back byte-identical and the recovery assertion would prove nothing about
the transformation that actually happens to a real plan."""

PLAN_AGENT_ESCAPED = (
    "## For /sy:ship\n\n"
    "Edit sy\\_tools/server.py and see [the contract](<https://example.invalid/a_b>) "
    "before touching \\_AGENT\\_DETAIL\\_TAG."
)
"""The same half as a rich-text tracker gives it back: un-backticked `_` escaped, the link target inside `<>`.

Written out by hand rather than computed by calling the converter this script has no access to anyway.
The live check accepts this OR the untransformed `PLAN_AGENT_HALF` (a Markdown-passthrough tracker),
since this file names no tracker and cannot know upfront which applies — it reports which shape matched
instead of assuming one. That means a rich-text tracker whose escaping regressed to a no-op would read
as a legitimate Markdown-passthrough tracker rather than as a broken transformation; the transformation
itself stays pinned only by the offline converter tests in `sy_tools/tests/tracker/test_jira.py`."""

VERB_TOOLS: dict[str, str] = {
    "validate_config": "validate_config",
    "preflight": "preflight",
    "create-issue": "create-issue",
    "create-child": "create-issue",
    "get-issue": "get-issue",
    "update-issue": "update-issue",
    "add-line": "add-line",
    "find-issues": "find-issues",
    "set-status": "set-status",
    "assign": "assign",
    "link-parent": "link-parent",
    "add-dependency": "add-dependency",
    "remove-dependency": "remove-dependency",
    "add-link": "add-link",
    "add-label": "add-label",
    "post-comment": "post-comment",
    "post-log": "post-log",
    "link-pr": "post-comment",
    "attach-artifact": "attach-artifact",
    "type-convert": "type-convert",
    "attachment-download": "attachment-download",
    "attachment-update": "attachment-update",
}
"""Canonical verb -> the tool that serves it. Two verbs share a tool with another by contract."""

REQUIRED_TOOLS = frozenset(VERB_TOOLS.values())

NON_VERB_SMOKED_TOOLS = frozenset({"plan_file", "report-ledger"})
"""Tools this scenario drives live that serve no canonical verb, so `VERB_TOOLS` cannot name them.

Kept out of `REQUIRED_TOOLS`, whose length is the count of unique verb-serving tools: unioning one in
would corrupt that figure and the self-test that pins it. It is unioned in only where the question is
"is this tool present, and is it accounted for".

`plan_file` is here rather than in `UNEXERCISED_TOOLS` because its whole contract is what a plan comment
looks like after a real tracker's rich-text round trip, which no fixture can stand in for. Its live call
does write a file — but under the *throwaway issue's* own scratch directory, keyed by an issue this run
created, so it touches nothing of the operator's the way a live `scratch_dir`, `memory_add` or
`get_config` `reload` call would. `report-ledger` is here for the same reason: it reads its own last comment back."""

UNEXERCISED_TOOLS = frozenset(
    {
        "check_env",
        "record_check",
        "share_context",
        "context_file",
        "colab_start",
        "plan_data",
        "trail",
        "get_config",
        "agent_model",
        "scratch_dir",
        "usage_summarize",
        "worker_handbacks",
        "accounts",
        "worker_launch",
        "worker_result",
        "worker_setup",
        "memory_add",
        "memory_search",
        "memory_list",
        "memory_refute",
        "memory_remove",
        "report_problem",
        "ship_state_update",
        "ship_gate_round",
        "ship_phase",
        "run_state",
        "ticket_session",
        "review_bundle",
        "rulings_file",
        "pr_comment",
        "retro_gather",
        "retro_facets",
        "retro_record",
        "retro_collate",
        "retro_fold_tags",
        "retro_analyze",
        "retro_own_skills",
        "retro_report",
        "retro_package",
    }
)
"""Tools the server registers that this scenario deliberately does not call.

Named rather than implied so the self-test can compare the two sets exactly: a tool the server gains
and nobody smokes has to be an explicit decision, not an omission that passes. None is a contract verb
and none but `share_context` and `context_file`, which need a run's own state, `plan_data`, which needs an Epic
with a plan saved from its file, and `trail` and `colab_start`, which need a ticket with records, reaches the tracker
(`record_check` asks it only when it is given an `issue`) — a live call would mutate the server's own config, or the
operator's real memory root, or read whatever session happens to be running, or write the repository's scratch
directory, or post on a real pull request — so `sy_tools/tests/` covers them against fixtures (`test_config.py`,
`test_usage.py`, `test_memory.py`, `test_retro.py`, `test_rulings.py`, `tests/pr/`, `tests/tracker/`) instead."""

SERVER_SOURCE = PLUGIN_ROOT / "sy_tools" / "server.py"
TOOL_REGISTRATION = re.compile(r"""@tool\(["']([^"']+)["'], writes=""")


def _server_params() -> dict[str, Any]:
    """How to launch the real server: the way `.mcp.json` launches it, through the plugin's pixi launcher."""
    return {
        "command": "bash",
        "args": [str(PLUGIN_ROOT / "scripts" / "plugin_pixi.sh"), "run", "sy-server"],
        # The whole environment, since which variable holds the tracker credential is the adapter's
        # business: with `env` omitted, `stdio_client` forwards only `DEFAULT_INHERITED_ENV_VARS`.
        "env": dict(os.environ),
    }


def _registered_tools() -> frozenset[str]:
    """Every tool name the shipped server registers, read out of its source.

    Read, not imported: `scripts/validate.py` runs this self-test on a bare interpreter, where importing
    the server would die on the SDK it is built on. Every registration is a literal `@tool(name, writes=...)`,
    so the source is an exact index of them.
    """
    return frozenset(TOOL_REGISTRATION.findall(SERVER_SOURCE.read_text(encoding="utf-8")))


def _issue_id(payload: dict[str, Any] | None) -> str:
    """The opaque issue id out of a create or get payload; empty when the call failed."""
    return str((payload or {}).get("id") or "")


class Smoke:
    """One live run: drives verbs through a connected client and tallies a pass/fail line each."""

    def __init__(self, client: mcp.Client) -> None:
        self.client = client
        self.available: set[str] = set()
        self.created: list[str] = []
        self.failures: list[str] = []
        self.refused: list[str] = []
        self.passed = 0

    async def discover(self) -> None:
        """List the server's tools and report up front any the scenario needs and cannot find."""
        listed = await self.client.list_tools()
        self.available = {tool.name for tool in listed.tools}
        missing = sorted((REQUIRED_TOOLS | NON_VERB_SMOKED_TOOLS) - self.available)
        print(f"==> server exposes {len(self.available)} tools")
        if missing:
            print(f"==> MISSING: {', '.join(missing)} — every verb needing one of these FAILs below")

    async def call(self, verb: str, args: dict[str, Any]) -> dict[str, Any] | None:
        """Invoke the tool serving `verb`, print its own error text on failure, return its payload."""
        return await self.call_tool(verb, VERB_TOOLS[verb], args)

    async def call_tool(self, label: str, tool: str, args: dict[str, Any]) -> dict[str, Any] | None:
        """Invoke `tool` and tally it under `label`; the path a non-verb tool is smoked through.

        Split out of `call` rather than adding `plan_file` to `VERB_TOOLS`: that map's values are what
        `REQUIRED_TOOLS` and its pinned count are derived from, so a non-verb tool in it would report as
        another verb-serving tool.
        """
        if tool not in self.available:
            self._fail(label, f"the server exposes no tool named {tool!r}")
            return None
        result = await self.client.call_tool(tool, args)
        text = "".join(getattr(block, "text", "") for block in result.content)
        if result.is_error:
            self._fail(label, text or "the tool failed and said nothing")
            return None
        try:
            payload = json.loads(text) if text.strip() else {}
        except json.JSONDecodeError:
            self._fail(label, f"the tool returned a non-JSON success result: {text[:200]}")
            return None
        self._pass(label, tool)
        return payload if isinstance(payload, dict) else {}

    def check(self, verb: str, ok: bool, detail: str) -> None:
        """Record a read-back assertion about a verb whose call already succeeded."""
        if ok:
            self._pass(verb, "read-back")
        else:
            self._fail(verb, detail)

    async def scenario(self, run_tag: str, tmp: Path) -> None:
        """Create an Epic and three child Tasks, then exercise every canonical verb against them."""
        config = await self.call("validate_config", {})
        print(f"==> tracker: {(config or {}).get('tracker', 'unresolved')} valid={(config or {}).get('valid')}")
        # `force`: a cached success from an earlier run proves nothing about this one.
        await self.call("preflight", {"force": True})

        epic = _issue_id(
            await self.call(
                "create-issue",
                {
                    "issue_type": "epic",
                    "title": f"[{run_tag}] epic",
                    "body": f"# {run_tag}\n\nSmoke-test roadmap epic. Safe to delete.\n",
                },
            )
        )
        if not epic:
            self.failures.append("create-issue: no epic to hang the rest of the scenario on")
            return
        self.created.append(epic)

        await self.call("get-issue", {"issue": epic})
        await self.call("update-issue", {"issue": epic, "body": f"# {run_tag}\n\nUpdated roadmap body.\n"})
        # The title keeps the run tag, which `find-issues` looks for below.
        await self.call("update-issue", {"issue": epic, "title": f"[{run_tag}] renamed epic"})
        read = await self.call("get-issue", {"issue": epic}) or {}
        self.check(
            "update-issue",
            "renamed" in str(read.get("title")) and "Updated roadmap body." in str(read.get("body")),
            f"{epic} does not read back with its new title and its earlier body",
        )
        line = {"issue": epic, "line": "Epic: <https://example.invalid/epic/1>"}
        for expected in (True, False):
            added = await self.call("add-line", line)
            created = (added or {}).get("created")
            self.check("add-line", created is expected, f"created is {created!r} on a call that should give {expected}")

        found = await self.call("find-issues", {"issue_type": "epic", "text": run_tag, "limit": 20})
        if found is not None:
            ids = [str(entry.get("id")) for entry in found.get("issues", [])]
            self.check("find-issues", epic in ids, f"epic {epic} absent from {len(ids)} matching epics")

        # One of the three is created unparented: `link-parent` re-parents, so aiming it at the parent an
        # issue already has exercises nothing and a tracker may refuse it as a duplicate relation.
        tasks: list[str] = []
        for n in (1, 2, 3):
            task = _issue_id(
                await self.call(
                    "create-child" if n < 3 else "create-issue",
                    {
                        "issue_type": "task",
                        "title": f"[{run_tag}] task {n}",
                        "body": f"# {run_tag} task {n}\n\nChild task. Safe to delete.\n",
                        **({"parent": epic} if n < 3 else {}),
                    },
                )
            )
            if task:
                tasks.append(task)
                self.created.append(task)
        if len(tasks) != 3:
            self.failures.append(f"create-child: produced {len(tasks)} of 3 children")
            return
        first, second, third = tasks

        if await self.call("link-parent", {"issue": third, "parent": epic}) is not None:
            read = await self.call("get-issue", {"issue": third})
            self.check(
                "link-parent",
                read is not None and bool(read.get("parent")),
                f"{third} reads back with no parent after being re-parented under {epic}",
            )

        dependency = await self.call("add-dependency", {"issue": second, "blocked_by": first})
        if dependency is not None:
            self.check(
                "add-dependency",
                # Write and read-back share the adapter's own coordinate system, so this proves the
                # link was recorded, never that its direction is right.
                bool(dependency.get("verified")),
                f"the tracker did not confirm that {second} is blocked by {first}",
            )

        for expected in (True, False):
            gone = await self.call("remove-dependency", {"issue": second, "blocked_by": first})
            removed = (gone or {}).get("removed")
            self.check("remove-dependency", removed is expected, f"removed is {removed!r}, expected {expected}")

        await self._add_link(second, first)

        await self.call("add-label", {"issue": first, "label": SMOKE_LABEL})
        await self.call("assign", {"issue": first, "assignee": "@me"})
        for status in STATUSES:
            await self.call("set-status", {"issue": first, "status": status})
        await self.call("type-convert", {"issue": third, "issue_type": "bug"})

        await self._attachments(run_tag, tmp, first)

        await self.call(
            "post-comment",
            {
                "issue": first,
                "human": f"TL;DR: smoke run {run_tag} drove the verb set.",
                "agent_detail": f"Run tag {run_tag}; issues {epic}, {first}.",
            },
        )
        # A real `shipyard.ship_metrics.v1` record, not a stand-in: `post-log` schema-validates any
        # payload claiming that id, so an approximate one exercises the rejection path rather than the verb.
        await self.call(
            "post-log",
            {
                "issue": first,
                "title": "Claude Code ship metrics",
                "payload": {"schema": "shipyard.ship_metrics.v1", "task": first, "pr_url": PR_PLACEHOLDER},
            },
        )
        await self.call(
            "link-pr",
            {
                "issue": epic,
                "human": f"A delivery PR now exists for {run_tag}.",
                "agent_detail": PR_PLACEHOLDER,
            },
        )

        await self._plan_file(second)
        await self._report_ledger(third)

    async def _report_ledger(self, issue: str) -> None:
        """Post two ledger entries; the second names one field, so it needs the first one's snapshot read back."""
        for human, fields in (("Smoke-test brief.", LEDGER_FIRST), ("Smoke-test plan.", {"phase": "PLAN"})):
            args = {"issue": issue, "human": human, "fields": fields}
            posted = await self.call_tool("report-ledger", "report-ledger", args)
            if posted is None:
                return
            recorded = (posted.get("version"), posted.get("phase"))
            self.check("report-ledger", recorded == (1, fields["phase"]), f"recorded {recorded}")

    async def _plan_file(self, issue: str) -> None:
        """Post a real two-part plan comment, then prove `plan_file` recovers its agent-facing half.

        The only place the round trip is actually proven. `sy_tools/tests/test_server.py` asserts the
        same equality against the converter called in-process, which is a fixture standing in for the
        tracker; this asserts it against the tracker, which is the thing whose fidelity is in question —
        a stored ADF document, a real REST read, and whatever normalisation the site does in between.
        Proves whichever of the two known transformations applies, and reports which one matched; it does
        not by itself distinguish a rich-text tracker's escaping regressing to a no-op from a genuine
        Markdown-passthrough tracker — see `PLAN_AGENT_ESCAPED`'s docstring.

        On a *fresh* issue with no other plan on it, so the highest-version selection lands on the comment
        this run just posted rather than on a plan some other run left behind.
        """
        posted = await self.call(
            "post-comment",
            {
                "issue": issue,
                "human": PLAN_HUMAN,
                "agent_detail": PLAN_AGENT_HALF,
            },
        )
        if posted is None:
            self.failures.append("plan_file: no plan comment to recover")
            return

        payload = await self.call_tool("plan_file", "plan_file", {"issue": issue})
        if payload is None:
            return
        self.check(
            "plan_file",
            bool(payload.get("comment_id")) and payload.get("version") == 2,
            f"the pin does not look right for the comment just posted: {payload} against {posted}",
        )
        self.check(
            "plan_file",
            "For /sy:ship" not in json.dumps(payload),
            f"plan text reached the tool result instead of staying on disk: {payload}",
        )
        landed = Path(str(payload.get("path", "")))
        recovered = landed.read_text(encoding="utf-8") if landed.is_file() else ""
        shape = (
            "escaped (rich-text tracker)"
            if recovered.rstrip().endswith(PLAN_AGENT_ESCAPED)
            else "verbatim (Markdown-passthrough tracker)"
            if recovered.rstrip().endswith(PLAN_AGENT_HALF.rstrip())
            else "neither"
        )
        print(f"==> plan_file escape shape: {shape}")
        self.check(
            "plan_file",
            shape != "neither",
            "the recovered half is not the posted half under either the rich-text escape transformation or "
            "Markdown-passthrough.\n"
            f"    expected the file to end with either: {PLAN_AGENT_ESCAPED!r}\n"
            f"    or (Markdown-passthrough tracker):    {PLAN_AGENT_HALF.rstrip()!r}\n"
            f"    file at {landed} holds:               {recovered!r}",
        )
        self.check(
            "plan_file",
            "TL;DR" not in recovered,
            f"the human half leaked into the plan file: {recovered!r}",
        )

    async def _attachments(self, run_tag: str, tmp: Path, issue: str) -> None:
        """Attach an artifact, then round-trip it through download and update."""
        artifact = tmp / f"{run_tag}-report.txt"
        artifact.write_text(f"shipyard smoke report for {run_tag}\nno secrets here.\n", encoding="utf-8")
        attached = await self.call(
            "attach-artifact",
            {
                "issue": issue,
                "path": str(artifact),
            },
        )
        if attached is not None:
            self.check("attach-artifact", bool(attached.get("evidence")), f"no upload evidence: {attached}")

        # Compared by content: a download that wrote the wrong bytes once passed an existence check.
        sent = artifact.read_text(encoding="utf-8")
        roundtrip = tmp / "roundtrip.txt"
        await self.call(
            "attachment-download",
            {
                "issue": issue,
                "filename_or_id": artifact.name,
                "output_path": str(roundtrip),
            },
        )
        landed = roundtrip.read_text(encoding="utf-8") if roundtrip.is_file() else ""
        self.check(
            "attachment-download",
            landed.strip() == sent.strip(),
            f"what came back is not what was attached: sent {sent.strip()!r}, got {landed.strip()!r}",
        )

        revised = f"shipyard smoke report for {run_tag}\nrevised, still no secrets.\n"
        artifact.write_text(revised, encoding="utf-8")
        updated = await self.call(
            "attachment-update",
            {
                "issue": issue,
                "path": str(artifact),
            },
        )
        if updated is not None:
            replaced = await self._read_back(issue, artifact.name, tmp / "replaced.txt")
            self.check(
                "attachment-update",
                bool(updated.get("evidence")) and replaced is not None and replaced.strip() == revised.strip(),
                f"the replacement did not land: sent {revised.strip()!r}, the issue holds {replaced!r} ({updated})",
            )

    async def _read_back(self, issue: str, filename: str, destination: Path) -> str | None:
        """Download `filename` off `issue` without tallying a verb: None when the tracker refuses.

        Untallied deliberately: this is `attachment-update`'s own evidence, and routing it through `call`
        would double-count one download as two verbs exercised.
        """
        result = await self.client.call_tool(
            VERB_TOOLS["attachment-download"],
            {
                "issue": issue,
                "filename_or_id": filename,
                "output_path": str(destination),
            },
        )
        if result.is_error:
            return None
        return destination.read_text(encoding="utf-8") if destination.is_file() else ""

    async def tidy(self) -> None:
        """Move the issues this run created — and only those — to `done`."""
        print("\n==> cleanup: moving created issues to done")
        for issue in self.created:
            await self.call("set-status", {"issue": issue, "status": "done"})

    def report(self) -> int:
        """Print the summary and return the process exit code."""
        print("\n==> SUMMARY")
        print(f"  created: {', '.join(self.created) or '(nothing)'}")
        print(f"  verbs:   {self.passed} passed, {len(self.failures)} failed")
        for failure in self.failures:
            print(f"  FAIL {failure}")
        for refusal in self.refused:
            print(f"  refused: {refusal}")
        if not self.failures and not self.refused:
            print("All verbs exercised.")
        if os.environ.get(CLEANUP_ENV) != "1":
            print(f"  NOTE: created issues left in place. Re-run with {CLEANUP_ENV}=1 to move them to done;")
            print("        the canonical verb surface has no delete verb, so removal stays manual.")
        return 1 if self.failures else 0

    async def _add_link(self, issue: str, target: str) -> None:
        """Link `issue` relates `target`, read both ends, and re-add to prove nothing is written twice."""
        args = {"issue": issue, "target": target, "kind": "relates"}
        if "add-link" not in self.available:
            self._fail("add-link", "the server exposes no tool named 'add-link'")
            return
        # Not through `call`, which tallies an error as a FAIL: a tracker may refuse a kind by contract.
        result = await self.client.call_tool("add-link", args)
        text = "".join(getattr(block, "text", "") for block in result.content)
        if result.is_error:
            if REFUSAL_MARKER not in text:
                self._fail("add-link", text)
                return
            print("==> add-link path: refused")
            self.refused.append(f"add-link: {text}")
            return
        print("==> add-link path: created")
        self._pass("add-link", "add-link")
        self.check("add-link", bool(json.loads(text).get("verified")), f"the tracker did not confirm the link: {text}")
        counts: dict[str, int] = {}
        for end, other, direction in ((issue, target, "to"), (target, issue, "from")):
            read = await self.call("get-issue", {"issue": end})
            entries = [
                e
                for e in ((read or {}).get("links") or {}).get("relates", [])
                if e.get("issue") == other and e.get("direction") == direction
            ]
            counts[end] = len(entries)
            self.check("add-link", len(entries) == 1, f"{end} reads {len(entries)} relates links to {other}: {read}")
        again = await self.call("add-link", args)
        self.check(
            "add-link",
            again is not None and again.get("created") is False,
            f"re-adding the same link did not report created: false: {again}",
        )
        read = await self.call("get-issue", {"issue": issue})
        after = [e for e in ((read or {}).get("links") or {}).get("relates", []) if e.get("issue") == target]
        self.check("add-link", len(after) == counts[issue], f"the re-add changed the link count: {after}")

    def _pass(self, verb: str, detail: str) -> None:
        """Count and print one passing verb."""
        self.passed += 1
        print(f"PASS  {verb:<22} {detail}")

    def _fail(self, verb: str, detail: str) -> None:
        """Count and print one failing verb, carrying the failure's own text."""
        self.failures.append(f"{verb}: {detail}")
        print(f"FAIL  {verb:<22} {detail}")


async def run_live() -> int:
    """Connect to a freshly spawned server, run the scenario, optionally tidy, and report."""
    # Imported here, not at module scope: the SDK exists only inside this repo's pixi environment, while
    # `self-test` has to pass on the bare interpreter scripts/validate.py invokes it with.
    import mcp
    from mcp import StdioServerParameters, stdio_client

    run_tag = f"sy-smoke-{int(time.time())}-{os.getpid()}"
    with tempfile.TemporaryDirectory() as raw_tmp:
        async with mcp.Client(stdio_client(StdioServerParameters(**_server_params()))) as client:
            smoke = Smoke(client)
            print(f"==> run tag {run_tag}")
            await smoke.discover()
            await smoke.scenario(run_tag, Path(raw_tmp))
            if os.environ.get(CLEANUP_ENV) == "1":
                await smoke.tidy()
    return smoke.report()


def _self_test() -> None:
    """Offline structure check: the parser, and the verb-to-tool map the scenario calls through."""
    parser = _build_parser()
    assert parser.parse_args(["run"]).command == "run"
    assert parser.parse_args(["self-test"]).command == "self-test"

    params = _server_params()
    args = params["args"]
    assert args == [str(PLUGIN_ROOT / "scripts" / "plugin_pixi.sh"), "run", "sy-server"], args
    assert Path(args[0]).is_absolute(), "the launcher must be resolved from this file, never from cwd"
    assert params["env"] == dict(os.environ), "the server must inherit the credentials the caller holds"

    registered = _registered_tools()
    assert registered, f"no @tool registration was found in {SERVER_SOURCE}; the scan is broken"
    accounted = REQUIRED_TOOLS | NON_VERB_SMOKED_TOOLS | UNEXERCISED_TOOLS
    assert registered == accounted, (
        "the scenario and the server disagree about the tool surface. Only the scenario names: "
        f"{sorted(accounted - registered)}; only the server registers: {sorted(registered - accounted)}"
    )
    # Unique verb-serving tools, so `NON_VERB_SMOKED_TOOLS` is deliberately not folded in: a tool that
    # serves no verb is not another verb-serving one, and unioning it here would corrupt the figure.
    assert len(REQUIRED_TOOLS) == 20, sorted(REQUIRED_TOOLS)
    assert not (REQUIRED_TOOLS | UNEXERCISED_TOOLS) & NON_VERB_SMOKED_TOOLS, (
        "a non-verb smoked tool is also named as verb-serving or as unexercised; the three sets partition "
        f"the surface: {sorted((REQUIRED_TOOLS | UNEXERCISED_TOOLS) & NON_VERB_SMOKED_TOOLS)}"
    )
    assert all(tool and tool == tool.strip() for tool in REQUIRED_TOOLS), sorted(REQUIRED_TOOLS)
    assert VERB_TOOLS["create-child"] == VERB_TOOLS["create-issue"], "a child is the create-issue write"
    assert VERB_TOOLS["link-pr"] == VERB_TOOLS["post-comment"], "a PR link's durable half is a comment"
    for verb in ("post-log", "type-convert", "attachment-download", "attachment-update"):
        assert VERB_TOOLS[verb] == verb, f"{verb} has a tool of its own"

    smoke = Smoke(_RefusingClient(f"{REFUSAL_MARKER}: no relation"))
    smoke.available = {"add-link"}
    summary = io.StringIO()
    with contextlib.redirect_stdout(summary):
        asyncio.run(smoke._add_link("A-1", "A-2"))
        assert smoke.report() == 0, "a refusal is not a failure"
    assert smoke.passed == 0, "a refused add-link must not count as passed"
    assert "refused: add-link: " + REFUSAL_MARKER in summary.getvalue(), summary.getvalue()
    assert "All verbs exercised." not in summary.getvalue(), summary.getvalue()

    failing = Smoke(_RefusingClient("permission denied"))
    failing.available = {"add-link"}
    with contextlib.redirect_stdout(io.StringIO()):
        asyncio.run(failing._add_link("A-1", "A-2"))
        assert failing.report() == 1, "any error other than the unsupported-kind refusal is a failure"


class _RefusingClient:
    """A client stand-in whose every tool call returns the error a tracker refusing a link kind returns."""

    def __init__(self, text: str) -> None:
        self.text = text

    async def call_tool(self, name: str, args: dict[str, Any]) -> Any:
        return SimpleNamespace(is_error=True, content=[SimpleNamespace(text=self.text)])


def _build_parser() -> argparse.ArgumentParser:
    """The two-subcommand CLI: a live run, or an offline self-test."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("run", help=f"drive every canonical verb against the configured project ({OPT_IN_ENV}=1)")
    sub.add_parser("self-test", help="check this script's own structure offline")
    return parser


def main(argv: list[str] | None = None) -> int:
    """Dispatch the CLI, refusing a live run without the explicit opt-in."""
    args = _build_parser().parse_args(argv)
    if args.command == "self-test":
        _self_test()
        print("smoke_mcp self-test passed")
        return 0
    if os.environ.get(OPT_IN_ENV) != "1":
        raise SystemExit(
            f"smoke_mcp: refusing to run. This writes REAL issues, comments and attachments to the "
            f"configured project. Set {OPT_IN_ENV}=1 to confirm it is a scratch one."
        )
    return asyncio.run(run_live())


if __name__ == "__main__":
    raise SystemExit(main())
