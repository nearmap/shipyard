#!/usr/bin/env python3
"""Aggregate Claude Code token usage across a session and all subagent transcripts.

The parser is deliberately tolerant of transcript schema additions. It counts API usage blocks
attached to assistant messages, aggregates every copy of one message/request id into one request, and
scans the main transcript plus the documented nested subagent transcript tree.

`summarize()` and `handbacks()` are the surfaces the `sy` MCP server exposes as the
`usage_summarize` and `worker_handbacks` tools; `summarize`'s output is compact
JSON suitable for a standalone tracker comment. The one command is the hook:

  PYTHONPATH="${CLAUDE_PLUGIN_ROOT}" python -P -m sy_tools.usage hook
      Read Claude Code hook JSON from stdin and record agent-id/type/transcript mapping.
"""

from __future__ import annotations

# A hook runs this on bare `python`, so the import graph stays stdlib-only and reaches nothing the MCP
# server needs; the dependency runs one way, `server.py` imports this and never the reverse.
import argparse
from collections import defaultdict
from collections.abc import Iterable, Mapping
import contextlib
from dataclasses import dataclass, field, replace
import hashlib
import json
import os
from pathlib import Path
import sys
from typing import Any

LEDGER_ROOT = Path.home() / ".claude" / "shipyard" / "usage-agent-map"
TOKEN_KEYS = (
    "input_tokens",
    "output_tokens",
    "cache_read_input_tokens",
    "cache_creation_input_tokens",
    "cache_write_5m_input_tokens",
    "cache_write_1h_input_tokens",
    "output_tokens_estimated",
    "output_unfinalized_requests",
)
# OLS fit on finalized subagent requests: output ~ signature bytes, visible chars, intercept.
OUTPUT_ESTIMATE = (0.2739, 0.3321, -0.81)
LONG_PROMPT_TOKENS = {"claude-haiku-5-5": 100_000}


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_input_tokens: int = 0
    cache_creation_input_tokens: int = 0
    cache_write_5m_input_tokens: int = 0
    cache_write_1h_input_tokens: int = 0
    output_tokens_estimated: int = 0
    output_unfinalized_requests: int = 0

    def add_mapping(self, usage: dict[str, Any]) -> None:
        # Both cache_*_input_tokens and cache_*_tokens spellings occur across surfaces; accept either.
        self.input_tokens += _nonnegative_int(usage.get("input_tokens", 0))
        self.output_tokens += _nonnegative_int(usage.get("output_tokens", 0))
        self.cache_read_input_tokens += _nonnegative_int(
            usage.get("cache_read_input_tokens", usage.get("cache_read_tokens", 0))
        )
        self.cache_creation_input_tokens += _nonnegative_int(
            usage.get("cache_creation_input_tokens", usage.get("cache_creation_tokens", 0))
        )
        # The TTL split prices a write: 1.25x input for 5 minutes, 2x for an hour. Older records lack it.
        ttl = usage.get("cache_creation")
        ttl = ttl if isinstance(ttl, dict) else {}
        self.cache_write_5m_input_tokens += _nonnegative_int(ttl.get("ephemeral_5m_input_tokens", 0))
        self.cache_write_1h_input_tokens += _nonnegative_int(ttl.get("ephemeral_1h_input_tokens", 0))

    def add(self, other: Usage) -> None:
        for key in TOKEN_KEYS:
            setattr(self, key, getattr(self, key) + getattr(other, key))

    def as_dict(self) -> dict[str, int]:
        return {key: getattr(self, key) for key in TOKEN_KEYS}


def context_tokens(usage: dict[str, Any]) -> int:
    """The tokens in one request's context window: input plus cache reads and cache writes.

    An advisor call sums every `usage.iterations` entry into the top-level usage, so the last `message` iteration is
    the request's own; without iterations the top level is.
    """
    own = own_usage(usage)
    return _nonnegative_int(own.get("input_tokens")) + sum(cache_tokens(usage))


def cache_tokens(usage: dict[str, Any]) -> tuple[int, int]:
    """One request's own cache reads and cache writes, read the way `context_tokens` reads them."""
    own = own_usage(usage)
    return (
        _nonnegative_int(own.get("cache_read_input_tokens", own.get("cache_read_tokens"))),
        _nonnegative_int(own.get("cache_creation_input_tokens", own.get("cache_creation_tokens"))),
    )


