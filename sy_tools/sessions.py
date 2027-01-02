"""Build one row per Claude Code session from local transcripts: the session table `/sy:retro` discovery reads.

Each row folds the session's subagent tree into the main transcript's row and keeps the raw link evidence
(branches, commit SHAs, PR URLs, issue keys) a later step joins to PR outcomes. Nothing here calls a remote host.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from itertools import pairwise
import json
import os
from pathlib import Path
import re
from typing import Any, NoReturn

from . import gate_stop, session_versions, ship_events
from .request_tokens import cache_tokens, context_tokens, own_usage
from .usage import Usage, price_key, summarize

ACTIVE_GAP = timedelta(minutes=15)
# Host-neutral: any `https://<host>/<owner>/<repo>/pull/<n>`, so an enterprise host links the same way.
PR_URL = re.compile(r"https://[\w.-]+/[\w.-]+/[\w.-]+/pull/\d+")
PR_CREATE = re.compile(r"\bpr create\b")
ISSUE_KEY = re.compile(r"[A-Z][A-Z0-9]+-\d+")
# `git commit` prints `[branch sha] subject`, or `[branch (root-commit) sha] subject` for a first commit.
COMMIT_BRACKET = re.compile(r"^\[[^\]\n]*?\b([0-9a-f]{7,40})\]", re.M)
# Claude Code writes this line above every skill it loads; an installed plugin's path holds its version.
INSTALLED_SKILL = re.compile(r"Base directory for this skill: \S*/sy/(\d+\.\d+\.\d+)/skills/")
LEADING_SHA = re.compile(r"^([0-9a-f]{7,40})(?:\s|$)", re.M)
WRAPPER = re.compile(r"<(local-command-[\w-]+|command-[\w-]+|system-reminder|task-notification)>.*?</\1>", re.S)
INTERRUPT = "[Request interrupted by user"
USER_DENIAL = "The user doesn't want to"
HOOK_BLOCK = "PreToolUse"
"""In the error text of every call a hook refused."""
AGENT_TOOLS = {"Agent", "Task"}
AGENT_CALL_COUNTS = ("calls", "errors", "hook_blocked")
RETURNING_WORKERS = {"sy:ship-build": "BUILD", "sy:ship-gate": "GATE"}
"""The ship workers whose every return goes through `ship_phase`, and their phase; a fresh START's never does."""
NOT_RECORDED = "not_recorded"
NO_SKILL = "none"
# Slash commands that run between skills rather than starting one; `clear` ends the current one.
HOUSEKEEPING = {"compact", "clear", "model", "effort", "config", "login", "mcp", "resume", "plain", "export", "list"}
IDLE_GAPS = {"gt_5m": timedelta(minutes=5), "gt_1h": timedelta(hours=1)}
# Below this, a shortfall in cache reads is a breakpoint moving within a turn, not a lost prefix.
CACHE_BREAK_MIN_TOKENS = 10_000
ERROR_CLASSES = (
    ("user_denied", (USER_DENIAL,)),
    ("hook_blocked", ("hook",)),
    ("edit_conflict", ("String to replace not found", "has not been read", "modified since read", "File has been")),
    ("not_found", ("does not exist", "No such file", "ENOENT", "not found")),
    ("bad_input", ("InputValidationError", "validation error", "Invalid input")),
    ("timeout", ("timed out", "Timeout", "timeout")),
    ("permission", ("permission", "not allowed", "denied", "Permission")),
    ("nonzero_exit", ("Exit code", "exit code")),
)
_ToolUses = dict[str, tuple[str, dict[str, Any]]]


def collect(roots: list[Path], since: datetime | None = None, until: datetime | None = None) -> list[dict[str, Any]]:
    """One row per main transcript `<root>/<project-dir>/<session-id>.jsonl` across `roots`, oldest first.

    A session whose last record is before `since`, or whose first is at or after `until`, is left out; its file
    mtime is checked before it is read. A session id under two roots keeps the first root's row, tagged
    `projects_root`. Transcripts are read in order of their first timestamp with one `Registry`, so a fork's
    records copied from an earlier chat count only in that chat; a parent the mtime check leaves out is still read
    into the registry when a later transcript starts with its first record. A transcript in a group whose parent
    cannot be told apart carries `fork_order_unresolved:<file>` in `usage.warnings`.
    """
    heads: dict[str, _Head] = {}
    for rank, root in enumerate(roots):
        for main in _main_transcripts(root):
            head = _head(main, root, rank)
            if main.stem not in heads or head.order < heads[main.stem].order:
                heads[main.stem] = head
    ordered, unordered = _parents_first(sorted(heads.values(), key=lambda h: (h.first_at, h.main.stem)))
    shared: set[str] = set()
    needed = [False] * len(ordered)
    for i in reversed(range(len(ordered))):
        if (uuid := ordered[i].first_uuid) is not None:
            needed[i] = uuid in shared
            shared.add(uuid)
    registry = Registry()
    rows = []
    for head, parent_of_later in zip(ordered, needed, strict=True):
        if since is not None and datetime.fromtimestamp(head.main.stat().st_mtime, UTC) < since:
            if parent_of_later:
                registry.own(head.main, record_uuids(head.main))
            continue
        row = session_row(head.main, registry)
        if row["ended_at"] is None or (since is not None and parse_ts(row["ended_at"]) < since):
            continue
        if until is not None and parse_ts(row["started_at"]) >= until:
            continue
        if head.main in unordered:
            row["usage"]["warnings"].append(f"fork_order_unresolved:{head.main.name}")
        rows.append({**row, "projects_root": str(head.root)})
    rows.sort(key=lambda r: r["started_at"])
    return rows


