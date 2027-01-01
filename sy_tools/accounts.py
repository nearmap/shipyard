"""Worker accounts: other Claude logins, one config dir each, that run a Shipyard agent as a separate `claude` process.

An in-process subagent always spends its parent's login, so a worker on another account is its own process started
with that account's `CLAUDE_CONFIG_DIR`. Shipyard names accounts and directories only; Claude Code alone reads the
login inside them.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
import contextlib
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import shlex
import signal
import subprocess
import time
from typing import Any
from urllib.parse import urlsplit
import uuid

import yaml

from . import config, dispatch_check, run_state
from .atomic import atomic_write
from .guards.agent_tool_guard import PARENT_ADDRESS
from .state_lock import locked
from .usage import claude_config_dir

PRIMARY = "primary"
SEAT_LOGIN = "claude.ai"
"""The `authMethod` Claude Code reports when a process runs on its config dir's own subscription login."""
USAGE_LIMIT_STATUS = 429
USAGE_LIMIT_ERROR = "usage_limit_reached"
STATUS_TIMEOUT_SECONDS = 30
NONE_READY = "no worker account is ready: call `accounts` for the action"
POLL_SECONDS = 2
WAIT_TIMEOUT_SECONDS = 3300
STDERR_TAIL_CHARS = 600
LAUNCH_PATH = "SHIPYARD_LAUNCH_PATH"
LINKED = ("settings.json", "CLAUDE.md", "agents", "hooks")
"""What a worker dir links from the primary, besides each skill; login and transcripts stay its own."""
PLAIN_MCP_FIELDS = frozenset({"type", "url"})
SESSION_NAMES = (
    "CLAUDE_PROJECT_DIR",
    "CLAUDE_PLUGIN_ROOT",
    "CLAUDE_PLUGIN_DATA",
    "CLAUDE_CODE_SESSION_ID",
    "CLAUDE_CODE_MESSAGING_SOCKET",
    "CLAUDE_CODE_MESSAGING_TOKEN",
    "CLAUDE_CODE_LAUNCHED_BY_SESSION_IDS",
    "CLAUDE_CODE_DISABLE_NESTED_SESSION_ID",
    "CLAUDE_CODE_RETRY_WATCHDOG",
)
"""The parent session's own pointers, which would tie a worker to the session that launched it."""
AUTH_NAMES = (
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "CLAUDE_CODE_OAUTH_TOKEN",
    "ANTHROPIC_PROFILE",
    "CLAUDE_CODE_USE_BEDROCK",
    "CLAUDE_CODE_USE_VERTEX",
    "CLAUDE_CODE_USE_FOUNDRY",
)
"""Names that outrank a config dir's login, so a worker carrying one would not spend its own account."""
ACTIVATION_NAMES = ("CONDA_PREFIX", "CONDA_DEFAULT_ENV", "INIT_CWD")
"""Names one pixi activation sets beside `PIXI_*`, removed when no backup restores them."""
PERMISSION_MODES = ("acceptEdits", "auto", "bypassPermissions", "manual", "dontAsk", "plan")


@dataclass(frozen=True)
class Account:
    name: str
    config_dir: Path


class AccountError(RuntimeError):
    """A worker-account request the caller got wrong, or a run record that is missing."""


def workers() -> list[Account]:
    """The configured worker accounts, in the order they are tried."""
    rows = config.get("accounts.workers", default=[])
    assert isinstance(rows, list), "accounts.workers must be a list"
    accounts = []
    for index, row in enumerate(rows):
        if not isinstance(row, dict) or not all(isinstance(row.get(k), str) and row[k] for k in ("name", "config_dir")):
            raise AccountError(f"accounts.workers row {index} needs a name and a config_dir")
        config_dir = config.worker_config_dir(row["config_dir"])
        if config_dir is None:
            raise AccountError(f"accounts.workers {row['name']!r}: config_dir must be absolute or start with ~")
        accounts.append(Account(row["name"], config_dir))
    return accounts


