"""Worker accounts: other Claude logins, one config dir each, that run a Shipyard agent as a separate `claude` process.

An in-process subagent always spends its parent's login, so a worker on another account is its own process started
with that account's `CLAUDE_CONFIG_DIR`. Shipyard names accounts and directories only; Claude Code alone reads the
credentials inside them, and this module reads `claude auth status` output and settings key names, never a value.
"""

from __future__ import annotations

from collections.abc import Mapping
import contextlib
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import time
from typing import Any
from urllib.parse import urlsplit
import uuid

import yaml

from . import config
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
POLL_SECONDS = 2
WAIT_TIMEOUT_SECONDS = 3300
STDERR_TAIL_CHARS = 600
LAUNCH_PATH = "SHIPYARD_LAUNCH_PATH"
LINKED = ("settings.json", "CLAUDE.md", "agents", "hooks")
"""What a worker dir links from the primary, besides each skill; login, transcripts and plugins stay its own."""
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
    worker wait on its background subagents. When `SHIPYARD_LAUNCH_PATH` is set, the one pixi activation the
    server runs inside is undone: `PATH` becomes that value, the backups at the current `CONDA_SHLVL` are
    restored, the activation's own names are removed and `CONDA_SHLVL` drops by one.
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
    env["CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS"] = "0"
    env["SHIPYARD_CONFIG_ROOT"] = str(config_root)
    return env