def session_row(main: Path, registry: Registry | None = None) -> dict[str, Any]:
    """The session-table row for one main transcript and the subagent tree under `<session-id>/`.

    `registry` holds the records earlier sessions own; a record another session owns is copied history and counts
    nowhere in this row, but the skill it leaves running is the row's `inherited_skill` (`None` when there is none).
    `None` reads the session on its own.
    `worker_returns` counts the outcomes `ship_phase` recorded; `not_recorded` counts the `/sy:ship` worker runs that
    have none, such as every run on a version that did not record it.
    `plugin_versions` lists each Shipyard version the session ran, in order, as `{at, version, sha, dirty, derived}`:
    `derived` ones were read off the installed plugin's path in the transcript, for the time before the session's
    first `session_versions` record. An empty list means unknown.
    `tool_calls` counts results by tool name, and `agent_calls` by the agent type that made the call as
    `{calls, errors, hook_blocked}`: `main` for the main transcript, `unknown` for a subagent with no recorded type.
    """
    scan = _Scan(registry=registry or Registry(), owner=str(main.resolve()))
    scan.read(main, is_main=True)
    session_dir = main.with_suffix("")
    for path in _tree_files(session_dir, ".jsonl"):
        scan.read(path, is_main=False)
    spawned: Counter[str] = Counter()
    max_depth = 0
    for meta_path in _tree_files(session_dir, ".meta.json"):
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        spawned[meta["agentType"]] += 1
        max_depth = max(max_depth, int(meta.get("spawnDepth") or 0))

    usage = summarize(
        main,
        phase="retro",
        task=None,
        agent_ledger=False,
        by_transcript=True,
        long_prompt=True,
        skip_requests=frozenset(scan.copied_requests),
    )
    by_model: dict[str, Counter[str]] = {}
    for item in usage["by_agent"]:
        tokens = by_model.setdefault(item["model"], Counter())
        tokens.update({k: item[k] for k in usage["totals"]})
    tokens_split = _token_split(main, usage["by_transcript"], scan)
    gate_rounds = _gate_dispatches(main, usage["by_transcript"], scan)

    versions, torn = _plugin_versions(main.stem, scan.derived_versions)
    stamps = sorted(scan.timestamps)
    active = sum((b - a for a, b in pairwise(stamps) if b - a < ACTIVE_GAP), timedelta())
    branches = sorted(scan.branches - {"HEAD", ""})
    created = sorted(scan.pr_created)
    return {
        "session_id": main.stem,
        "project_dir": main.parent.name,
        "plugin_versions": versions,
        "cwd": scan.cwd,
        "entrypoint": scan.entrypoint,
        "started_at": _iso(stamps[0]) if stamps else None,
        "ended_at": _iso(stamps[-1]) if stamps else None,
        "active_minutes": round(active.total_seconds() / 60, 1),
        "usage": {
            "totals": usage["totals"],
            "by_model": {m: dict(t) for m, t in sorted(by_model.items())},
            "warnings": usage["warnings"],
        },
        "tokens": tokens_split,
        "cache": scan.cache_profile(),
        "first_prompt": scan.first_prompt,
        "skills": {"slash": dict(scan.slash), "tool": dict(scan.skill_tool), "tool_nested": dict(scan.skill_nested)},
        "agents": {"dispatched": dict(scan.dispatched), "spawned": dict(spawned), "max_spawn_depth": max_depth},
        "interventions": {
            "user_turns": scan.user_turns,
            "interrupts": scan.interrupts,
            "ask_user_question": scan.asks,
            "ask_answers": scan.ask_answers,
            "permission_denials": scan.denials,
        },
        "tool_calls": dict(scan.tool_calls),
        "agent_calls": {a: {k: c[k] for k in AGENT_CALL_COUNTS} for a, c in sorted(scan.agent_calls.items())},
        "tool_errors": dict(scan.tool_errors),
        "tool_error_classes": dict(scan.error_classes),
        "by_skill": {k: dict(v) for k, v in scan.by_skill.items()},
        "compactions": scan.compactions,
        "gate_dispatches": gate_rounds,
        "worker_returns": scan.worker_returns(),
        "dispatch_bindings": [
            {"agent": a, "model": m or None, "effort": e or None, "count": n}
            for (a, m, e), n in sorted(scan.bindings.items())
        ],
        "links": {
            "branches": branches,
            "commits": sorted(scan.commits),
            "pr_urls_created": created,
            "pr_urls_mentioned": sorted(scan.pr_mentioned - scan.pr_created),
            "pr_urls_linked": sorted(scan.pr_linked),
            "issue_keys": sorted({key for b in branches for key in ISSUE_KEY.findall(b)}),
        },
        "warnings": scan.warnings + torn,
        "forked_from": Path(scan.copied_from[0]).stem if scan.copied_from else None,
        "copied_from_transcripts": scan.copied_from,
        "copied_records": scan.copied_records,
        "inherited_skill": None if scan.inherited == NO_SKILL else scan.inherited,
    }