def worker_env(environ: Mapping[str, str], account: Account, config_root: Path) -> dict[str, str]:
    """The environment a worker process on `account` starts with, derived from `environ` without changing it.

    Drops the parent session's pointers and every auth name that outranks a config dir's login, points
    `CLAUDE_CONFIG_DIR` at the account and `SHIPYARD_CONFIG_ROOT` at `config_root`, records the parent's
    messaging address in `SHIPYARD_PARENT_MESSAGE_ADDRESS` when it has one, and lets a `claude -p`
    worker wait on its background subagents. `CLAUDE_CODE_PLUGIN_CACHE_DIR` names the parent's plugin folder, so
    the worker loads the plugins the primary enables, and claude.ai connectors are off.

    When `SHIPYARD_LAUNCH_PATH` is set, the one pixi activation the server runs inside is undone: `PATH` becomes
    that value, the backups at the current `CONDA_SHLVL` are restored, the activation's own names are removed and
    `CONDA_SHLVL` drops by one.
    """
    env = dict(environ)
    launch_path = env.pop(LAUNCH_PATH, None)
    if launch_path is not None:
        _undo_activation(env, launch_path)
    for name in (*SESSION_NAMES, *AUTH_NAMES, PARENT_ADDRESS):
        env.pop(name, None)
    socket = environ.get("CLAUDE_CODE_MESSAGING_SOCKET", "")
    if socket:
        env[PARENT_ADDRESS] = f"uds:{socket}"
    env["CLAUDE_CONFIG_DIR"] = str(account.config_dir)
    env["CLAUDE_CODE_PLUGIN_CACHE_DIR"] = environ.get("CLAUDE_CODE_PLUGIN_CACHE_DIR") or str(
        claude_config_dir(environ) / "plugins"
    )
    env["ENABLE_CLAUDEAI_MCP_SERVERS"] = "false"
    env["CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS"] = "0"
    env["SHIPYARD_CONFIG_ROOT"] = str(config_root)
    return env


def report() -> dict[str, Any]:
    """Login state of the primary account and every worker account, and what makes each worker ready.

    A worker is `ready` when, started with `worker_env`, it runs on its own claude.ai login as a seat no
    earlier account holds, `worker_setup` has linked the primary's files into it, and its user-level
    `settings.json` carries no `apiKeyHelper` and no auth name in `env`. Project and managed settings are not
    checked. `unidentified` names the claude.ai login, the primary's or the worker's own, that reports no email
    or organization, so its seat cannot be compared. `mcp_missing` lists the primary's user-scope MCP servers that
    `setup` would copy and the worker does not hold; it does not change `ready`. A not-ready worker carries the
    `action` that fixes it and its `login_command`. A row on this session's own config directory is never ready and
    has no `login_command`.
    """
    primary = _auth_status(dict(os.environ))
    primary_unidentified = _on_seat(primary) and not _identified(primary)
    seen = {_identity(primary): PRIMARY} if primary["logged_in"] and _identified(primary) else {}
    root = config.resolved_root()
    own_dir = claude_config_dir().resolve()
    copyable = {name for name, definition in _user_mcp_servers().items() if _copyable(definition)}
    rows = []
    for account in workers():
        row: dict[str, Any] = {
            "name": account.name,
            "config_dir": str(account.config_dir),
            **_auth_status(worker_env(os.environ, account, root)),
        }
        on_seat = _on_seat(row)
        own_unidentified = account.name if on_seat and not _identified(row) else ""
        row["unidentified"] = PRIMARY if primary_unidentified else own_unidentified
        row["same_seat_as"] = seen.get(_identity(row), "") if on_seat else ""
        row["set_up"] = all((account.config_dir / r).exists() for r in _missing_links(account.config_dir))
        row["settings_override"] = _settings_override(account.config_dir)
        row["mcp_missing"] = sorted(copyable - set(_mcp_servers(account.config_dir / ".claude.json")))
        if account.config_dir.resolve() == own_dir:
            row["ready"] = False
            row["action"] = (
                f"config_dir {account.config_dir} is this session's own: name another directory in accounts.workers"
            )
            rows.append(row)
            continue
        distinct = on_seat and not row["unidentified"] and not row["same_seat_as"]
        row["ready"] = distinct and row["set_up"] and not row["settings_override"]
        if on_seat and _identified(row) and not row["same_seat_as"]:
            seen[_identity(row)] = account.name
        if not row["ready"]:
            row["login_command"] = _login_command(account.config_dir)
            row["action"] = _action(row, on_seat)
        rows.append(row)
    return {
        "primary": {"name": PRIMARY, "config_dir": str(claude_config_dir()), **primary},
        "workers": rows,
        "ready": [r["name"] for r in rows if r["ready"]],
        "action": "\n".join(f"{r['name']}: {r['action']}" for r in rows if not r["ready"]),
    }