def own_usage(usage: dict[str, Any]) -> dict[str, Any]:
    """One request's own usage: the last `message` iteration of an advisor call, else the top level."""
    iterations = usage.get("iterations")
    messages = (
        [i for i in iterations if isinstance(i, dict) and i.get("type") == "message"]
        if isinstance(iterations, list)
        else []
    )
    return messages[-1] if messages else usage


def price_key(model: str, context: int) -> str:
    """The key one request's tokens are priced under: `long:<model>` when `context` exceeds the model's
    `LONG_PROMPT_TOKENS` threshold, else `model` unchanged."""
    threshold = LONG_PROMPT_TOKENS.get(model)
    return f"long:{model}" if threshold is not None and context > threshold else model


def _nonnegative_int(value: Any) -> int:
    try:
        result = int(value or 0)
    except (TypeError, ValueError):
        return 0
    return max(result, 0)


def _ledger_path(session_id: str) -> Path:
    safe = "".join(ch for ch in session_id if ch.isalnum() or ch in "-_")
    if not safe:
        raise ValueError("session_id has no safe characters")
    return LEDGER_ROOT / f"{safe}.jsonl"


def record_hook_event(payload: dict[str, Any]) -> None:
    session_id = str(payload.get("session_id") or "").strip()
    if not session_id:
        return
    keep = {
        key: payload.get(key)
        for key in (
            "hook_event_name",
            "session_id",
            "agent_id",
            "agent_type",
            "transcript_path",
            "agent_transcript_path",
        )
        if payload.get(key) is not None
    }
    if not keep.get("agent_id") and not keep.get("agent_type"):
        return
    path = _ledger_path(session_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(keep, separators=(",", ":"), sort_keys=True) + "\n"
    # O_APPEND keeps each small event write atomic on normal local filesystems.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        os.write(fd, line.encode("utf-8"))
    finally:
        os.close(fd)


def _iter_lines(path: Path, warnings: list[str]) -> Iterable[tuple[int, str]]:
    try:
        raw = path.read_bytes()
    except OSError as exc:
        warnings.append(f"read_error:{path.name}:{exc.__class__.__name__}")
        return
    # Decoded per line rather than by a text-mode reader, so one line of invalid UTF-8 is a warning
    # about that line instead of a UnicodeDecodeError out of the whole read. Shared by every caller that
    # walks a transcript line-by-line, so this is the one place that promise has to hold.
    for lineno, raw_line in enumerate(raw.splitlines(), 1):
        if not raw_line.strip():
            continue
        try:
            yield lineno, raw_line.decode("utf-8")
        except UnicodeDecodeError:
            warnings.append(f"decode_error:{path.name}:{lineno}")


def _iter_jsonl(path: Path, warnings: list[str]) -> Iterable[dict[str, Any]]:
    for lineno, line in _iter_lines(path, warnings):
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            warnings.append(f"malformed_json:{path.name}:{lineno}")
            continue
        if isinstance(value, dict):
            yield value


def claude_config_dir(environ: Mapping[str, str] = os.environ) -> Path:
    """Claude Code's config dir under `environ`: `$CLAUDE_CONFIG_DIR` when set and non-empty, else `~/.claude`."""
    return Path(environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude").expanduser()


def resolve_main_transcript(
    session_id: str | None, transcript: str | None, extra_config_dirs: tuple[Path, ...] = ()
) -> Path:
    """The one on-disk main transcript a session id or an explicit path names.

    A session id is looked up under the session's own config dir and each of `extra_config_dirs`.
    Takes one of the two. No match, or more than one, is an error naming what was found.
    """
    if session_id and transcript:
        raise ValueError("provide --session-id or --transcript, not both")
    if transcript:
        path = Path(transcript).expanduser().resolve()
        if not path.is_file():
            raise FileNotFoundError(f"transcript not found: {path}")
        return path
    if not session_id:
        raise ValueError("provide --session-id or --transcript")
    roots = [d / "projects" for d in (claude_config_dir(), *extra_config_dirs)]
    matches: list[Path] = []
    for root in roots:
        if root.exists():
            matches.extend(root.rglob(f"{session_id}.jsonl"))
    matches = sorted({p.resolve() for p in matches})
    if not matches:
        raise FileNotFoundError(f"no Claude transcript found for session {session_id}")
    # Both tools' whole output derives from this path, so a silent pick misreports another session.
    if len(matches) > 1:
        joined = "\n  ".join(str(p) for p in matches)
        raise RuntimeError(f"multiple transcripts found for session {session_id}:\n  {joined}")
    return matches[0]


def observed_effort_ceiling(
    order: tuple[str, ...], projects: Path | None = None, limit: int = 200
) -> tuple[str, str] | None:
    """The highest effort the runtime grants subagents, read off the newest decisive subagent run.

    Returns `(effort, evidence_path)`, or None when no run among the newest `limit` decides it. A run
    decides it when it ran below the effort its `meta.json` requested (the ceiling is what it ran at),
    or when it requested the top of `order` and ran there (no ceiling below the top). A run granted a
    lower request says nothing about the ceiling and is skipped.
    """
    root = projects or claude_config_dir() / "projects"
    if not root.is_dir():
        return None
    for meta_path in _newest_metas(root, limit):
        try:
            requested = json.loads(meta_path.read_text(encoding="utf-8")).get("effort")
        except (OSError, UnicodeDecodeError, json.JSONDecodeError, AttributeError):
            continue
        if requested not in order:
            continue
        observed = _first_observed_effort(meta_path.with_name(meta_path.name.removesuffix(".meta.json") + ".jsonl"))
        if observed not in order:
            continue
        if order.index(observed) < order.index(requested) or observed == requested == order[-1]:
            return observed, str(meta_path)
    return None


def _newest_metas(root: Path, limit: int) -> list[Path]:
    # Read directories newest first until one is older than the limit-th newest meta, not every one on a busy machine.
    found: list[tuple[float, Path]] = []
    for subagents in sorted(root.glob("*/*/subagents"), key=_mtime, reverse=True):
        if len(found) >= limit and _mtime(subagents) < found[limit - 1][0]:
            break
        found = sorted([*found, *((_mtime(m), m) for m in subagents.glob("*.meta.json"))], reverse=True)[:limit]
    return [meta for _, meta in found]


def _mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def _first_observed_effort(path: Path) -> str | None:
    with contextlib.suppress(OSError, UnicodeDecodeError), path.open("r", encoding="utf-8") as fh:
        for line in fh:
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(record, dict) and record.get("type") == "assistant":
                value = record.get("perTurnEffort") or record.get("effort")
                if isinstance(value, str) and value:
                    return value
    return None


def _session_id_from_path(main: Path) -> str:
    return main.stem


def _discover_transcripts(main: Path, warnings: list[str]) -> list[Path]:
    main = main.resolve()
    paths = [main]
    session_dir = main.with_suffix("")
    if session_dir.is_dir():
        paths.extend(_walk_jsonl(session_dir, warnings))
    # Older layouts put subagents beside the main file; that directory is project-level, so admit only
    # files whose records claim this session.
    sibling_subagents = main.parent / "subagents"
    if sibling_subagents.is_dir():
        paths.extend(p for p in _walk_jsonl(sibling_subagents, warnings) if _claims_session(p, main.stem, warnings))
    return sorted(set(paths), key=lambda p: (p != main, str(p)))


def _walk_jsonl(root: Path, warnings: list[str]) -> list[Path]:
    # `Path.rglob` swallows scandir errors, which turns an unreadable subagent tree into a clean zero.
    def note(error: OSError) -> None:
        warnings.append(f"{error.filename}: {error.strerror}")

    found: list[Path] = []
    for dirpath, _dirnames, filenames in os.walk(root, onerror=note):
        found.extend(Path(dirpath, name).resolve() for name in filenames if name.endswith(".jsonl"))
    return found


def _claims_session(path: Path, session_id: str, warnings: list[str]) -> bool:
    checked = 0
    try:
        with path.open("r", encoding="utf-8") as fh:
            for line in fh:
                if not line.strip():
                    continue
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(record, dict):
                    continue
                claimed = record.get("sessionId") or record.get("session_id")
                if claimed:
                    return str(claimed) == session_id
                checked += 1
                if checked >= 20:
                    break
    except OSError as exc:
        # Dropping the file is right (nothing here claims the session), but a silent drop is the clean
        # zero `_walk_jsonl`'s `onerror` exists to prevent.
        warnings.append(f"read_error:{path.name}:{exc.__class__.__name__}")
        return False
    # No record claims any session: keep the file rather than silently dropping usage.
    return True


def _load_agent_map(session_id: str) -> tuple[dict[Path, str], dict[str, str]]:
    by_path: dict[Path, str] = {}
    by_id: dict[str, str] = {}
    primary = _ledger_path(session_id)
    paths: list[Path] = [primary] if primary.is_file() else []
    # Some surfaces give an agent Stop hook a subagent-local session_id, so the whole (tiny) ledger
    # directory is a fallback — safe because the mapping is keyed on exact paths.
    if LEDGER_ROOT.is_dir():
        paths.extend(p for p in LEDGER_ROOT.glob("*.jsonl") if p != primary)
    warnings: list[str] = []
    for path in paths:
        for record in _iter_jsonl(path, warnings):
            agent_type = _normalize_agent_type(str(record.get("agent_type") or "").strip())
            agent_id = str(record.get("agent_id") or "").strip()
            if agent_type and agent_id:
                by_id[agent_id] = agent_type
            for key in ("agent_transcript_path", "transcript_path"):
                raw = record.get(key)
                if raw and agent_type:
                    with contextlib.suppress(OSError):
                        by_path[Path(str(raw)).expanduser().resolve()] = agent_type
    return by_path, by_id


def _record_identity(record: dict[str, Any], message: dict[str, Any], path: Path, line_no: int) -> str:
    for value in (
        message.get("id"),
        record.get("requestId"),
        record.get("request_id"),
        record.get("uuid"),
    ):
        if value:
            return str(value)
    return f"{path}:{line_no}"


@dataclass
class _Request:
    """Every transcript copy of one API request, folded together. The first file to carry it owns it."""

    path: Path
    model: str
    usage: Usage
    context: int
    finalized: bool = False
    signature_bytes: int = 0
    visible_chars: int = 0
    efforts: set[str] = field(default_factory=set)
    blocks: set[str] = field(default_factory=set)

    def add_copy(self, record: dict[str, Any], message: dict[str, Any]) -> None:
        self.usage.output_tokens = max(
            self.usage.output_tokens, _nonnegative_int(message["usage"].get("output_tokens", 0))
        )
        self.finalized = self.finalized or message.get("stop_reason") is not None
        self.efforts.update(
            value for value in (record.get("perTurnEffort"), record.get("effort")) if isinstance(value, str) and value
        )
        for block in _content_blocks(message.get("content")):
            key = hashlib.sha256(json.dumps(block, sort_keys=True).encode("utf-8")).hexdigest()
            if key in self.blocks:
                continue
            self.blocks.add(key)
            kind = block.get("type")
            if kind in ("thinking", "redacted_thinking"):
                self.signature_bytes += len(str(block.get("signature") or block.get("data") or ""))
            elif kind == "text":
                self.visible_chars += len(str(block.get("text") or ""))
            elif kind == "tool_use":
                self.visible_chars += len(json.dumps(block.get("input") or {}))

    def counted(self) -> Usage:
        """The request's usage: the largest recorded output, plus an estimate when no copy finalized."""
        item = replace(self.usage)
        if not self.finalized:
            signature, visible, intercept = OUTPUT_ESTIMATE
            item.output_tokens_estimated = max(
                round(signature * self.signature_bytes + visible * self.visible_chars + intercept), 0
            )
            item.output_unfinalized_requests = 1
        return item


def _extract_file_usage(
    path: Path,
    *,
    requests: dict[str, _Request],
    warnings: list[str],
    skip_requests: frozenset[str] = frozenset(),
) -> tuple[str | None, str | None]:
    inferred_agent_type: str | None = None
    inferred_agent_id: str | None = None

    for line_no, line in _iter_lines(path, warnings):
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            warnings.append(f"malformed_json:{path.name}:{line_no}")
            continue
        if not isinstance(record, dict):
            continue
        inferred_agent_type = inferred_agent_type or _first_string(record, "agent_type", "agentType")
        inferred_agent_id = inferred_agent_id or _first_string(record, "agent_id", "agentId")
        message = record.get("message")
        if not isinstance(message, dict):
            continue
        usage = message.get("usage")
        if not isinstance(usage, dict):
            continue
        identity = _record_identity(record, message, path, line_no)
        if identity in skip_requests:
            continue
        request = requests.get(identity)
        if request is None:
            # Input and cache classes are final on every copy, so the first one carries them.
            first = Usage()
            first.add_mapping(usage)
            model = str(message.get("model") or record.get("model") or "unknown")
            request = requests[identity] = _Request(path=path, model=model, usage=first, context=context_tokens(usage))
        request.add_copy(record, message)
    return inferred_agent_type, inferred_agent_id


def _first_string(record: dict[str, Any], *keys: str) -> str | None:
    for key in keys:
        value = record.get(key)
        if isinstance(value, str) and value:
            return value
    return None


def _normalize_agent_type(agent_type: str | None) -> str | None:
    if not agent_type:
        return agent_type
    # Plugin-namespaced agent types arrive as "<plugin>:<name>" (e.g. sy:gate), but accounting and
    # `require_agent` name agents bare, so strip the namespace before grouping.
    return agent_type.split(":")[-1]


def _sidecar_agent_type(path: Path, warnings: list[str]) -> str | None:
    """The `agentType` the harness records beside a transcript, which survives a cut-off subagent."""
    meta = path.with_suffix(".meta.json")
    if not meta.exists():
        return None
    try:
        record = json.loads(meta.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        record = None
    if not isinstance(record, dict):
        warnings.append(f"unreadable_sidecar:{meta.name}")
        return None
    return _first_string(record, "agentType")


def _refused_handbacks(path: Path, warnings: list[str]) -> tuple[int, str | None, str | None]:
    calls: set[str] = set()
    refused: set[str] = set()
    inferred_agent_type: str | None = None
    inferred_agent_id: str | None = None
    for record in _iter_jsonl(path, warnings):
        inferred_agent_type = inferred_agent_type or _first_string(
            record, "agent_type", "agentType", "attributionAgent"
        )
        inferred_agent_id = inferred_agent_id or _first_string(record, "agent_id", "agentId")
        message = record.get("message")
        if not isinstance(message, dict):
            continue
        for block in _content_blocks(message.get("content")):
            kind = block.get("type")
            if kind == "tool_use" and block.get("name") == "SubagentHandback":
                calls.add(str(block.get("id")))
            elif (
                kind == "tool_result"
                and str(block.get("tool_use_id")) in calls
                and _reports_refusal(block.get("content"))
            ):
                refused.add(str(block.get("tool_use_id")))
    return len(refused), inferred_agent_type, inferred_agent_id


def summarize(
    main: Path,
    *,
    phase: str,
    task: str | None,
    agent_ledger: bool = True,
    by_transcript: bool = False,
    long_prompt: bool = False,
    skip_requests: frozenset[str] = frozenset(),
    main_agent: str = "main",
) -> dict[str, Any]:
    """The `shipyard.claude_usage.v1` roll-up for one session: totals plus a row per agent and model.

    `main` is the main transcript; the whole subagent tree beneath it is counted with it. Every copy of
    one request counts once: its largest recorded output, and, when no copy carries a final
    `stop_reason`, an `output_tokens_estimated` share that is never folded into `output_tokens`. Each row
    carries the `efforts` its requests ran at. A transcript that cannot be read, or a line that will not
    parse, becomes a `warnings` entry, never a failure. `agent_ledger=False` skips the hook ledger that names
    subagent rows, which costs seconds per call; totals and per-model sums do not depend on it.
    `by_transcript=True` adds `by_transcript`: transcript path -> model -> token counts. `long_prompt=True` keys
    `by_transcript` by `price_key`, so a long-context request sits under `long:<model>`; every other output stays
    keyed by the plain model. A request whose identity (`message.id`, else `requestId`, `request_id`, `uuid`) is in
    `skip_requests` is not counted anywhere: a forked chat passes the requests it copied from its parent.
    `main_agent` is the `agent_type` of the main transcript's own rows, for a session an agent ran as its main thread.
    """
    session_id = _session_id_from_path(main)
    warnings: list[str] = []
    transcripts = _discover_transcripts(main, warnings)
    by_path, by_id = _load_agent_map(session_id) if agent_ledger else ({}, {})
    requests: dict[str, _Request] = {}
    agent_of: dict[Path, str] = {}

    main_resolved = main.resolve()
    for path in transcripts:
        inferred_type, inferred_id = _extract_file_usage(
            path, requests=requests, warnings=warnings, skip_requests=skip_requests
        )
        if path == main_resolved:
            agent_of[path] = main_agent
        else:
            agent_of[path] = (
                by_path.get(path)
                or (by_id.get(inferred_id) if inferred_id else None)
                or _normalize_agent_type(_sidecar_agent_type(path, warnings))
                or _normalize_agent_type(inferred_type)
                or "unknown_subagent"
            )

    total = Usage()
    grouped: dict[tuple[str, str], Usage] = defaultdict(Usage)
    invocations: dict[tuple[str, str], set[Path]] = defaultdict(set)
    efforts: dict[tuple[str, str], set[str]] = defaultdict(set)
    per_path: dict[Path, dict[str, Usage]] = defaultdict(lambda: defaultdict(Usage))
    for request in requests.values():
        key = (agent_of[request.path], request.model)
        item = request.counted()
        per_path[request.path][price_key(request.model, request.context) if long_prompt else request.model].add(item)
        total.add(item)
        grouped[key].add(item)
        invocations[key].add(request.path)
        efforts[key].update(request.efforts)
    if total.output_unfinalized_requests:
        warnings.append(f"output_unfinalized:{total.output_unfinalized_requests}")

    by_agent = []
    for agent_type, model in sorted(grouped):
        usage = grouped[(agent_type, model)]
        by_agent.append(
            {
                "agent_type": agent_type,
                "model": model,
                "invocations": len(invocations[(agent_type, model)]),
                "efforts": sorted(efforts[(agent_type, model)]),
                **usage.as_dict(),
            }
        )

    result: dict[str, Any] = {
        "schema": "shipyard.claude_usage.v1",
        "phase": phase,
        "session_id": session_id,
        "scope": "main_plus_subagents",
        "transcripts": {
            "main": 1,
            "subagents": max(len(transcripts) - 1, 0),
        },
        "totals": total.as_dict(),
        "by_agent": by_agent,
    }
    if by_transcript:
        result["by_transcript"] = {
            str(path): {model: usage.as_dict() for model, usage in models.items()} for path, models in per_path.items()
        }
    if task:
        result["task"] = task
    # Always present: an absent key once made an unreadable tree look like a healthy zero.
    result["warnings"] = sorted(set(warnings))
    return result


def combine(parent: dict[str, Any], workers: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """`parent`'s roll-up with each of `workers`' added; every summary carries the `account` it ran on.

    `totals` and `transcripts` are sums. `by_agent` holds one row per agent type, model and account. `warnings` are
    joined, and every other field is the parent's.
    """
    totals = Usage()
    transcripts: dict[str, int] = defaultdict(int)
    warnings: list[str] = []
    grouped: dict[tuple[str, str, str], Usage] = defaultdict(Usage)
    invocations: dict[tuple[str, str, str], int] = defaultdict(int)
    efforts: dict[tuple[str, str, str], set[str]] = defaultdict(set)
    for summary in (parent, *workers):
        totals.add(Usage(**summary["totals"]))
        for kind, count in summary["transcripts"].items():
            transcripts[kind] += count
        warnings += summary["warnings"]
        for row in summary["by_agent"]:
            key = (row["agent_type"], row["model"], summary["account"])
            grouped[key].add(Usage(**{name: row[name] for name in TOKEN_KEYS}))
            invocations[key] += row["invocations"]
            efforts[key].update(row["efforts"])
    by_agent = [
        {
            "agent_type": key[0],
            "model": key[1],
            "account": key[2],
            "invocations": invocations[key],
            "efforts": sorted(efforts[key]),
            **grouped[key].as_dict(),
        }
        for key in sorted(grouped)
    ]
    return {
        **parent,
        "transcripts": dict(transcripts),
        "totals": totals.as_dict(),
        "by_agent": by_agent,
        "warnings": warnings,
    }


def handbacks(main: Path) -> dict[str, Any]:
    """The `shipyard.worker_handbacks.v1` report for one session: every refused `SubagentHandback` call.

    `main` is the main transcript; the whole subagent tree beneath it is read with it, because a refusal
    is recorded only in the refused agent's own transcript. A hand-back that was delivered is not
    reported. A transcript that cannot be read, or a line that will not parse, becomes a `warnings`
    entry, never a failure.
    """
    session_id = _session_id_from_path(main)
    warnings: list[str] = []
    transcripts = _discover_transcripts(main, warnings)
    by_path, by_id = _load_agent_map(session_id)
    grouped: dict[tuple[str, str, str], int] = defaultdict(int)
    transcript_of: dict[tuple[str, str, str], str] = {}

    main_resolved = main.resolve()
    for path in transcripts:
        refused, inferred_type, inferred_id = _refused_handbacks(path, warnings)
        if not refused:
            continue
        if path == main_resolved:
            agent_type = "main"
        else:
            agent_type = (
                by_path.get(path)
                or (by_id.get(inferred_id) if inferred_id else None)
                or _normalize_agent_type(inferred_type)
                or "unknown_subagent"
            )
        # Without an agent id the path keys the row: same-typed transcripts would otherwise merge onto
        # one row whose single `transcript` hides every other transcript behind the summed count.
        key = (agent_type, inferred_id or "", "" if inferred_id else str(path))
        grouped[key] += refused
        transcript_of.setdefault(key, str(path))

    by_agent = [
        {
            "agent_type": key[0],
            "agent_id": key[1],
            "refused": refused,
            "transcript": transcript_of[key],
        }
        for key, refused in sorted(grouped.items())
    ]
    result: dict[str, Any] = {
        "schema": "shipyard.worker_handbacks.v1",
        "session_id": session_id,
        "scope": "main_plus_subagents",
        "transcripts": {
            "main": 1,
            "subagents": max(len(transcripts) - 1, 0),
        },
        "refused": sum(grouped.values()),
        "by_agent": by_agent,
        # Always present: an absent key once made an unreadable tree look like a healthy zero.
        "warnings": sorted(set(warnings)),
    }
    return result


def _content_blocks(content: Any) -> Iterable[dict[str, Any]]:
    if isinstance(content, str):
        yield {"type": "text", "text": content}
    elif isinstance(content, list):
        for block in content:
            if isinstance(block, dict):
                yield block


def _reports_refusal(content: Any) -> bool:
    """Whether a `SubagentHandback` tool result carries a `success: false` payload.

    The payload is JSON inside an MCP content block, so it is parsed: a substring match on one
    serialization misses the same object with a space after the colon or its keys in another order.
    """
    return any(isinstance(payload, dict) and payload.get("success") is False for payload in _payloads(content))


def _payloads(content: Any) -> Iterable[Any]:
    for block in _content_blocks(content):
        yield block
        if block.get("type") == "text":
            yield from _parsed_json(str(block.get("text", "")))
        nested = block.get("content")
        if isinstance(nested, (str, list)):
            yield from _payloads(nested)


def _parsed_json(text: str) -> list[Any]:
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        return []
    return value if isinstance(value, list) else [value]


def main(argv: list[str] | None = None) -> int:
    """Run the `hook` command: append one agent/transcript mapping line from hook JSON on stdin.

    Malformed stdin is a success: exit 0, nothing recorded.
    """
    parser = argparse.ArgumentParser(prog="python -m sy_tools.usage")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("hook", help="record agent/transcript mapping from hook stdin")
    parser.parse_args(argv)
    try:
        payload = json.load(sys.stdin)
    # A non-zero exit on an unparseable payload would interrupt the session this hook is observing.
    except json.JSONDecodeError:
        return 0
    if isinstance(payload, dict):
        record_hook_event(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