def record_uuids(path: Path) -> frozenset[str]:
    """The `uuid` of every timestamped record in one transcript."""
    return frozenset(r["uuid"] for r in _Scan()._records(path) if r.get("uuid"))


def parse_ts(value: str) -> datetime:
    """A transcript `timestamp`, ISO 8601 with an offset or `Z`, as a UTC-aware datetime."""
    return datetime.fromisoformat(value).astimezone(UTC)


@dataclass
class Registry:
    """What sessions read so far have claimed: record `uuid` -> owning main transcript path, and tool-use ids."""

    records: dict[str, str] = field(default_factory=dict)
    tool_uses: set[str] = field(default_factory=set)
    results: set[str] = field(default_factory=set)

    def own(self, main: Path, uuids: Iterable[str]) -> None:
        """Claim every uuid in `uuids` no earlier session owns for the session whose main transcript is `main`."""
        owner = str(main.resolve())
        for uuid in uuids:
            self.records.setdefault(uuid, owner)


@dataclass
class _Scan:
    registry: Registry = field(default_factory=Registry)
    owner: str = ""
    timestamps: list[datetime] = field(default_factory=list)
    cwd: str | None = None
    entrypoint: str | None = None
    branches: set[str] = field(default_factory=set)
    slash: Counter[str] = field(default_factory=Counter)
    skill_tool: Counter[str] = field(default_factory=Counter)
    skill_nested: Counter[str] = field(default_factory=Counter)
    error_classes: Counter[str] = field(default_factory=Counter)
    by_skill: dict[str, Counter[str]] = field(default_factory=dict)
    skill: str = NO_SKILL
    inherited: str = NO_SKILL
    tool_skill: dict[str, str] = field(default_factory=dict)
    main_requests: dict[str, _MainRequest] = field(default_factory=dict)
    first_prompt: str | None = None
    dispatched: Counter[str] = field(default_factory=Counter)
    tool_calls: Counter[str] = field(default_factory=Counter)
    agent_calls: dict[str, Counter[str]] = field(default_factory=dict)
    tool_errors: Counter[str] = field(default_factory=Counter)
    user_turns: int = 0
    interrupts: int = 0
    asks: int = 0
    ask_answers: int = 0
    denials: int = 0
    compactions: int = 0
    commits: set[str] = field(default_factory=set)
    pr_created: set[str] = field(default_factory=set)
    pr_mentioned: set[str] = field(default_factory=set)
    pr_linked: set[str] = field(default_factory=set)
    warnings: int = 0
    gate_entries: dict[str, dict[Any, dict[str, Any]]] = field(default_factory=dict)
    copied_records: int = 0
    copied_requests: set[str] = field(default_factory=set)
    copied_from: list[str] = field(default_factory=list)
    bindings: Counter[tuple[str, str, str]] = field(default_factory=Counter)
    phase_returns: dict[str, Counter[str]] = field(default_factory=dict)
    derived_versions: list[dict[str, Any]] = field(default_factory=list)
    started: dict[str, str] = field(default_factory=dict)
    _path: str = ""
    _agent: str = "main"

    def read(self, path: Path, *, is_main: bool) -> None:
        # A tool result pairs with a tool use in its own transcript, so this id -> (tool, input) map is per read.
        tool_uses: _ToolUses = {}
        self._path = str(path.resolve())
        self._agent = "main" if is_main else _agent_type(path)
        for record in self._records(path):
            if uuid := record.get("uuid"):
                if (owner := self.registry.records.get(uuid)) is not None:
                    if owner != self.owner:
                        self._copied(record, owner, is_main=is_main)
                        if is_main:
                            self._replay_skill(record)
                            self.inherited = self.skill
                    continue
                self.registry.records[uuid] = self.owner
            self.started.setdefault(self._path, record["timestamp"])
            if is_main:
                self.timestamps.append(parse_ts(record["timestamp"]))
                self.cwd = self.cwd or record.get("cwd")
                self.entrypoint = self.entrypoint or record.get("entrypoint")
            if record.get("gitBranch"):
                self.branches.add(record["gitBranch"])
            kind = record["type"]
            if kind == "pr-link":
                self.pr_linked.add(record["prUrl"])
            elif kind == "assistant":
                message = record["message"]
                if is_main and isinstance(message.get("usage"), dict):
                    key = str(message.get("id") or record.get("requestId") or record.get("uuid"))
                    request = self.main_requests.setdefault(
                        key,
                        _MainRequest(
                            parse_ts(record["timestamp"]), str(message.get("model")), message["usage"], self.skill
                        ),
                    )
                    request.output = max(request.output, _int(message["usage"].get("output_tokens")))
                self._assistant(message["content"], tool_uses, is_main=is_main)
            elif kind == "user":
                self._user(record, tool_uses, is_main=is_main)

    def _copied(self, record: dict[str, Any], owner: str, *, is_main: bool) -> None:
        if owner not in self.copied_from:
            self.copied_from.append(owner)
        self.copied_records += int(is_main)
        message = record.get("message")
        if isinstance(message, dict) and isinstance(message.get("usage"), dict):
            key = message.get("id") or record.get("requestId") or record.get("request_id") or record.get("uuid")
            self.copied_requests.add(str(key))

    def _records(self, path: Path) -> Iterator[dict[str, Any]]:
        with path.open("rb") as fh:
            for raw in fh:
                if not raw.strip():
                    continue
                try:
                    record = json.loads(raw)
                except (json.JSONDecodeError, UnicodeDecodeError):
                    self.warnings += 1
                    continue
                if record.get("type") == "api-request-blob" or "timestamp" not in record:
                    continue
                yield record

    def _assistant(self, content: Any, tool_uses: _ToolUses, *, is_main: bool) -> None:
        for block in _blocks(content):
            if block.get("type") != "tool_use":
                continue
            name, tool_input = block["name"], block.get("input") or {}
            tool_uses[block["id"]] = (name, tool_input)
            if block["id"] in self.registry.tool_uses:
                continue
            self.registry.tool_uses.add(block["id"])
            if is_main:
                self.tool_skill[block["id"]] = self.skill
            self.pr_mentioned.update(url for s in _strings(tool_input) for url in PR_URL.findall(s))
            if name == "Skill" and tool_input.get("skill"):
                (self.skill_tool if is_main else self.skill_nested)[tool_input["skill"]] += 1
                if is_main:
                    self._switch_skill(tool_input["skill"])
            elif name in AGENT_TOOLS:
                agent = str(tool_input.get("subagent_type") or "general-purpose")
                self.bindings[(agent, str(tool_input.get("model") or ""), str(tool_input.get("effort") or ""))] += 1
                if is_main:
                    self.dispatched[agent] += 1
            elif name == "AskUserQuestion" and is_main:
                self.asks += 1
                self._tally("asks")

    def _user(self, record: dict[str, Any], tool_uses: _ToolUses, *, is_main: bool) -> None:
        content = record["message"]["content"]
        for block in _blocks(content):
            if block.get("type") == "tool_result":
                self._tool_result(block, tool_uses, is_main=is_main)
        if not is_main:
            return
        if record.get("isCompactSummary"):
            self.compactions += 1
            return
        text = _user_text(content)
        installed = INSTALLED_SKILL.match(text) if record.get("isMeta") else None
        if installed and [d["version"] for d in self.derived_versions[-1:]] != [installed[1]]:
            self.derived_versions.append({"at": record["timestamp"], "version": installed[1]})
        for name in _slash_names(text):
            self.slash[name] += 1
            self._switch_skill(name)
        if INTERRUPT in text:
            self.interrupts += 1
            self._tally("interrupts")
            return
        origin = record.get("origin")
        machine_origin = isinstance(origin, dict) and origin.get("kind") not in (None, "human")
        human = WRAPPER.sub("", text).strip()
        if not record.get("isMeta") and not machine_origin and human:
            self.user_turns += 1
            self._tally("user_turns")
            self.first_prompt = self.first_prompt or human[:300]

    def _switch_skill(self, name: str) -> None:
        if name == "clear":
            self.skill = NO_SKILL
        elif name not in HOUSEKEEPING:
            self.skill = name

    def _replay_skill(self, record: dict[str, Any]) -> None:
        # Copied history counts nowhere, but the skill it was running is the one the fork continues under.
        content = record.get("message", {}).get("content")
        if record["type"] == "assistant":
            for block in _blocks(content):
                if (
                    block.get("type") == "tool_use"
                    and block["name"] == "Skill"
                    and (block.get("input") or {}).get("skill")
                ):
                    self._switch_skill(block["input"]["skill"])
        elif record["type"] == "user" and not record.get("isCompactSummary"):
            for name in _slash_names(_user_text(content)):
                self._switch_skill(name)

    def _tool_result(self, block: dict[str, Any], tool_uses: _ToolUses, *, is_main: bool) -> None:
        if block["tool_use_id"] in self.registry.results:
            return
        self.registry.results.add(block["tool_use_id"])
        name, tool_input = tool_uses.get(block["tool_use_id"], ("unknown", {}))
        text = _result_text(block.get("content"))
        urls = set(PR_URL.findall(text))
        self.pr_mentioned.update(urls)
        self.tool_calls[name] += 1
        by_agent = self.agent_calls.setdefault(self._agent, Counter())
        by_agent["calls"] += 1
        if block.get("is_error"):
            by_agent["errors"] += 1
            by_agent["hook_blocked"] += HOOK_BLOCK in text
            self.tool_errors[name] += 1
            self.error_classes[_error_class(text)] += 1
            issued_under = self.tool_skill.get(block["tool_use_id"], self.skill)
            if is_main:
                self._tally("tool_errors", issued_under)
            if is_main and text.startswith(USER_DENIAL):
                self.denials += 1
                self._tally("permission_denials", issued_under)
        elif name == "AskUserQuestion" and is_main:
            self.ask_answers += 1
        elif name.endswith("ship_phase") and tool_input.get("action") == "return" and is_main:
            outcome = str(_result_field(text, "outcome") or NOT_RECORDED).replace("-", "_")
            self.phase_returns.setdefault(str(tool_input.get("phase")).strip().upper(), Counter())[outcome] += 1
        elif name.endswith("ship_gate_round") and tool_input.get("entry"):
            self._put_round(_gate_entry(tool_input["entry"], text))
        elif name.endswith("ship_gate_round") and (tool_input.get("findings") or tool_input.get("rulings")):
            number = _result_field(text, "rounds_total")
            rounds = self.gate_entries.setdefault(self._path, {})
            added = _recorded(text, tool_input.get("findings"))
            held = rounds.setdefault(number, {"round": number, "findings": [], **_answered(text)})
            held["findings"] += _labels(added)
        elif name.endswith("ship_state_update") and (legacy := _legacy_round(tool_input)):
            self._put_round(legacy)
        if name != "Bash":
            return
        command = str(tool_input.get("command", ""))
        if PR_CREATE.search(command) and not block.get("is_error"):
            self.pr_created.update(urls)
        if "git commit" in command and not block.get("is_error"):
            shas = COMMIT_BRACKET.findall(text)
            # `git commit -q && git log --oneline -1` prints no bracket; its first line-leading SHA is the commit.
            leading = LEADING_SHA.search(text)
            self.commits.update(shas or ([leading.group(1)] if leading else []))

    def _put_round(self, entry: dict[str, Any]) -> None:
        # A resent entry or a repeated legacy snapshot carries the same number, so it replaces rather than adds.
        rounds = self.gate_entries.setdefault(self._path, {})
        rounds[entry["round"] if entry["round"] is not None else ("unnumbered", len(rounds))] = entry

    def _tally(self, what: str, skill: str | None = None) -> None:
        self.by_skill.setdefault(skill or self.skill, Counter())[what] += 1

    def worker_returns(self) -> dict[str, int]:
        counts = sum(self.phase_returns.values(), Counter())
        for agent, phase in RETURNING_WORKERS.items():
            returned = self.phase_returns.get(phase, Counter()).total()
            counts[NOT_RECORDED] += max(self.dispatched[agent] - returned, 0)
        return dict(+counts)

    def cache_profile(self) -> dict[str, Any]:
        """Peak main-session context, the cache writes on the first main request after each idle gap, and cache breaks.

        `write_tokens` is per `price_key` and TTL (`5m`, `1h`); a write the API did not split by TTL counts as `5m`.
        A cache break is a main request at most 5 minutes after the last that reads at least `CACHE_BREAK_MIN_TOKENS`
        fewer cached tokens than that request held, and writes at least as many back: the prefix was invalidated, not
        shrunk by a compaction or clear. `breaks` counts them by cause (`model_switch` when the model changed, else
        `prefix_changed`) and keeps their write tokens per skill that was current.
        """
        requests = sorted(self.main_requests.values(), key=lambda r: r.at)
        peak = max((context_tokens(r.usage) for r in requests), default=0)
        idle: dict[str, Any] = {k: {"gaps": 0, "write_tokens": {}} for k in IDLE_GAPS}
        breaks: dict[str, Any] = {"count": 0, "causes": Counter(), "write_tokens": {}}
        for before, after in pairwise(requests):
            if after.at - before.at <= IDLE_GAPS["gt_5m"]:
                held = sum(cache_tokens(before.usage))
                read, written = cache_tokens(after.usage)
                lost = held - read
                if lost >= CACHE_BREAK_MIN_TOKENS and written >= lost:
                    breaks["count"] += 1
                    breaks["causes"]["model_switch" if after.model != before.model else "prefix_changed"] += 1
                    own = Usage()
                    own.add_mapping(own_usage(after.usage))
                    w1 = own.cache_write_1h_input_tokens
                    ttl = (
                        breaks["write_tokens"]
                        .setdefault(after.skill, {})
                        .setdefault(price_key(after.model, context_tokens(after.usage)), Counter())
                    )
                    ttl.update({"5m": max(written - w1, 0), "1h": w1})
            for key, gap in IDLE_GAPS.items():
                if after.at - before.at > gap:
                    idle[key]["gaps"] += 1
                    c = after.counts()
                    w1 = c["cache_write_1h_input_tokens"]
                    ttl = idle[key]["write_tokens"].setdefault(
                        price_key(after.model, context_tokens(after.usage)), Counter()
                    )
                    ttl.update({"5m": max(c["cache_creation_input_tokens"] - w1, 0), "1h": w1})
        return {
            "peak_context": peak,
            **{k: {**v, "write_tokens": {m: dict(t) for m, t in v["write_tokens"].items()}} for k, v in idle.items()},
            "breaks": {
                "count": breaks["count"],
                "causes": dict(breaks["causes"]),
                "write_tokens": {
                    skill: {m: dict(t) for m, t in models.items()} for skill, models in breaks["write_tokens"].items()
                },
            },
        }