def setup(name: str) -> dict[str, Any]:
    """Link the primary's settings, instructions, agents, hooks and skills into worker `name`'s config dir.

    An entry the worker dir already holds is kept and reported, never replaced, except a symlink whose target does
    not exist, which is linked again. The primary's user-scope MCP
    servers are added with `claude mcp add-json --scope user` and listed in `mcp_added`. One the worker already
    has by name stays as it is, in `mcp_kept_own`. One whose definition has more than a type and a URL, or whose
    URL carries userinfo, a query or a fragment, may carry a credential and is not copied, in `mcp_not_copied`.
    One the command refused is in `mcp_failed`, with the end of its stderr. Changes no login.
    """
    account = _account(name)
    primary = claude_config_dir()
    account.config_dir.mkdir(parents=True, exist_ok=True)
    (account.config_dir / "skills").mkdir(exist_ok=True)
    linked, kept = [], []
    for relative in _missing_links(account.config_dir):
        target = account.config_dir / relative
        if target.exists():
            kept.append(relative)
            continue
        target.unlink(missing_ok=True)
        target.symlink_to(primary / relative)
        linked.append(relative)
    env = worker_env(os.environ, account, config.resolved_root())
    held = _mcp_servers(account.config_dir / ".claude.json")
    added, held_own, skipped, failed = [], [], [], {}
    for server, definition in _user_mcp_servers().items():
        if server in held:
            held_own.append(server)
            continue
        if not _copyable(definition):
            skipped.append(server)
            continue
        done = subprocess.run(
            ["claude", "mcp", "add-json", "--scope", "user", server, json.dumps(definition)],
            env=env,
            capture_output=True,
            text=True,
            timeout=STATUS_TIMEOUT_SECONDS,
            check=False,
        )
        if done.returncode == 0:
            added.append(server)
        else:
            failed[server] = done.stderr[-STDERR_TAIL_CHARS:]
    return {
        "name": name,
        "linked": linked,
        "kept_own": kept,
        "mcp_added": added,
        "mcp_kept_own": held_own,
        "mcp_not_copied": skipped,
        "mcp_failed": failed,
    }


def launch(
    agent: str,
    prompt: str,
    cwd: str,
    model: str = "",
    effort: str = "",
    permission_mode: str = "auto",
    account: str = "",
    task: str = "",
    retry_of: str = "",
) -> dict[str, Any]:
    """Start `agent` (as `sy:<name>`) as a detached `claude -p` process on the first ready worker account.

    A run for the same `(agent, cwd)` that is still running is returned with `already_running: true` instead
    of a second one. A launch beside any other live worker in `cwd`, whatever its agent and whether or not its
    wrapper still runs, is refused, naming its pid. A launch that raises leaves no new worker running.
    With `task`, `{phase, run_id, account}` (and `retry_of`) is appended to `worker_runs` in that task's ship state
    before the worker starts, and an account whose newest run for the task hit its usage limit is tried last.
    A `retry_of` run must have a recorded end. Its chain of retries is walked: accounts that hit their usage limit
    in it are left out, and two runs in it that ended any other way refuse a third. `account` names the one account
    to use. With no account left to start on, returns `{status: no_account, reason}` and starts nothing.
    """
    if not prompt.strip():
        raise AccountError("prompt is required")
    if not Path(cwd).is_absolute() or not Path(cwd).is_dir():
        raise AccountError(f"cwd {cwd!r} is not an absolute path to a directory")
    if permission_mode not in PERMISSION_MODES:
        raise AccountError(f"permission_mode {permission_mode!r} is not one of {', '.join(PERMISSION_MODES)}")
    bare = agent.removeprefix("sy:")
    binding = config.dispatch_binding(bare, model or None, effort or None)
    resolved_cwd = str(Path(cwd).resolve())
    root = _runs_root()
    with locked(root / "launch"):
        live = _live_run(root, agent, resolved_cwd)
        if live is not None:
            if live["task"]:
                try:
                    _update_state(_state_file(live["task"]), lambda runs: _run_entry(runs, live))
                except (AccountError, OSError, yaml.YAMLError) as exc:
                    raise AccountError(
                        f"run {live['run_id']} on {live['attempts'][-1]['account']} still runs, but its worker_runs "
                        f"entry could not be written: {exc}"
                    ) from exc
            return {**_running(live), "already_running": True}
        _refuse_beside_a_live_worker(root, resolved_cwd)
        if not workers():
            raise AccountError("no worker account is configured: set accounts.workers, or dispatch in-process")
        state = _state_file(task) if task else None
        limited = _limited_in_chain(retry_of)
        ready = list(report()["ready"])
        if account and account not in ready:
            raise AccountError(f"account {account!r} is not a ready worker account; ready: {ready}")
        if account in limited:
            raise AccountError(f"account {account!r} hit its usage limit in the runs {retry_of!r} retries")
        order = [name for name in ([account] if account else ready) if name not in limited]
        if not order:
            reason = "every ready worker account hit its usage limit" if ready else NONE_READY
            return {"status": "no_account", "reason": reason}
        if state is not None:
            order = _limited_last(order, _worker_runs(state))
        chosen = _account(order[0])
        run_id = uuid.uuid4().hex[:12]
        run = root / run_id
        run.mkdir()
        (run / "prompt.md").write_text(prompt, encoding="utf-8")
        meta = {
            "run_id": run_id,
            "agent": agent,
            "cwd": resolved_cwd,
            "model": str(binding["model"] or ""),
            "effort": str(binding["effort"] or ""),
            "permission_mode": permission_mode,
            "task": task,
            "retry_of": retry_of,
            "attempts": [
                {"account": chosen.name, "config_dir": str(chosen.config_dir), "session_id": str(uuid.uuid4())}
            ],
        }
        with locked(run / "meta.json"):
            _save_meta(run, meta)
            if state is not None:
                _update_state(state, lambda runs: _run_entry(runs, meta))
            _start_attempt(run, meta, chosen)
    return _running(meta)