def report() -> dict[str, Any]:
    """Login state of the primary account and every worker account, and what makes each worker ready.

    A worker is `ready` when, started with `worker_env`, it runs on its own claude.ai login as a seat no
    earlier account holds, `worker_setup` has linked the primary's files into it, and its user-level
    `settings.json` carries no `apiKeyHelper` and no auth name in `env`. Project and managed settings are not
    checked. `unidentified` names the claude.ai login, the primary's or the worker's own, that reports no email
    or organization, so its seat cannot be compared. A not-ready worker carries the `action` that fixes it and
    its `login_command`.
    """
    primary = _auth_status(dict(os.environ))
    primary_unidentified = _on_seat(primary) and not _identified(primary)
    seen = {_identity(primary): PRIMARY} if primary["logged_in"] and _identified(primary) else {}
    root = config.resolved_root()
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

    An entry the worker dir already holds is kept and reported, never replaced. The primary's user-scope MCP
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
        if target.exists() or target.is_symlink():
            kept.append(relative)
        else:
            target.symlink_to(primary / relative)
            linked.append(relative)
    env = worker_env(os.environ, account, config.resolved_root())
    held = _mcp_servers(account.config_dir / ".claude.json")
    added, held_own, skipped, failed = [], [], [], {}
    for server, definition in _user_mcp_servers(primary).items():
        if server in held:
            held_own.append(server)
            continue
        if not set(definition) <= PLAIN_MCP_FIELDS or _url_carries_credential(str(definition.get("url", ""))):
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
    of a second one. With `task`, `{phase, run_id, account}` (and `retry_of`) is appended to `worker_runs` in
    that task's ship state before this returns. A `retry_of` run that is itself a retry is refused.
    """
    if not prompt.strip():
        raise AccountError("prompt is required")
    if not Path(cwd).is_absolute() or not Path(cwd).is_dir():
        raise AccountError(f"cwd {cwd!r} is not an absolute path to a directory")
    if permission_mode not in PERMISSION_MODES:
        raise AccountError(f"permission_mode {permission_mode!r} is not one of {', '.join(PERMISSION_MODES)}")
    if not workers():
        raise AccountError("no worker account is configured: set accounts.workers, or dispatch in-process")
    bare = agent.removeprefix("sy:")
    binding = config.dispatch_binding(bare, model or None, effort or None)
    order = list(report()["ready"])
    if account:
        if account not in order:
            raise AccountError(f"account {account!r} is not a ready worker account; ready: {order}")
        order = order[order.index(account) :]
    if not order:
        raise AccountError("no worker account is ready: call `accounts` for the action, or dispatch in-process")
    resolved_cwd = str(Path(cwd).resolve())
    root = _runs_root()
    with locked(root / "launch"):
        if retry_of and _load_meta(_run_dir(retry_of)).get("retry_of"):
            raise AccountError(f"run {retry_of!r} is itself a retry: a lost retry goes to the user, not a third run")
        live = _live_run(root, agent, resolved_cwd)
        if live is not None:
            return {**_running(live), "already_running": True}
        state = _state_file(task) if task else None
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
            "remaining": list(order),
            "attempts": [],
        }
        _start_attempt(run, meta)
        if state is not None:
            entry = {"phase": _phase(bare), "run_id": run_id, "account": meta["attempts"][0]["account"]}
            if retry_of:
                entry["retry_of"] = retry_of
            _update_state(state, lambda runs: [*runs, entry])
    return _running(meta)


def result(run_id: str, wait_seconds: int = 0) -> dict[str, Any]:
    """The state of one launched run after waiting up to `wait_seconds` for its current attempt to exit.

    `running` carries a fresh `wait_command`. An attempt that stopped on a confirmed usage limit (API status
    429 and the transcript's last assistant record `usage_limit_reached`) is restarted on the next account and
    the run stays `running`; `exhausted` means every remaining account was limited. `lost` is a process gone
    with no exit recorded. Every finished attempt is written to the run's `worker_runs` entry.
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
        if not exit_file.exists():
            _finish(run, meta, attempt, attempt["session_id"])
            return {"status": "lost", **base, "note": "The worker's process is gone and it recorded no exit."}
        out = _parse_output(run / f"stdout.{n}.json")
        session_id, transcript = _finish(run, meta, attempt, str(out.get("session_id") or attempt["session_id"]))
        if _usage_limited(out, transcript):
            if not meta["remaining"]:
                return {"status": "exhausted", **base}
            _start_attempt(run, meta)
            attempts = [a["account"] for a in meta["attempts"]]
            return {**_running(meta), "attempts": attempts, "failed_over_to": attempts[-1]}
        stderr_file = run / f"stderr.{n}.log"
        stderr = stderr_file.read_text(encoding="utf-8", errors="replace") if stderr_file.is_file() else ""
        exit_text = exit_file.read_text(encoding="utf-8").strip()
        return {
            "status": "done",
            **base,
            "result": out.get("result", ""),
            "is_error": bool(out.get("is_error", True)),
            "exit_code": int(exit_text) if exit_text.lstrip("-").isdigit() else -1,
            "session_id": session_id,
            "transcript": transcript,
            "models": sorted(out.get("modelUsage") or {}),
            "total_cost_usd": out.get("total_cost_usd"),
            "permission_denials": len(out.get("permission_denials") or []),
            "stderr_tail": stderr[-STDERR_TAIL_CHARS:],
        }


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


def _start_attempt(run: Path, meta: dict[str, Any]) -> None:
    account = _account(meta["remaining"].pop(0))
    n = len(meta["attempts"]) + 1
    session_id = str(uuid.uuid4())
    command = ["claude", "-p", "--agent", meta["agent"], "--plugin-dir", str(config.plugin_root())]
    command += ["--session-id", session_id]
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
    started = _start_time(process.pid)
    meta["attempts"].append({"account": account.name, "pid": process.pid, "started": started, "session_id": session_id})
    atomic_write(run / "meta.json", json.dumps(meta, indent=2) + "\n")


def _finish(run: Path, meta: dict[str, Any], attempt: dict[str, Any], session_id: str) -> tuple[str, str]:
    """Record `attempt`'s session and transcript once, in the run's meta.json and the task's ship state; return both."""
    transcript = _transcript(_account(attempt["account"]).config_dir, session_id)
    if "finished" not in attempt:
        attempt["finished"] = {"account": attempt["account"], "session_id": session_id, "transcript": transcript}
        if meta["task"]:
            _record_attempt(meta, attempt["finished"])
        atomic_write(run / "meta.json", json.dumps(meta, indent=2) + "\n")
    return session_id, transcript


def _running(meta: dict[str, Any]) -> dict[str, Any]:
    attempt = meta["attempts"][-1]
    n = len(meta["attempts"])
    run = _runs_root() / meta["run_id"]
    script = config.plugin_root() / "scripts" / "worker_wait.sh"
    wait = [str(script), str(run), str(n), str(attempt["pid"]), str(WAIT_TIMEOUT_SECONDS)]
    return {
        "status": "running",
        "run_id": meta["run_id"],
        "account": attempt["account"],
        "wait_command": "bash " + shlex.join(wait),
        "message_address": _message_address(run, n, _account(attempt["account"]).config_dir),
    }


def _message_address(run: Path, n: int, config_dir: Path) -> str:
    """Attempt `n`'s SendMessage address, from Claude Code's undocumented session record: "" until it is readable."""
    try:
        pid = int((run / f"pid.{n}").read_text(encoding="utf-8"))
        record = json.loads((config_dir / "sessions" / f"{pid}.json").read_text(encoding="utf-8"))
        socket = record["messagingSocketPath"]
        return f"uds:{socket}" if record["pid"] == pid and isinstance(socket, str) and socket else ""
    except (OSError, ValueError, KeyError, TypeError):
        return ""


def _live_run(root: Path, agent: str, cwd: str) -> dict[str, Any] | None:
    for meta_file in root.glob("*/meta.json"):
        meta = json.loads(meta_file.read_text(encoding="utf-8"))
        if (meta["agent"], meta["cwd"]) != (agent, cwd) or not meta["attempts"]:
            continue
        if not (meta_file.parent / f"exit.{len(meta['attempts'])}").exists() and _alive(meta["attempts"][-1]):
            return meta
    return None


def _alive(attempt: dict[str, Any]) -> bool:
    """The attempt's wrapper still runs: its pid exists, is not a zombie, and started when recorded."""
    pid = int(attempt["pid"])
    with contextlib.suppress(ChildProcessError):
        os.waitpid(pid, os.WNOHANG)
    done = subprocess.run(["ps", "-p", str(pid), "-o", "stat="], capture_output=True, text=True, check=False)
    if done.returncode != 0 or done.stdout.strip().startswith("Z"):
        return False
    return _start_time(pid) == attempt["started"]


def _start_time(pid: int) -> str:
    done = subprocess.run(["ps", "-p", str(pid), "-o", "lstart="], capture_output=True, text=True, check=False)
    return " ".join(done.stdout.split())


def _usage_limited(out: dict[str, Any], transcript: str) -> bool:
    if out.get("api_error_status") != USAGE_LIMIT_STATUS or not transcript:
        return False
    last = None
    with Path(transcript).open(encoding="utf-8") as lines:
        for line in lines:
            with contextlib.suppress(json.JSONDecodeError):
                record = json.loads(line)
                if isinstance(record, dict) and record.get("type") == "assistant":
                    last = record
    return last is not None and last.get("apiError") == USAGE_LIMIT_ERROR


def _record_attempt(meta: dict[str, Any], finished: dict[str, str]) -> None:
    def add(runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
        entry = next((r for r in runs if r.get("run_id") == meta["run_id"]), None)
        if entry is None:
            raise AccountError(f"worker_runs in {meta['task']}'s ship state has no entry for run {meta['run_id']}")
        entry["attempts"] = [*entry.get("attempts", []), finished]
        return runs

    _update_state(_state_file(meta["task"]), add)


def _update_state(state: Path, change: Any) -> None:
    with locked(state):
        loaded = yaml.safe_load(state.read_text(encoding="utf-8"))
        if not isinstance(loaded, dict):
            raise AccountError(f"ship state at {state} is not a mapping")
        loaded["worker_runs"] = change(list(loaded.get("worker_runs") or []))
        atomic_write(state, yaml.safe_dump(loaded, sort_keys=False))


def _state_file(task: str) -> Path:
    state = config.scratch_dir(task) / "ship-state.yaml"
    if not state.is_file():
        raise AccountError(f"no ship state for task {task!r} at {state}")
    return state


def _phase(bare_agent: str) -> str:
    return bare_agent.removeprefix("ship-").upper()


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
    status = json.loads(done.stdout)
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
    loaded = json.loads(settings.read_text(encoding="utf-8"))
    env = loaded.get("env") or {}
    return (["apiKeyHelper"] if "apiKeyHelper" in loaded else []) + sorted(n for n in env if n in AUTH_NAMES)


def _action(row: dict[str, Any], on_seat: bool) -> str:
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
    if row["settings_override"] == ["settings.json"] and not (claude_config_dir() / "settings.json").is_file():
        return (
            f"create the primary account's user settings.json in {claude_config_dir()}, then call `worker_setup` "
            f"with name {row['name']!r}"
        )
    if not row["set_up"] or row["settings_override"] == ["settings.json"]:
        return f"call `worker_setup` with name {row['name']!r}"
    return f"remove {', '.join(row['settings_override'])} from {row['config_dir']}/settings.json"


def _missing_links(config_dir: Path) -> list[str]:
    """Each primary entry a worker dir should link to and does not, as a path relative to the config dir."""
    primary = claude_config_dir()
    skills_dir = primary / "skills"
    skills = sorted(f"skills/{p.name}" for p in skills_dir.glob("[!.]*")) if skills_dir.is_dir() else []
    wanted = [name for name in LINKED if (primary / name).exists()] + skills
    return [r for r in wanted if (config_dir / r).resolve() != (primary / r).resolve()]


def _user_mcp_servers(primary: Path) -> dict[str, dict[str, Any]]:
    # Claude Code keeps `.claude.json` inside a set config dir, and in the home directory otherwise.
    return _mcp_servers((primary if os.environ.get("CLAUDE_CONFIG_DIR") else Path.home()) / ".claude.json")


def _mcp_servers(state: Path) -> dict[str, dict[str, Any]]:
    return json.loads(state.read_text(encoding="utf-8")).get("mcpServers", {}) if state.is_file() else {}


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