def _plugin_versions(session_id: str, derived: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    recorded, torn = session_versions.recorded(session_id)
    first = parse_ts(recorded[0]["at"]) if recorded else None
    before = [d for d in derived if first is None or parse_ts(d["at"]) < first]
    return [
        *({"at": d["at"], "version": d["version"], "sha": None, "dirty": None, "derived": True} for d in before),
        *({**r, "derived": False} for r in recorded),
    ], torn


def _token_split(main: Path, by_transcript: dict[str, dict[str, dict[str, int]]], scan: _Scan) -> dict[str, Any]:
    """Tokens per model for the main transcript, for subagents, and by the skill and agent type each ran under.

    A subagent's tokens go to the skill that was current when the main session dispatched its root ancestor.
    """
    metas = _agent_metas(main)
    out: dict[str, Any] = {"main": {}, "subagents": {}, "by_skill": {}, "by_agent_type": {}}
    main_resolved = str(main.resolve())
    for path, models in by_transcript.items():
        if path == main_resolved:
            for request in scan.main_requests.values():
                model = price_key(request.model, context_tokens(request.usage))
                out["by_skill"].setdefault(request.skill, {}).setdefault(model, Counter()).update(request.counts())
            skill, agent_type, side = None, None, "main"
        else:
            agent_id = _agent_id(path)
            meta, seen = metas.get(agent_id) or {}, {agent_id}
            agent_type = meta.get("agentType") or "unknown"
            while meta.get("parentAgentId") in metas and meta["parentAgentId"] not in seen:
                seen.add(meta["parentAgentId"])
                meta = metas[meta["parentAgentId"]]
            skill, side = scan.tool_skill.get(meta.get("toolUseId") or "", NO_SKILL), "subagents"
        for model, counts in models.items():
            buckets = [out[side]]
            if agent_type:
                buckets.append(out["by_agent_type"].setdefault(agent_type, {}))
            if skill:
                buckets.append(out["by_skill"].setdefault(skill, {}))
            for bucket in buckets:
                bucket.setdefault(model, Counter()).update(counts)
    return {
        k: {name: {m: dict(c) for m, c in models.items()} for name, models in v.items()}
        if k.startswith("by_")
        else {m: dict(c) for m, c in v.items()}
        for k, v in out.items()
    }


def _gate_dispatches(
    main: Path, by_transcript: dict[str, dict[str, dict[str, int]]], scan: _Scan
) -> list[dict[str, Any]]:
    """Each `ship-gate` worker dispatch: the rounds it recorded, the distinct `REVIEWED_SHA`s its finished `sy:gate`
    verdicts covered, and the tokens of its whole agent tree, per model.

    One dispatch is one GATE round, and the tree holds the `sy:gate`, triage, hunt and fix agents it ran.
    """
    metas = _agent_metas(main)
    roots = {a for a in metas if _agent_named(metas, a) == "ship-gate"}
    out: dict[str, dict[str, Any]] = {
        a: {"agent_id": a, "started_at": None, "rounds": [], "verdicts": [], "tokens": {}} for a in roots
    }
    for path, models in by_transcript.items():
        agent_id = _agent_id(path)
        if (root := next((a for a in _lineage(metas, agent_id) if a in roots), None)) is None:
            continue
        if _agent_named(metas, agent_id) == "gate":
            fields = gate_stop.finished_verdict(gate_stop.brief_and_verdict(Path(path))[1])
            if fields and fields["REVIEWED_SHA"] not in out[root]["verdicts"]:
                out[root]["verdicts"].append(fields["REVIEWED_SHA"])
        for model, counts in models.items():
            bucket = out[root]["tokens"].setdefault(model, Counter())
            bucket.update(counts)
        if agent_id == root:
            rounds = scan.gate_entries.get(path, {}).values()
            out[root]["rounds"] = sorted(rounds, key=lambda r: (r["round"] is None, r["round"] or 0))
            out[root]["started_at"] = scan.started.get(path)
    ordered = sorted(out.values(), key=lambda d: (d["started_at"] or "", d["agent_id"]))
    return [{**d, "tokens": {m: dict(c) for m, c in d["tokens"].items()}} for d in ordered]


def gate_tokens(main: Path, reviewed_sha: str, after: str | None = None) -> dict[str, dict[str, int]] | None:
    """Token counts per `price_key` of every `sy:gate` run over `reviewed_sha` that the session of `main` dispatched
    outside a `/sy:ship`, each with its whole agent tree; None when there is none.

    A run counts when its brief names the commit as `REVIEWED_SHA`, finished or not, and when it started after the
    time `after`, if given. Raises ValueError or OSError where a part of a run cannot be read or placed, as the count
    would then be too low.
    """
    metas = _agent_metas(main)
    transcripts = {_agent_id(path): path for path in _tree_files(main.with_suffix(""), ".jsonl")}
    # Short enough not to reach past another full SHA on the same line.
    named = re.compile(rf"(?<![A-Z_])REVIEWED_SHA\b[^\n]{{1,40}}?\b{re.escape(reviewed_sha)}\b")
    runs: set[str] = set()
    for agent_id in metas:
        line = {_agent_named(metas, a) for a in _lineage(metas, agent_id)}
        if _agent_named(metas, agent_id) != "gate" or "ship-gate" in line:
            continue
        path = transcripts.get(agent_id)
        if path is None:
            raise ValueError(f"the transcript of the review agent {agent_id} is missing")
        if not named.search(gate_stop.brief_and_verdict(path)[0]):
            continue
        started = next((parse_ts(r["timestamp"]) for r in _Scan()._records(path)), None)
        if after is None or (started is not None and started > parse_ts(after)):
            runs.add(agent_id)
    if not runs:
        return None
    if gone := [a for a in metas if a not in transcripts and not runs.isdisjoint(_lineage(metas, a))]:
        raise ValueError(f"the transcript of the agent {gone[0]}, which the review dispatched, is missing")
    usage = summarize(main, phase="pr-review", task=None, agent_ledger=False, by_transcript=True, long_prompt=True)
    apart = {main.name}
    out: dict[str, Counter[str]] = {}
    for agent_id, path in transcripts.items():
        models = usage["by_transcript"].get(str(path.resolve()), {})
        line = list(_lineage(metas, agent_id))
        if runs.isdisjoint(line):
            if models and (not line or metas[line[-1]].get("parentAgentId")):
                raise ValueError(f"{path.name} has tokens, and which agent dispatched it is not recorded")
            apart.add(path.name)
            continue
        for model, counts in models.items():
            out.setdefault(model, Counter()).update(counts)
    # A warning names its file second. One without a file is a folder that could not be listed.
    lost = [
        w for w in usage["warnings"] if not w.startswith("output_unfinalized:") and w.split(":")[1].strip() not in apart
    ]
    if lost:
        raise ValueError(f"the transcripts of the review cannot be read in full: {'; '.join(lost[:3])}")
    return {model: dict(counts) for model, counts in out.items()} or None


def _agent_metas(main: Path) -> dict[str, dict[str, Any]]:
    """What the harness recorded beside each subagent transcript of the session, by agent id."""
    return {
        p.name.removesuffix(".meta.json").removeprefix("agent-"): json.loads(p.read_text(encoding="utf-8"))
        for p in _tree_files(main.with_suffix(""), ".meta.json")
    }


def _agent_id(transcript: str | Path) -> str:
    return Path(transcript).name.removesuffix(".jsonl").removeprefix("agent-")


def _agent_named(metas: dict[str, dict[str, Any]], agent_id: str) -> str:
    """The agent's type without its plugin's name; empty when it is not recorded."""
    return str(metas.get(agent_id, {}).get("agentType") or "").split(":")[-1]


def _lineage(metas: dict[str, dict[str, Any]], agent_id: str) -> Iterator[str]:
    """`agent_id`, then the agent that dispatched it, and so on up, as far as `metas` knows them."""
    seen: set[str] = set()
    while agent_id in metas and agent_id not in seen:
        yield agent_id
        seen.add(agent_id)
        agent_id = metas[agent_id].get("parentAgentId") or ""


def _legacy_round(tool_input: dict[str, Any]) -> dict[str, Any] | None:
    """The newest `gate_round_log` entry an older build wrote via `ship_state_update`, as `_gate_entry` reads one."""
    fields = tool_input.get("fields") or tool_input.get("updates") or tool_input.get("patch")
    if isinstance(fields, str):
        try:
            fields = json.loads(fields)
        except json.JSONDecodeError:
            return None
    log = fields.get("gate_round_log") if isinstance(fields, dict) else None
    if not isinstance(log, list) or not log or not isinstance(log[-1], dict):
        return None
    number = log[-1].get("round")
    return _gate_entry(log[-1], json.dumps({"rounds_total": number if isinstance(number, int) else len(log)}))


def _gate_entry(entry: Any, result: str) -> dict[str, Any]:
    """One recorded GATE round: the number the tool gave it, and the grading labels of each finding it then held."""
    if isinstance(entry, str):
        try:
            entry = json.loads(entry)
        except json.JSONDecodeError:
            entry = {}
    sent = entry if isinstance(entry, dict) else {}
    findings = _labels(_recorded(result, sent.get("findings")))
    # Such an answer lists the whole round, late findings too.
    whole = {"whole": True} if (answered := _answered(result)) else {}
    return {"round": _result_field(result, "rounds_total"), "findings": findings, **answered, **whole}


def _answered(result: str) -> dict[str, Any]:
    """The state file and commit of a round whose answer says what was recorded, to tell one run's rounds from
    another's."""
    if not isinstance(_result_field(result, "recorded"), list):
        return {}
    return {"state": _result_field(result, "path"), "commit": _result_field(result, "reviewed_sha")}


def _recorded(result: str, sent: Any) -> Any:
    """The findings that the answer says were recorded, even when none; those `sent` when it does not say."""
    recorded = _result_field(result, "recorded")
    return recorded if isinstance(recorded, list) else sent


def _result_field(result: str, key: str) -> Any:
    try:
        return json.loads(result).get(key)
    except (json.JSONDecodeError, AttributeError):
        return None


def _labels(findings: Any) -> list[dict[str, Any]]:
    """Each finding's labels in the round log's words, whichever a caller sent."""
    keep = ("disposition", "impact", "source", "kind")
    held = [ship_events.as_logged(f) for f in findings if isinstance(f, dict)] if isinstance(findings, list) else []
    return [{k: f.get(k) for k in keep} for f in held]


@dataclass(frozen=True)
class _Head:
    main: Path
    root: Path
    order: tuple[int, datetime, str]
    first_uuid: str | None

    @property
    def first_at(self) -> datetime:
        return self.order[1]


def _head(main: Path, root: Path, rank: int) -> _Head:
    """The first timestamp in file order and the first record `uuid`: a fork's copied records keep older times."""
    first_at: datetime | None = None
    first_uuid: str | None = None
    for record in _Scan()._records(main):
        first_at = first_at or parse_ts(record["timestamp"])
        if first_uuid := record.get("uuid"):
            break
    order = (rank, first_at or datetime.min.replace(tzinfo=UTC), str(main))
    return _Head(main, root, order, first_uuid)


def _parents_first(ordered: list[_Head]) -> tuple[list[_Head], set[Path]]:
    """Within transcripts sharing a first record `uuid`, the parent first; and the transcripts left unordered.

    The parent is the one whose `uuid`s the others contain, else the one whose first `uuid`-less record is earliest:
    a fork writes that record fresh. A transcript without one ranks first, as a fork always writes one. A tie keeps
    first-timestamp order and its transcripts are returned as unordered.
    """
    slots: dict[str, list[int]] = {}
    for i, head in enumerate(ordered):
        if head.first_uuid is not None:
            slots.setdefault(head.first_uuid, []).append(i)
    result = list(ordered)
    unordered: set[Path] = set()
    for indexes in slots.values():
        if len(indexes) < 2:
            continue
        members = [ordered[i] for i in indexes]
        uuids = {h.main: record_uuids(h.main) for h in members}
        ranks = {h.main: _parent_rank(h, members, uuids) for h in members}
        tied = Counter(ranks.values())
        unordered |= {main for main, rank in ranks.items() if tied[rank] > 1}
        for i, head in zip(indexes, sorted(members, key=lambda h: ranks[h.main]), strict=True):
            result[i] = head
    return result, unordered


def _parent_rank(head: _Head, members: list[_Head], uuids: dict[Path, frozenset[str]]) -> tuple[int, datetime]:
    held = sum(uuids[o.main] <= uuids[head.main] for o in members if o is not head)
    uuidless = (parse_ts(r["timestamp"]) for r in _Scan()._records(head.main) if not r.get("uuid"))
    return held, next(uuidless, datetime.min.replace(tzinfo=UTC))


@dataclass
class _MainRequest:
    at: datetime
    model: str
    usage: dict[str, Any]
    skill: str
    output: int = 0

    def counts(self) -> dict[str, int]:
        item = Usage()
        item.add_mapping(self.usage)
        item.output_tokens = self.output
        return item.as_dict()


def _int(value: Any) -> int:
    return value if isinstance(value, int) and value > 0 else 0


def _agent_type(transcript: Path) -> str:
    meta = transcript.with_suffix(".meta.json")
    recorded = json.loads(meta.read_text(encoding="utf-8")) if meta.is_file() else {}
    return str(recorded.get("agentType") or "unknown")


def _error_class(text: str) -> str:
    return next((name for name, needles in ERROR_CLASSES if any(n in text for n in needles)), "other")


def _blocks(content: Any) -> Iterable[dict[str, Any]]:
    if isinstance(content, list):
        yield from (block for block in content if isinstance(block, dict))


def _user_text(content: Any) -> str:
    texts = [content] if isinstance(content, str) else []
    return "\n".join(texts + [b["text"] for b in _blocks(content) if b.get("type") == "text"])


def _slash_names(text: str) -> list[str]:
    return [n.lstrip("/") for n in re.findall(r"<command-name>([^<]*)</command-name>", text)]


def _result_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    return "\n".join(block.get("text", "") for block in _blocks(content))


def _strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


def _tree_files(root: Path, suffix: str) -> list[Path]:
    if not root.is_dir():
        return []
    return sorted(
        Path(d, n) for d, _, names in os.walk(root, onerror=_raise_walk_error) for n in names if n.endswith(suffix)
    )


def _main_transcripts(projects_root: Path) -> list[Path]:
    # `Path.glob` swallows scandir errors, which would drop an unreadable project's sessions without a word.
    dirs = [d for d in projects_root.iterdir() if d.is_dir()]
    return sorted(f for d in dirs for f in d.iterdir() if f.name.endswith(".jsonl") and f.is_file())


def _raise_walk_error(error: OSError) -> NoReturn:
    raise error


def _iso(value: datetime) -> str:
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")