def result(run_id: str, wait_seconds: int = 0) -> dict[str, Any]:
    """The state of one launched run after waiting up to `wait_seconds` for its current attempt to exit.

    `running` carries a fresh `wait_command`. `limited` is a worker that stopped on a confirmed usage limit (API
    status 429 and the transcript's last assistant record `usage_limit_reached`); it starts nothing. A worker that
    outlived its wrapper and then finished reads as any other, with an `exit_code` of -1. `lost` is a wrapper gone
    with no exit and no complete output recorded; while its worker process lives, `note` names that pid. How the run
    ended is recorded once, in its `worker_runs` entry, and never while its worker process lives.

    `earlier_results`, present only when background work started another turn after the worker answered, holds the
    answers before the last one, oldest first: the worker's report is often there, on a `limited` run too.
    """
    run = _run_dir(run_id)
    deadline = time.monotonic() + max(0, wait_seconds)
    while not (run / f"exit.{len(_load_meta(run)['attempts'])}").exists() and time.monotonic() < deadline:
        time.sleep(POLL_SECONDS)
    with locked(run / "meta.json"):
        meta = _load_meta(run)
        n = len(meta["attempts"])
        attempt = meta["attempts"][-1]
        exit_file = run / f"exit.{n}"
        base = {"run_id": run_id, "account": attempt["account"], "attempts": [a["account"] for a in meta["attempts"]]}
        if not exit_file.exists() and _alive(attempt):
            return {**_running(meta), **base}
        exited = exit_file.exists()
        survivor = None if exited else _worker_pid(run, meta)
        if survivor is not None:
            note = f"Worker process {survivor} outlived its launcher: read this result again once it is gone."
            return {"status": "lost", **base, "note": note}
        out = _parse_output(run / f"stdout.{n}.json")
        if not exited and "session_id" not in out:
            _finish(run, meta, attempt, {})
            note = "The worker's process is gone, and it recorded no exit and no complete output."
            return {"status": "lost", **base, "note": note}
        finished = _finish(run, meta, attempt, out)
        ended = {"session_id": finished["session_id"], "transcript": finished["transcript"]}
        if out.get("earlier_results"):
            ended["earlier_results"] = out["earlier_results"]
        if finished.get("limited"):
            return {"status": "limited", **base, **ended}
        stderr_file = run / f"stderr.{n}.log"
        stderr = stderr_file.read_text(encoding="utf-8", errors="replace") if stderr_file.is_file() else ""
        exit_text = exit_file.read_text(encoding="utf-8").strip() if exited else ""
        return {
            "status": "done",
            **base,
            "result": out.get("result", ""),
            "is_error": bool(out.get("is_error", True)),
            "exit_code": int(exit_text) if exit_text.lstrip("-").isdigit() else -1,
            **ended,
            "models": sorted(out.get("modelUsage") or {}),
            "total_cost_usd": out.get("total_cost_usd"),
            "permission_denials": len(out.get("permission_denials") or []),
            "stderr_tail": stderr[-STDERR_TAIL_CHARS:],
        }


def recorded_sessions(task: str) -> list[dict[str, str]]:
    """Every worker session in `task`'s `worker_runs`: its phase, agent, account, session id and transcript, once each.

    `transcript` is "" for a worker that left none. A run whose end was never read is an error, since the session
    it spent would be missing.
    """
    sessions: dict[str, dict[str, str]] = {}
    for entry in _worker_runs(_state_file(task)):
        if not entry.get("attempts"):
            raise AccountError(
                f"run {entry.get('run_id')} in {task}'s worker_runs has no recorded end: call `worker_result` for it"
            )
        for attempt in entry["attempts"]:
            session = {
                "phase": entry["phase"],
                "agent": f"ship-{entry['phase'].lower()}",
                "account": attempt["account"],
                "session_id": attempt["session_id"],
                "transcript": attempt["transcript"],
            }
            sessions.setdefault(attempt["session_id"], session)
    return list(sessions.values())


def account_of(transcript: Path) -> str:
    """The name of the account whose config dir holds `transcript`: a worker account's name, or `primary`."""
    resolved = transcript.resolve()
    for account in workers():
        if resolved.is_relative_to(account.config_dir.resolve()):
            return account.name
    return PRIMARY


def _undo_activation(env: dict[str, str], launch_path: str) -> None:
    env["PATH"] = launch_path
    level = env.get("CONDA_SHLVL", "")
    if not level.isdigit():
        return
    prefix = f"CONDA_ENV_SHLVL_{level}_"
    restored = {name.removeprefix(prefix): env.pop(name) for name in [n for n in env if n.startswith(prefix)]}
    for name in [n for n in env if n.startswith("PIXI_")] + list(ACTIVATION_NAMES):
        if name not in restored:
            env.pop(name, None)
    env.update(restored)
    env["CONDA_SHLVL"] = str(int(level) - 1)


def _start_attempt(run: Path, meta: dict[str, Any], account: Account) -> None:
    n = len(meta["attempts"])
    attempt = meta["attempts"][-1]
    command = ["claude", "-p", "--agent", meta["agent"], "--plugin-dir", str(config.plugin_root())]
    command += ["--session-id", attempt["session_id"]]
    command += ["--output-format", "json", "--permission-mode", meta["permission_mode"]]
    for flag in ("model", "effort"):
        if meta[flag]:
            command += [f"--{flag}", meta[flag]]
    # The wrapper records the exit code in a file, because the server that started the worker may not outlive it.
    stdout, stderr, exit_file, pid_file = (
        shlex.quote(str(run / name)) for name in (f"stdout.{n}.json", f"stderr.{n}.log", f"exit.{n}", f"pid.{n}")
    )
    wrapper = (
        f"cd {shlex.quote(meta['cwd'])} && (sh -c 'echo $PPID' > {pid_file} && exec \"$@\") "
        f"< {shlex.quote(str(run / 'prompt.md'))} > {stdout} 2> {stderr}; echo $? > {exit_file}"
    )
    process = subprocess.Popen(
        ["bash", "-c", wrapper, "worker", *command],
        env=worker_env(os.environ, account, config.resolved_root()),
        start_new_session=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        attempt |= {"pid": process.pid, "started": _start_time(process.pid)}
        _save_meta(run, meta)
    except BaseException:
        os.killpg(process.pid, signal.SIGKILL)
        process.wait()
        raise


def _finish(run: Path, meta: dict[str, Any], attempt: dict[str, Any], out: dict[str, Any]) -> dict[str, Any]:
    """How `attempt` ended, recorded once in the run's meta.json and the task's ship state."""
    if "finished" not in attempt:
        session_id = str(out.get("session_id") or attempt["session_id"])
        transcript = _transcript(_config_dir(attempt), session_id)
        finished = {"account": attempt["account"], "session_id": session_id, "transcript": transcript}
        if _usage_limited(out, transcript):
            finished["limited"] = True
        # Before the end is saved, so that a check that fails runs again on the next read.
        if transcript:
            dispatch_check.compare(meta["agent"].removeprefix("sy:"), meta, Path(transcript), session_id)
        if meta["task"]:
            _record_attempt(meta, finished)
        attempt["finished"] = finished
        _save_meta(run, meta)
    return attempt["finished"]


def _running(meta: dict[str, Any]) -> dict[str, Any]:
    attempt = meta["attempts"][-1]
    n = len(meta["attempts"])
    run = _runs_root() / meta["run_id"]
    return {
        "status": "running",
        "run_id": meta["run_id"],
        "account": attempt["account"],
        "wait_command": _wait_command(run, n, attempt["pid"]),
        "message_address": _message_address(run, n, _config_dir(attempt)),
    }


def _config_dir(attempt: dict[str, Any]) -> Path:
    """The config dir the attempt started with; the configured one for a record from a version that stored none."""
    recorded = attempt.get("config_dir")
    return Path(recorded) if recorded else _account(attempt["account"]).config_dir


def _wait_command(run: Path, n: int, pid: int) -> str:
    script = config.plugin_root() / "scripts" / "worker_wait.sh"
    return "bash " + shlex.join([str(script), str(run), str(n), str(pid), str(WAIT_TIMEOUT_SECONDS)])


def _message_address(run: Path, n: int, config_dir: Path) -> str:
    """Attempt `n`'s SendMessage address, from Claude Code's undocumented session record: "" until it is readable."""
    try:
        pid = int((run / f"pid.{n}").read_text(encoding="utf-8"))
        record = json.loads((config_dir / "sessions" / f"{pid}.json").read_text(encoding="utf-8"))
        socket = record["messagingSocketPath"]
        return f"uds:{socket}" if record["pid"] == pid and isinstance(socket, str) and socket else ""
    except (OSError, ValueError, KeyError, TypeError):
        return ""


def _unended_runs(root: Path, cwd: str) -> Iterator[tuple[Path, dict[str, Any]]]:
    """Each run in `cwd` whose last attempt recorded no exit, whatever its agent."""
    for meta_file in root.glob("*/meta.json"):
        run, meta = meta_file.parent, _load_meta(meta_file.parent)
        if meta["cwd"] == cwd and not (run / f"exit.{len(meta['attempts'])}").exists():
            yield run, meta


def _live_run(root: Path, agent: str, cwd: str) -> dict[str, Any] | None:
    runs = (meta for _, meta in _unended_runs(root, cwd) if meta["agent"] == agent)
    return next((meta for meta in runs if _alive(meta["attempts"][-1])), None)


def _refuse_beside_a_live_worker(root: Path, cwd: str) -> None:
    for run, meta in _unended_runs(root, cwd):
        attempt = meta["attempts"][-1]
        pid = _worker_pid(run, meta) or (attempt["pid"] if _alive(attempt) else None)
        if pid is not None:
            raise AccountError(
                f"worker process {pid} of run {meta['run_id']} ({meta['agent']}) still runs in {cwd}: wait until it is "
                f"gone with `{_wait_command(run, len(meta['attempts']), pid)}`, then read that run with "
                "`worker_result` before launching again"
            )


def _worker_pid(run: Path, meta: dict[str, Any]) -> int | None:
    """The pid of the last attempt's own worker process while that lives, whether or not its wrapper does."""
    pid_file = run / f"pid.{len(meta['attempts'])}"
    pid = pid_file.read_text(encoding="utf-8").strip() if pid_file.is_file() else ""
    if not pid:
        return None
    done = subprocess.run(["ps", "-ww", "-p", pid, "-o", "args="], capture_output=True, text=True, check=False)
    return int(pid) if meta["attempts"][-1]["session_id"] in done.stdout else None


def _limited_in_chain(run_id: str) -> set[str]:
    """The accounts that hit their usage limit in `run_id` and the runs it retries; refuses a chain with two losses."""
    limited: set[str] = set()
    losses = 0
    while run_id:
        meta = _load_meta(_run_dir(run_id))
        finished = meta["attempts"][-1].get("finished")
        if finished is None:
            raise AccountError(f"run {run_id!r} has no recorded end: call `worker_result` for it before a retry")
        if finished.get("limited"):
            limited.add(finished["account"])
        else:
            losses += 1
        run_id = meta["retry_of"]
    if losses > 1:
        raise AccountError("two runs in this chain already ended without a return: the user decides, not a third run")
    return limited


def _limited_last(order: list[str], runs: list[dict[str, Any]]) -> list[str]:
    newest = {a["account"]: bool(a.get("limited")) for entry in runs for a in entry.get("attempts") or [entry]}
    return sorted(order, key=lambda name: newest.get(name, False))


def _alive(attempt: dict[str, Any]) -> bool:
    """The attempt's wrapper still runs: its pid is recorded, is not a zombie, and started when recorded."""
    if "pid" not in attempt:
        return False
    pid = int(attempt["pid"])
    with contextlib.suppress(ChildProcessError):
        os.waitpid(pid, os.WNOHANG)
    done = subprocess.run(["ps", "-p", str(pid), "-o", "stat="], capture_output=True, text=True, check=False)
    if done.returncode != 0 or done.stdout.strip().startswith("Z"):
        return False
    return _start_time(pid) == attempt["started"]


def _start_time(pid: int) -> str:
    env = {**os.environ, "TZ": "UTC", "LC_ALL": "C"}
    done = subprocess.run(["ps", "-p", str(pid), "-o", "lstart="], capture_output=True, text=True, check=False, env=env)
    return " ".join(done.stdout.split())


def _usage_limited(out: dict[str, Any], transcript: str) -> bool:
    if out.get("api_error_status") != USAGE_LIMIT_STATUS or not transcript:
        return False
    last = None
    with Path(transcript).open(encoding="utf-8", errors="replace") as lines:
        for line in lines:
            with contextlib.suppress(json.JSONDecodeError):
                record = json.loads(line)
                if isinstance(record, dict) and record.get("type") == "assistant":
                    last = record
    return last is not None and last.get("apiError") == USAGE_LIMIT_ERROR


def _record_attempt(meta: dict[str, Any], finished: dict[str, Any]) -> None:
    def add(runs: list[dict[str, Any]]) -> None:
        entry = _run_entry(runs, meta)
        entry["attempts"] = [*entry.get("attempts", []), finished]

    _update_state(_state_file(meta["task"]), add)


def _run_entry(runs: list[dict[str, Any]], meta: dict[str, Any]) -> dict[str, Any]:
    """The run's entry in `runs`, appended when a failed state write left none."""
    entry = next((r for r in runs if r.get("run_id") == meta["run_id"]), None)
    if entry is None:
        phase = meta["agent"].removeprefix("sy:").removeprefix("ship-").upper()
        entry = {"phase": phase, "run_id": meta["run_id"], "account": meta["attempts"][0]["account"]}
        if meta["retry_of"]:
            entry["retry_of"] = meta["retry_of"]
        runs.append(entry)
    return entry


def _update_state(state: Path, change: Callable[[list[dict[str, Any]]], object]) -> None:
    """Apply `change`, which edits the list it is given, to the ship state's `worker_runs`."""
    with locked(state):
        state = run_state.where(state)  # a ship of another repository can have set this one's aside since
        loaded = _load_state(state)
        runs = list(loaded.get("worker_runs") or [])
        change(runs)
        loaded["worker_runs"] = runs
        atomic_write(state, yaml.safe_dump(loaded, sort_keys=False))


def _worker_runs(state: Path) -> list[dict[str, Any]]:
    return list(_load_state(run_state.where(state)).get("worker_runs") or [])


def _load_state(state: Path) -> dict[str, Any]:
    loaded = yaml.safe_load(state.read_text(encoding="utf-8"))
    if not isinstance(loaded, dict):
        raise AccountError(f"ship state at {state} is not a mapping")
    return loaded


def _state_file(task: str) -> Path:
    state = config.scratch_dir(task) / "ship-state.yaml"
    if not state.is_file():
        raise AccountError(f"no ship state for task {task!r} at {state}")
    return state


def _account(name: str) -> Account:
    by_name = {a.name: a for a in workers()}
    if name not in by_name:
        raise AccountError(f"{name!r} is not a configured worker account; configured: {sorted(by_name)}")
    return by_name[name]


def _auth_status(env: dict[str, str]) -> dict[str, Any]:
    done = subprocess.run(
        ["claude", "auth", "status", "--json"],
        env=env,
        capture_output=True,
        text=True,
        timeout=STATUS_TIMEOUT_SECONDS,
        check=False,
    )
    try:
        status = json.loads(done.stdout)
    except json.JSONDecodeError:
        raise AccountError(
            f"`claude auth status` for {claude_config_dir(env)} printed no JSON: {done.stderr[-STDERR_TAIL_CHARS:]}"
        ) from None
    return {
        "logged_in": bool(status.get("loggedIn")),
        "email": status.get("email") or "",
        "org": status.get("orgName") or "",
        "org_id": status.get("orgId") or "",
        "subscription": status.get("subscriptionType") or "",
        "auth_method": status.get("authMethod") or "",
    }


def _on_seat(status: dict[str, Any]) -> bool:
    return status["logged_in"] and status["auth_method"] == SEAT_LOGIN


def _identified(status: dict[str, Any]) -> bool:
    return bool(status["email"] and status["org_id"])


def _login_command(config_dir: Path | None) -> str:
    prefix = f"CLAUDE_CONFIG_DIR={shlex.quote(str(config_dir))} " if config_dir else ""
    return f"{prefix}claude auth login"


def _url_carries_credential(url: str) -> bool:
    parts = urlsplit(url)
    return bool(parts.username or parts.password or parts.query or parts.fragment)


def _identity(status: dict[str, Any]) -> tuple[str, str]:
    return (str(status["org_id"]), str(status["email"]))


def _settings_override(config_dir: Path) -> list[str]:
    """The key names in the account's user `settings.json` that outrank its login; `settings.json` if absent."""
    settings = config_dir / "settings.json"
    if not settings.is_file():
        return ["settings.json"]
    loaded = _read_object(settings)
    env = loaded.get("env") or {}
    return (["apiKeyHelper"] if "apiKeyHelper" in loaded else []) + sorted(n for n in env if n in AUTH_NAMES)


def _action(row: dict[str, Any], on_seat: bool) -> str:
    settings = Path(row["config_dir"]) / "settings.json"
    if row["settings_override"] and row["settings_override"] != ["settings.json"]:
        keys = ", ".join(row["settings_override"])
        if settings.is_symlink():
            return f"replace the link {settings} with a copy that lacks {keys}"
        return f"remove {keys} from {settings}"
    if not row["logged_in"] or not on_seat:
        return f"run `{row['login_command']}` in a terminal and log in with a claude.ai subscription"
    if row["unidentified"]:
        primary_dir = claude_config_dir() if os.environ.get("CLAUDE_CONFIG_DIR") else None
        login = _login_command(primary_dir) if row["unidentified"] == PRIMARY else row["login_command"]
        return (
            f"`claude auth status` reports no email or organization for {row['unidentified']}: run `{login}` in a "
            "terminal and log in again"
        )
    if row["same_seat_as"]:
        return (
            f"logged in as the same seat as {row['same_seat_as']}: run `{row['login_command']}` and open the "
            "login link in a private browser window"
        )
    if row["settings_override"] and not (claude_config_dir() / "settings.json").is_file():
        return (
            f"create the primary account's user settings.json in {claude_config_dir()}, then call `worker_setup` "
            f"with name {row['name']!r}"
        )
    return f"call `worker_setup` with name {row['name']!r}"


def _missing_links(config_dir: Path) -> list[str]:
    """Each primary entry a worker dir should link to and does not, as a path relative to the config dir."""
    primary = claude_config_dir()
    skills_dir = primary / "skills"
    skills = sorted(f"skills/{p.name}" for p in skills_dir.glob("[!.]*")) if skills_dir.is_dir() else []
    wanted = [name for name in LINKED if (primary / name).exists()] + skills
    return [r for r in wanted if (config_dir / r).resolve() != (primary / r).resolve()]


def _copyable(definition: dict[str, Any]) -> bool:
    return set(definition) <= PLAIN_MCP_FIELDS and not _url_carries_credential(str(definition.get("url", "")))


def _user_mcp_servers() -> dict[str, dict[str, Any]]:
    # Claude Code keeps `.claude.json` inside a set config dir, and in the home directory otherwise.
    return _mcp_servers((claude_config_dir() if os.environ.get("CLAUDE_CONFIG_DIR") else Path.home()) / ".claude.json")


def _mcp_servers(state: Path) -> dict[str, dict[str, Any]]:
    return _read_object(state).get("mcpServers", {}) if state.is_file() else {}


def _read_object(path: Path) -> dict[str, Any]:
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise AccountError(f"{path} is not readable JSON: {exc}") from None
    if not isinstance(loaded, dict):
        raise AccountError(f"{path} does not hold a JSON object")
    return loaded


def _runs_root() -> Path:
    return config.scratch_dir("workers")


def _run_dir(run_id: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{12}", run_id):
        raise AccountError(f"{run_id!r} is not a worker run id")
    run = _runs_root() / run_id
    if not (run / "meta.json").is_file():
        raise AccountError(f"no worker run {run_id!r} under {run.parent}")
    return run


def _load_meta(run: Path) -> dict[str, Any]:
    return json.loads((run / "meta.json").read_text(encoding="utf-8"))


def _save_meta(run: Path, meta: dict[str, Any]) -> None:
    atomic_write(run / "meta.json", json.dumps(meta, indent=2) + "\n")


def _parse_output(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {"is_error": True, "result": "The worker wrote no output: it did not start."}
    text = path.read_text(encoding="utf-8", errors="replace").strip()
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return {"is_error": True, "result": text[-2000:]}
    return parsed if isinstance(parsed, dict) else {"is_error": True, "result": text[-2000:]}


def _transcript(config_dir: Path, session_id: str) -> str:
    if not session_id:
        return ""
    return next((str(p) for p in (config_dir / "projects").glob(f"*/{session_id}.jsonl")), "")
