"""Worker accounts against a fake `claude` on `PATH`: readiness, the worker environment, launch, retry, liveness and
the usage roll-up."""

from __future__ import annotations

from collections.abc import Callable, Iterator
import contextlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import threading
import time

import mcp
import pytest
import yaml

from sy_tools import accounts, config, dispatch_check, server, usage

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
FAKE_CLAUDE = """#!/usr/bin/env bash
if [[ "$1" == auth ]]; then dir="${CLAUDE_CONFIG_DIR:-$HOME}"; env | cut -d= -f1 | sort > "$dir/auth-env-names"
    if [[ -e "$dir/auth-stderr" ]]; then cat "$dir/auth-stderr" >&2; fi; cat "$dir/status.json"; exit 0; fi
if [[ "$1" == mcp ]]; then if [[ "$5" == refused ]]; then echo "no such transport" >&2; exit 1; fi; exit 0; fi
echo $$ > "$CLAUDE_CONFIG_DIR/pid"
env | cut -d= -f1 | sort > "$CLAUDE_CONFIG_DIR/env-names"
printf '%s\\n' "$@" > "$CLAUDE_CONFIG_DIR/argv"
printf '%s\\n%s\\n' "$SHIPYARD_CONFIG_ROOT" "$CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS" > "$CLAUDE_CONFIG_DIR/env-values"
if [[ -e "$CLAUDE_CONFIG_DIR/sleep" ]]; then sleep "$(cat "$CLAUDE_CONFIG_DIR/sleep")"; fi
cat "$CLAUDE_CONFIG_DIR/out.json"
"""
LIMIT_RECORD = {
    "parentUuid": "u0",
    "isSidechain": False,
    "type": "assistant",
    "uuid": "u1",
    "timestamp": "2026-01-01T00:00:00.000Z",
    "message": {
        "id": "m1",
        "model": "<synthetic>",
        "role": "assistant",
        "type": "message",
        "stop_reason": "stop_sequence",
        "content": [{"type": "text", "text": "limit reached"}],
    },
    "requestId": "r1",
    "apiError": "usage_limit_reached",
    "apiErrorParams": {"rate_limit_info": {"status": "rejected", "rateLimitType": "seven_day"}},
    "error": "rate_limit",
    "isApiErrorMessage": True,
    "apiErrorStatus": 429,
    "apiErrorType": "rate_limit_error",
    "sessionId": "s-limited",
}
"""A real interactive usage-limit record's shape, every value replaced."""
LIMITED_OUT = {"is_error": True, "api_error_status": 429, "result": "limit", "session_id": "s-limited"}
AUTH_SENTINELS = {"ANTHROPIC_API_KEY": "x", "CLAUDE_CODE_SESSION_ID": "x", "CLAUDE_PROJECT_DIR": str(PLUGIN_ROOT)}


def _seat(
    root: Path, name: str, email: str | None, out: dict | None = None, *, logged_in: bool = True
) -> accounts.Account:
    home = root / name
    home.mkdir()
    status = {"loggedIn": logged_in, "authMethod": "claude.ai", "email": email, "orgId": email and "org-1"}
    (home / "status.json").write_text(json.dumps(status))
    (home / "out.json").write_text(json.dumps(out or {}))
    (home / "settings.json").write_text("{}")
    return accounts.Account(name, home)


def _transcript(account: accounts.Account, session_id: str, *records: dict) -> Path:
    path = account.config_dir / "projects" / "p" / f"{session_id}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in records))
    return path


def _meta(root: Path, run_id: str) -> dict:
    return json.loads((root / "workers" / run_id / "meta.json").read_text())


@pytest.fixture
def seats(tmp_path, monkeypatch) -> Iterator[tuple[Path, list[accounts.Account]]]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "claude").write_text(FAKE_CLAUDE)
    (bin_dir / "claude").chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}:/usr/bin:/bin")
    monkeypatch.delenv("SHIPYARD_LAUNCH_PATH", raising=False)
    for name, value in AUTH_SENTINELS.items():
        monkeypatch.setenv(name, value)
    primary = _seat(tmp_path, "primary", "a@x")
    configured: list[accounts.Account] = []

    def scratch(identifier: str) -> Path:
        (tmp_path / identifier).mkdir(exist_ok=True)
        return tmp_path / identifier

    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(primary.config_dir))
    monkeypatch.setattr(accounts, "workers", lambda: configured)
    monkeypatch.setattr(accounts.config, "scratch_dir", scratch)
    monkeypatch.setattr(
        accounts.config, "dispatch_binding", lambda name, model, effort: {"model": "opus", "effort": "high"}
    )
    yield tmp_path, configured
    for meta_file in (tmp_path / "workers").glob("*/meta.json"):
        for attempt in json.loads(meta_file.read_text())["attempts"]:
            if "pid" in attempt:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(attempt["pid"], signal.SIGKILL)


def _wait_exit(root: Path, run_id: str, attempt: int) -> None:
    deadline = time.monotonic() + 20
    while not (root / "workers" / run_id / f"exit.{attempt}").exists():
        assert time.monotonic() < deadline, f"attempt {attempt} of {run_id} never exited"
        time.sleep(0.05)


def _wait_gone(pid: int) -> None:
    deadline = time.monotonic() + 10
    while subprocess.run(["ps", "-p", str(pid), "-o", "stat="], capture_output=True, text=True).stdout.strip()[
        :1
    ] not in ("Z", ""):
        assert time.monotonic() < deadline, f"killed process {pid} never died"
        time.sleep(0.05)


def _worker_pid(root: Path, run_id: str) -> int:
    """The run's own worker process, once the fake `claude` has started in it."""
    [account] = [a["account"] for a in _meta(root, run_id)["attempts"]]
    deadline = time.monotonic() + 10
    while not (root / account / "pid").exists():
        assert time.monotonic() < deadline, "the worker never started"
        time.sleep(0.05)
    return int((root / "workers" / run_id / "pid.1").read_text())


def _kill_the_wrapper_alone(root: Path, run_id: str) -> tuple[int, int]:
    wrapper, worker = _meta(root, run_id)["attempts"][0]["pid"], _worker_pid(root, run_id)
    os.kill(wrapper, signal.SIGKILL)
    _wait_gone(wrapper)
    return wrapper, worker


def _fail_writes(monkeypatch: pytest.MonkeyPatch, fails: Callable[[Path, str], bool]) -> None:
    real = accounts.atomic_write

    def write(path: Path, text: str) -> None:
        if fails(path, text):
            raise OSError("disk full")
        real(path, text)

    monkeypatch.setattr(accounts, "atomic_write", write)


def _lose(root: Path, run_id: str) -> None:
    """Kill a run's whole process group and read it as `lost`."""
    pid = _meta(root, run_id)["attempts"][0]["pid"]
    os.killpg(pid, signal.SIGKILL)
    _wait_gone(pid)
    assert accounts.result(run_id)["status"] == "lost"


def _limited_seat(root: Path, name: str) -> accounts.Account:
    seat = _seat(root, name, f"{name}@x", {**LIMITED_OUT, "session_id": f"s-{name}"})
    _transcript(seat, f"s-{name}", LIMIT_RECORD)
    return seat


def _sleeping_seat(root: Path, name: str) -> accounts.Account:
    seat = _seat(root, name, f"{name}@x")
    (seat.config_dir / "sleep").write_text("30")
    return seat


def _state(root: Path, task: str = "TASK-1") -> Path:
    (root / task).mkdir(exist_ok=True)
    state = root / task / "ship-state.yaml"
    state.write_text(yaml.safe_dump({"task": task, "worker_runs": []}))
    return state


def test_worker_env_strips_the_session_and_auth_names_and_leaves_an_unmarked_activation_alone():
    outer = {
        "PATH": "/pixi/bin:/usr/bin",
        "CONDA_SHLVL": "1",
        "PIXI_PROJECT_ROOT": "/p",
        "HOME": "/h",
        **{n: "x" for n in (*accounts.SESSION_NAMES, *accounts.AUTH_NAMES)},
    }
    env = accounts.worker_env(outer, accounts.Account("w", Path("/cfg/w")), Path("/repo"))
    assert not set(env) & {*accounts.SESSION_NAMES, *accounts.AUTH_NAMES}, env
    assert env["CLAUDE_CONFIG_DIR"] == "/cfg/w" and env["SHIPYARD_CONFIG_ROOT"] == "/repo", env
    assert env["CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS"] == "0", env
    assert (env["PATH"], env["CONDA_SHLVL"], env["PIXI_PROJECT_ROOT"]) == ("/pixi/bin:/usr/bin", "1", "/p"), env
    assert "PATH" in outer and "ANTHROPIC_API_KEY" in outer, "the caller's mapping is never changed"
    assert env[accounts.PARENT_ADDRESS] == "uds:x", env
    bare = {k: v for k, v in outer.items() if k != "CLAUDE_CODE_MESSAGING_SOCKET"}
    assert accounts.PARENT_ADDRESS not in accounts.worker_env(bare, accounts.Account("w", Path("/c")), Path("/r"))


@pytest.mark.parametrize(
    ("outer", "plugins"),
    [
        ({"CLAUDE_CONFIG_DIR": "/parent"}, "/parent/plugins"),
        ({"CLAUDE_CONFIG_DIR": "/parent", "CLAUDE_CODE_PLUGIN_CACHE_DIR": "/shared"}, "/shared"),
        ({}, str(Path.home() / ".claude" / "plugins")),
    ],
)
def test_worker_env_shares_the_parents_plugin_folder_and_turns_claude_ai_connectors_off(outer, plugins):
    env = accounts.worker_env(outer, accounts.Account("w", Path("/cfg/w")), Path("/repo"))
    assert (env["CLAUDE_CODE_PLUGIN_CACHE_DIR"], env["ENABLE_CLAUDEAI_MCP_SERVERS"]) == (plugins, "false"), env


@pytest.mark.parametrize(
    ("outer", "expected"),
    [
        (
            {
                "CONDA_SHLVL": "1",
                "CONDA_PREFIX": "/pixi",
                "CONDA_DEFAULT_ENV": "default",
                "PIXI_EXE": "/b/pixi",
                "INIT_CWD": "/w",
            },
            {"CONDA_SHLVL": "0"},
        ),
        (
            {
                "CONDA_SHLVL": "2",
                "CONDA_PREFIX": "/pixi",
                "CONDA_DEFAULT_ENV": "default",
                "PIXI_EXE": "/b/pixi",
                "CONDA_ENV_SHLVL_2_CONDA_PREFIX": "/outer",
                "CONDA_ENV_SHLVL_2_CONDA_DEFAULT_ENV": "outer",
            },
            {"CONDA_SHLVL": "1", "CONDA_PREFIX": "/outer", "CONDA_DEFAULT_ENV": "outer"},
        ),
    ],
)
def test_worker_env_undoes_the_one_pixi_activation_the_launcher_marked(outer, expected):
    marked = {**outer, "PATH": "/pixi/bin:/usr/bin", "SHIPYARD_LAUNCH_PATH": "/usr/bin", "HOME": "/h"}
    env = accounts.worker_env(marked, accounts.Account("w", Path("/cfg/w")), Path("/repo"))
    kept = {k: v for k, v in env.items() if k.startswith(("CONDA", "PIXI", "INIT_CWD"))}
    assert kept == expected, env
    assert env["PATH"] == "/usr/bin" and "SHIPYARD_LAUNCH_PATH" not in env, env


def test_a_worker_on_an_earlier_seat_or_logged_out_is_not_ready_and_carries_a_login_command(seats):
    root, configured = seats
    configured += [_seat(root, "same", "a@x"), _seat(root, "out", "c@x", logged_in=False), _seat(root, "ok", "b@x")]
    report = accounts.report()
    assert report["ready"] == ["ok"], report
    same, out, _ = report["workers"]
    assert same["same_seat_as"] == "primary" and "claude auth login" in same["login_command"], same
    assert "claude auth login" in out["action"], out
    assert report["action"].index("same:") < report["action"].index("out:"), "actions follow the configured order"


def test_an_unset_config_dir_is_the_home_login_and_its_mcp_servers_not_the_default_dir(seats, monkeypatch):
    root, configured = seats
    home = root / "home"
    (home / ".claude").mkdir(parents=True)
    monkeypatch.delenv("CLAUDE_CONFIG_DIR")
    monkeypatch.setenv("HOME", str(home))
    status = {"loggedIn": True, "authMethod": "claude.ai", "email": "a@x", "orgId": "org-1"}
    (home / "status.json").write_text(json.dumps(status))
    (home / ".claude/status.json").write_text(json.dumps({**status, "email": None, "orgId": None}))
    docs = {"docs": {"type": "http", "url": "https://docs.example"}}
    (home / ".claude.json").write_text(json.dumps({"mcpServers": docs}))
    (home / ".claude/.claude.json").write_text("{}")
    configured.append(_seat(root, "w", "a@x"))
    row = accounts.report()["workers"][0]
    assert row["same_seat_as"] == "primary" and not row["ready"], row
    assert accounts.setup("w")["mcp_added"] == ["docs"]


def test_an_unidentified_primary_makes_every_worker_not_ready_unless_it_is_not_on_a_seat(seats):
    root, configured = seats
    configured.append(_seat(root, "w", "b@x"))
    status_file = root / "primary" / "status.json"
    status = {"loggedIn": True, "authMethod": "claude.ai", "email": None, "orgId": None}
    status_file.write_text(json.dumps(status))
    row = accounts.report()["workers"][0]
    assert (row["ready"], row["unidentified"]) == (False, "primary"), row
    assert f"for primary: run `CLAUDE_CONFIG_DIR={root / 'primary'} claude auth login`" in row["action"], row
    status_file.write_text(json.dumps({**status, "authMethod": "api_key"}))
    assert accounts.report()["ready"] == ["w"]


def test_an_unidentified_worker_is_not_ready_and_does_not_block_the_next(seats):
    root, configured = seats
    configured += [_seat(root, "blank", None), _seat(root, "ok", "b@x")]
    report = accounts.report()
    assert report["ready"] == ["ok"], report
    row = report["workers"][0]
    assert (row["unidentified"], row["same_seat_as"]) == ("blank", ""), row
    assert f"for blank: run `{row['login_command']}`" in row["action"], row


@pytest.mark.parametrize("settings", [{"apiKeyHelper": "helper"}, {"env": {"ANTHROPIC_API_KEY": "k"}}])
def test_settings_that_outrank_the_login_make_a_worker_not_ready(seats, settings):
    root, configured = seats
    worker = _seat(root, "w", "b@x")
    (worker.config_dir / "settings.json").write_text(json.dumps(settings))
    configured.append(worker)
    row = accounts.report()["workers"][0]
    assert not row["ready"] and row["settings_override"] == [next(iter(settings.get("env", settings)))], row


@pytest.mark.parametrize("linked", [False, True])
def test_a_helper_login_is_sent_to_its_settings_not_to_a_login(seats, linked):
    root, configured = seats
    worker = _seat(root, "w", "b@x")
    (worker.config_dir / "status.json").write_text(json.dumps({"loggedIn": True, "authMethod": "api_key_helper"}))
    settings = worker.config_dir / "settings.json"
    if linked:
        settings.unlink()
        settings.symlink_to(root / "primary" / "settings.json")
    settings.write_text(json.dumps({"apiKeyHelper": "helper"}))
    configured.append(worker)
    action = accounts.report()["workers"][0]["action"]
    if linked:
        assert "replace the link" in action and str(settings) in action and "apiKeyHelper" in action, action
    else:
        assert action == f"remove apiKeyHelper from {settings}", action


def test_a_worker_row_on_the_sessions_own_config_dir_is_never_ready(seats):
    root, configured = seats
    (root / "alias").symlink_to(root / "primary")
    configured.append(accounts.Account("own", root / "alias"))
    own = accounts.report()["workers"][0]
    assert not own["ready"] and "login_command" not in own, own
    assert "config_dir" in own["action"] and "another directory" in own["action"], own


def test_an_unreadable_auth_status_names_the_config_dir_and_carries_the_stderr(seats):
    root, configured = seats
    worker = _seat(root, "w", "b@x")
    (worker.config_dir / "status.json").write_text("")
    (worker.config_dir / "auth-stderr").write_text("cannot reach the keychain")
    configured.append(worker)
    with pytest.raises(accounts.AccountError, match="cannot reach the keychain") as refused:
        accounts.report()
    assert str(worker.config_dir) in str(refused.value), refused.value


@pytest.mark.parametrize("name", ["settings.json", ".claude.json"])
def test_a_corrupt_worker_file_is_named(seats, name):
    root, configured = seats
    worker = _seat(root, "w", "b@x")
    (worker.config_dir / name).write_text("{not json")
    configured.append(worker)
    with pytest.raises(accounts.AccountError) as refused:
        accounts.report()
    assert str(worker.config_dir / name) in str(refused.value), refused.value


def test_setup_replaces_a_dangling_link(seats):
    root, configured = seats
    worker = _seat(root, "w", "b@x")
    (worker.config_dir / "settings.json").unlink()
    (worker.config_dir / "settings.json").symlink_to(root / "nowhere.json")
    configured.append(worker)
    row = accounts.setup("w")
    assert (row["linked"], row["kept_own"]) == (["settings.json"], []), row
    assert accounts.report()["ready"] == ["w"]


def test_report_reads_auth_status_under_the_worker_environment(seats):
    root, configured = seats
    configured.append(_seat(root, "w", "b@x"))
    accounts.report()
    names = set((root / "w" / "auth-env-names").read_text().split())
    assert not names & set(AUTH_SENTINELS), names
    assert "ANTHROPIC_API_KEY" in (root / "primary" / "auth-env-names").read_text(), "the primary keeps the session env"


def test_a_report_that_background_work_talked_over_comes_back_in_earlier_results(seats):
    root, configured = seats
    out = {"is_error": False, "result": "noted", "earlier_results": ["STATUS: done"], "session_id": "s1"}
    configured.append(_seat(root, "w", "b@x", out))
    started = accounts.launch("sy:ship-gate", "brief", str(root))
    done = accounts.result(started["run_id"], wait_seconds=20)
    assert (done["status"], done["result"], done["earlier_results"]) == ("done", "noted", ["STATUS: done"])


def test_a_report_survives_a_usage_limit_that_hits_a_later_turn(seats):
    root, configured = seats
    configured.append(_seat(root, "w", "b@x", {**LIMITED_OUT, "earlier_results": ["STATUS: done"]}))
    _transcript(configured[0], "s-limited", LIMIT_RECORD)
    started = accounts.launch("sy:ship-gate", "brief", str(root))
    read = accounts.result(started["run_id"], wait_seconds=20)
    assert (read["status"], read["earlier_results"]) == ("limited", ["STATUS: done"])


def test_launch_starts_the_worker_in_a_stripped_environment_on_the_parent_config_root(seats):
    root, configured = seats
    configured.append(_seat(root, "w", "b@x", {"is_error": False, "result": "no status block", "session_id": "s1"}))
    other_checkout = root / "elsewhere"
    other_checkout.mkdir()
    started = accounts.launch("sy:ship-gate", "brief", str(other_checkout))
    done = accounts.result(started["run_id"], wait_seconds=20)
    assert (done["status"], done["is_error"], done["exit_code"], done["result"]) == (
        "done",
        False,
        0,
        "no status block",
    )
    assert "earlier_results" not in done
    names = set((root / "w" / "env-names").read_text().split())
    assert not names & {*accounts.SESSION_NAMES, *accounts.AUTH_NAMES}, names
    config_root, ceiling = (root / "w" / "env-values").read_text().split()
    assert (config_root, ceiling) == (str(config.resolved_root()), "0")
    assert config_root != str(other_checkout)
    argv = (root / "w" / "argv").read_text().split()
    session_id = _meta(root, started["run_id"])["attempts"][0]["session_id"]
    assert argv[argv.index("--session-id") + 1] == session_id, argv


def test_the_recorded_pid_is_the_workers_own_under_a_bash_without_bashpid(seats):
    root, configured = seats
    configured.append(_seat(root, "w", "b@x", {"is_error": False, "result": "ok"}))
    shim = root / "bin" / "bash"
    shim.write_text(
        '#!/bin/bash\nif [[ "$1" == -c ]]; then exec /bin/bash -c "unset BASHPID; $2" "${@:3}"; fi\n'
        'exec /bin/bash "$@"\n'
    )
    shim.chmod(0o755)
    started = accounts.launch("sy:ship-gate", "brief", str(root))
    _wait_exit(root, started["run_id"], 1)
    recorded = (root / "workers" / started["run_id"] / "pid.1").read_text()
    assert recorded == (root / "w" / "pid").read_text(), recorded


def test_launch_with_a_task_records_the_run_and_a_second_launch_returns_the_live_one(seats):
    root, configured = seats
    worker = _seat(root, "w", "b@x", {"is_error": False, "result": "ok"})
    (worker.config_dir / "sleep").write_text("30")
    configured.append(worker)
    state = _state(root)
    first = accounts.launch("sy:ship-gate", "brief", str(root), task="TASK-1")
    runs = yaml.safe_load(state.read_text())["worker_runs"]
    assert runs == [{"phase": "GATE", "run_id": first["run_id"], "account": "w"}], runs
    assert first["wait_command"].endswith(f"{_meta(root, first['run_id'])['attempts'][0]['pid']} 3300"), first
    again = accounts.launch("sy:ship-gate", "brief", str(root), task="TASK-1")
    assert (again["run_id"], again["already_running"]) == (first["run_id"], True), again
    assert len(yaml.safe_load(state.read_text())["worker_runs"]) == 1


def test_a_live_run_is_attached_to_after_its_account_stops_being_ready(seats):
    root, configured = seats
    configured.append(_sleeping_seat(root, "w"))
    first = accounts.launch("sy:ship-gate", "brief", str(root))
    (root / "w" / "status.json").write_text(json.dumps({"loggedIn": False}))
    again = accounts.launch("sy:ship-gate", "brief", str(root))
    assert (again["run_id"], again["already_running"]) == (first["run_id"], True), again


def test_a_failed_state_write_starts_nothing_and_attaching_repairs_a_lost_entry(seats, monkeypatch):
    root, configured = seats
    configured.append(_sleeping_seat(root, "w"))
    state = _state(root)
    with monkeypatch.context() as broken:
        _fail_writes(broken, lambda path, _: path == state)
        with pytest.raises(OSError, match="disk full"):
            accounts.launch("sy:ship-gate", "brief", str(root), task="TASK-1")
    [failed] = [json.loads(m.read_text()) for m in (root / "workers").glob("*/meta.json")]
    assert "pid" not in failed["attempts"][0], failed
    started = accounts.launch("sy:ship-gate", "brief", str(root), task="TASK-1")
    assert "already_running" not in started and started["run_id"] != failed["run_id"], started
    entry = {"phase": "GATE", "run_id": started["run_id"], "account": "w"}
    assert yaml.safe_load(state.read_text())["worker_runs"] == [entry]

    state.write_text(yaml.safe_dump({"task": "TASK-1"}))
    with monkeypatch.context() as broken:
        _fail_writes(broken, lambda path, _: path == state)
        with pytest.raises(accounts.AccountError, match=rf"{started['run_id']} on w still runs.*disk full"):
            accounts.launch("sy:ship-gate", "brief", str(root), task="TASK-1")
    attached = accounts.launch("sy:ship-gate", "brief", str(root), task="TASK-1")
    assert (attached["run_id"], attached["already_running"]) == (started["run_id"], True), attached
    assert yaml.safe_load(state.read_text())["worker_runs"] == [entry]
    state.write_text(yaml.safe_dump({"task": "TASK-1"}))
    _lose(root, attached["run_id"])
    repaired = yaml.safe_load(state.read_text())["worker_runs"][0]
    assert repaired["run_id"] == attached["run_id"] and len(repaired["attempts"]) == 1, "the end repairs the entry too"


def test_a_worker_whose_pid_cannot_be_recorded_is_killed_and_its_run_reads_as_lost(seats, monkeypatch):
    root, configured = seats
    configured.append(_sleeping_seat(root, "w"))
    state = _state(root)
    with monkeypatch.context() as broken:
        _fail_writes(broken, lambda path, text: path.name == "meta.json" and '"pid"' in text)
        with pytest.raises(OSError, match="disk full"):
            accounts.launch("sy:ship-gate", "brief", str(root), task="TASK-1")
    [entry] = yaml.safe_load(state.read_text())["worker_runs"]
    session_id = _meta(root, entry["run_id"])["attempts"][0]["session_id"]
    deadline = time.monotonic() + 10
    while session_id in subprocess.run(["ps", "-ww", "-e", "-o", "args="], capture_output=True, text=True).stdout:
        assert time.monotonic() < deadline, "the worker survived a launch that raised"
        time.sleep(0.05)
    assert accounts.result(entry["run_id"])["status"] == "lost"


def test_a_worker_whose_pid_was_never_recorded_still_blocks_a_launch(seats):
    root, configured = seats
    configured.append(_sleeping_seat(root, "w"))
    first = accounts.launch("sy:ship-build", "brief", str(root))
    worker = _worker_pid(root, first["run_id"])
    meta = _meta(root, first["run_id"])
    wrapper = meta["attempts"][0].pop("pid")
    (root / "workers" / first["run_id"] / "meta.json").write_text(json.dumps(meta))
    try:
        with pytest.raises(accounts.AccountError, match=rf"worker process {worker} "):
            accounts.launch("sy:ship-build", "brief", str(root))
    finally:
        os.killpg(wrapper, signal.SIGKILL)


@pytest.mark.parametrize("launcher_alive", [True, False])
def test_a_launch_of_another_agent_beside_a_live_worker_is_refused(seats, launcher_alive):
    root, configured = seats
    configured += [_sleeping_seat(root, "w"), _seat(root, "second", "c@x")]
    build = accounts.launch("sy:ship-build", "brief", str(root))
    worker = _worker_pid(root, build["run_id"])
    if not launcher_alive:
        _kill_the_wrapper_alone(root, build["run_id"])
    with pytest.raises(accounts.AccountError, match=rf"worker process {worker} of run {build['run_id']}"):
        accounts.launch("sy:ship-gate", "brief", str(root))
    elsewhere = root / "elsewhere"
    elsewhere.mkdir()
    assert accounts.launch("sy:ship-gate", "brief", str(elsewhere))["status"] == "running"


def test_a_running_worker_outlives_its_accounts_removal_from_the_configuration(seats):
    root, configured = seats
    configured.append(_sleeping_seat(root, "w"))
    started = accounts.launch("sy:ship-gate", "brief", str(root))
    configured.clear()
    assert accounts.result(started["run_id"])["status"] == "running"
    assert accounts.launch("sy:ship-gate", "brief", str(root))["already_running"]
    _lose(root, started["run_id"])


def test_a_retry_skips_limited_accounts_and_two_losses_stop_the_chain(seats):
    root, configured = seats
    configured += [_limited_seat(root, "first"), _sleeping_seat(root, "second")]
    state = _state(root)
    run = accounts.launch("sy:ship-build", "brief", str(root), task="TASK-1")
    assert accounts.result(run["run_id"], wait_seconds=20)["status"] == "limited"
    with pytest.raises(accounts.AccountError, match="usage limit"):
        accounts.launch("sy:ship-build", "brief", str(root), account="first", retry_of=run["run_id"])
    for _ in range(2):
        run = accounts.launch("sy:ship-build", "brief", str(root), task="TASK-1", retry_of=run["run_id"])
        assert run["account"] == "second", run
        _lose(root, run["run_id"])
    with pytest.raises(accounts.AccountError, match="two runs"):
        accounts.launch("sy:ship-build", "brief", str(root), task="TASK-1", retry_of=run["run_id"])
    runs = yaml.safe_load(state.read_text())["worker_runs"]
    assert [(r["phase"], r["account"], "retry_of" in r) for r in runs] == [
        ("BUILD", "first", False),
        ("BUILD", "second", True),
        ("BUILD", "second", True),
    ], runs


def test_a_retry_of_a_run_with_no_recorded_end_is_refused(seats):
    root, configured = seats
    configured.append(_seat(root, "w", "b@x", {"is_error": True, "result": ""}))
    first = accounts.launch("sy:ship-gate", "brief", str(root))
    _wait_exit(root, first["run_id"], 1)
    with pytest.raises(accounts.AccountError, match="worker_result"):
        accounts.launch("sy:ship-gate", "brief", str(root), retry_of=first["run_id"])


def test_no_launch_starts_beside_a_worker_that_outlived_its_wrapper(seats):
    root, configured = seats
    configured.append(_sleeping_seat(root, "w"))
    first = accounts.launch("sy:ship-build", "brief", str(root))
    wrapper, worker = _kill_the_wrapper_alone(root, first["run_id"])
    read = accounts.result(first["run_id"])
    assert read["status"] == "lost" and str(worker) in read["note"], read
    launched = _meta(root, first["run_id"])["attempts"][0]
    assert "finished" not in launched, "no end is recorded while the worker still writes"
    for retry_of in ("", first["run_id"]):
        with pytest.raises(accounts.AccountError, match=rf"worker_wait\.sh \S+ 1 {worker} "):
            accounts.launch("sy:ship-build", "brief", str(root), retry_of=retry_of)
    os.kill(worker, 0)
    os.killpg(wrapper, signal.SIGKILL)
    _wait_gone(worker)
    with pytest.raises(accounts.AccountError, match="worker_result"):
        accounts.launch("sy:ship-build", "brief", str(root), retry_of=first["run_id"])
    late = {"type": "assistant", "effort": "high", "message": {"model": "claude-x"}}
    transcript = _transcript(configured[0], launched["session_id"], late)
    assert accounts.result(first["run_id"])["status"] == "lost"
    assert [row["models_served"] for row in dispatch_check.mismatches(transcript)[0]] == [["claude-x"]]
    assert accounts.launch("sy:ship-build", "brief", str(root), retry_of=first["run_id"])["status"] == "running"


@pytest.mark.parametrize("limited", [False, True])
def test_a_worker_that_finishes_after_its_launcher_died_keeps_its_result(seats, limited):
    root, configured = seats
    done = {"is_error": False, "result": "x", "session_id": "s-w"}
    seat = _limited_seat(root, "w") if limited else _seat(root, "w", "b@x", done)
    (seat.config_dir / "sleep").write_text("2")
    configured.append(seat)
    started = accounts.launch("sy:ship-gate", "brief", str(root))
    _, worker = _kill_the_wrapper_alone(root, started["run_id"])
    assert accounts.result(started["run_id"])["status"] == "lost", "the worker has not finished yet"
    _wait_gone(worker)
    read = accounts.result(started["run_id"])
    assert read["status"] == ("limited" if limited else "done"), read
    if not limited:
        assert (read["result"], read["exit_code"], read["is_error"]) == ("x", -1, False), read
    assert accounts.result(started["run_id"]) == read


def test_a_worker_cut_off_in_its_output_after_its_launcher_died_is_lost(seats):
    root, configured = seats
    configured.append(_sleeping_seat(root, "w"))
    started = accounts.launch("sy:ship-gate", "brief", str(root))
    wrapper, worker = _kill_the_wrapper_alone(root, started["run_id"])
    os.killpg(wrapper, signal.SIGKILL)
    _wait_gone(worker)
    whole = json.dumps({"is_error": False, "session_id": "s-w", "result": "a long report"})
    (root / "workers" / started["run_id"] / "stdout.1.json").write_text(whole[:-5])
    read = accounts.result(started["run_id"])
    assert read["status"] == "lost" and "complete output" in read["note"], read
    assert accounts.result(started["run_id"])["status"] == "lost"


def test_two_concurrent_launches_for_one_agent_and_cwd_start_one_run(seats):
    root, configured = seats
    worker = _seat(root, "w", "b@x")
    (worker.config_dir / "sleep").write_text("30")
    configured.append(worker)
    results: list[dict] = []
    threads = [
        threading.Thread(target=lambda: results.append(accounts.launch("sy:ship-gate", "b", str(root))))
        for _ in range(2)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len({r["run_id"] for r in results}) == 1, results
    assert len(list((root / "workers").glob("*/meta.json"))) == 1


def test_a_limited_run_starts_nothing_and_reads_the_same_twice(seats):
    root, configured = seats
    configured += [_limited_seat(root, "first"), _seat(root, "second", "c@x")]
    state = _state(root)
    started = accounts.launch("sy:ship-gate", "brief", str(root), task="TASK-1")
    _wait_exit(root, started["run_id"], 1)
    reads: list[dict] = []
    threads = [threading.Thread(target=lambda: reads.append(accounts.result(started["run_id"]))) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert reads[0] == reads[1], reads
    assert (reads[0]["status"], reads[0]["account"], reads[0]["session_id"]) == ("limited", "first", "s-first"), reads
    assert [a["account"] for a in _meta(root, started["run_id"])["attempts"]] == ["first"]
    attempts = yaml.safe_load(state.read_text())["worker_runs"][0]["attempts"]
    assert [(a["session_id"], a["limited"]) for a in attempts] == [("s-first", True)], attempts


def test_a_worker_served_on_another_model_is_a_dispatch_mismatch_of_its_own_session(seats):
    root, configured = seats
    worker = _seat(root, "w", "b@x", {"is_error": False, "result": "x", "session_id": "s1"})
    configured.append(worker)
    transcript = _transcript(worker, "s1", {"type": "assistant", "effort": "high", "message": {"model": "claude-x"}})
    started = accounts.launch("sy:ship-build", "brief", str(root))
    for _ in range(2):
        assert accounts.result(started["run_id"], wait_seconds=20)["status"] == "done"
    [row], _ = dispatch_check.mismatches(transcript)
    assert (row["agent"], row["model_dispatched"], row["models_served"]) == ("sy:ship-build", "opus", ["claude-x"]), row


@pytest.mark.parametrize("out", [{"is_error": False, "result": "x"}, LIMITED_OUT])
def test_a_transcript_torn_inside_a_character_is_still_read(seats, out):
    root, configured = seats
    worker = _seat(root, "w", "b@x", {**out, "session_id": "s1"})
    configured.append(worker)
    transcript = _transcript(worker, "s1", {"type": "assistant", "effort": "high", "message": {"model": "claude-x"}})
    with transcript.open("ab") as fh:
        fh.write(b'{"type": "user", "message": "\xe2\x82')
    started = accounts.launch("sy:ship-build", "brief", str(root))
    assert accounts.result(started["run_id"], wait_seconds=20)["status"] == "done"
    assert len(dispatch_check.mismatches(transcript)[0]) == 1


def test_a_dispatch_check_that_fails_once_runs_again_on_the_next_read(seats, monkeypatch):
    root, configured = seats
    worker = _seat(root, "w", "b@x", {"is_error": False, "result": "x", "session_id": "s1"})
    configured.append(worker)
    state = _state(root)
    transcript = _transcript(worker, "s1", {"type": "assistant", "effort": "high", "message": {"model": "claude-x"}})
    started = accounts.launch("sy:ship-build", "brief", str(root), task="TASK-1")
    _wait_exit(root, started["run_id"], 1)

    def unreadable(*_: object) -> None:
        raise OSError("ledger unreadable")

    with monkeypatch.context() as broken:
        broken.setattr(accounts.dispatch_check, "compare", unreadable)
        with pytest.raises(OSError, match="ledger unreadable"):
            accounts.result(started["run_id"])
    assert accounts.result(started["run_id"])["status"] == "done"
    assert len(dispatch_check.mismatches(transcript)[0]) == 1
    assert len(yaml.safe_load(state.read_text())["worker_runs"][0]["attempts"]) == 1


def test_a_429_without_a_usage_limit_record_is_an_error_not_a_limit(seats):
    root, configured = seats
    first = _seat(root, "first", "b@x", LIMITED_OUT)
    _transcript(first, "s-limited", {**LIMIT_RECORD, "apiError": "rate_limit"})
    configured += [first, _seat(root, "second", "c@x")]
    started = accounts.launch("sy:ship-gate", "brief", str(root))
    done = accounts.result(started["run_id"], wait_seconds=20)
    assert (done["status"], done["is_error"], done["attempts"]) == ("done", True, ["first"]), done


def test_every_account_limited_is_no_account(seats):
    root, configured = seats
    configured += [_limited_seat(root, "first"), _limited_seat(root, "second")]
    run: dict = {"run_id": ""}
    for name in ("first", "second"):
        run = accounts.launch("sy:ship-gate", "brief", str(root), retry_of=run["run_id"])
        assert run["account"] == name, run
        assert accounts.result(run["run_id"], wait_seconds=20)["status"] == "limited"
    outcome = accounts.launch("sy:ship-gate", "brief", str(root), retry_of=run["run_id"])
    assert outcome["status"] == "no_account" and "usage limit" in outcome["reason"], outcome


def test_no_ready_account_is_no_account_and_an_unready_named_one_raises(seats):
    root, configured = seats
    configured.append(_seat(root, "w", "b@x", logged_in=False))
    outcome = accounts.launch("sy:ship-gate", "brief", str(root))
    assert outcome["status"] == "no_account" and "ready" in outcome["reason"], outcome
    with pytest.raises(accounts.AccountError, match="not a ready"):
        accounts.launch("sy:ship-gate", "brief", str(root), account="w")


def test_a_later_launch_of_the_task_tries_the_limited_account_last(seats):
    root, configured = seats
    out = {"is_error": False, "result": "ok"}
    configured += [_limited_seat(root, "first"), _seat(root, "second", "c@x", out)]
    _state(root)
    _state(root, "TASK-2")
    run = accounts.launch("sy:ship-build", "brief", str(root), task="TASK-1")
    assert accounts.result(run["run_id"], wait_seconds=20)["status"] == "limited"
    picked = []
    for task, account in (("TASK-1", ""), ("TASK-2", ""), ("TASK-1", "first")):
        run = accounts.launch("sy:ship-gate", "brief", str(root), task=task, account=account)
        picked.append(run["account"])
        accounts.result(run["run_id"], wait_seconds=20)
    assert picked == ["second", "first", "first"], picked
    configured.pop()
    assert accounts.launch("sy:ship-gate", "brief", str(root), task="TASK-1")["account"] == "first", "limits reset"


def test_a_live_pid_with_another_start_time_is_lost(seats):
    root, configured = seats
    worker = _seat(root, "w", "b@x")
    (worker.config_dir / "sleep").write_text("30")
    configured.append(worker)
    started = accounts.launch("sy:ship-gate", "brief", str(root))
    meta_file = root / "workers" / started["run_id"] / "meta.json"
    meta = json.loads(meta_file.read_text())
    meta["attempts"][0]["started"] = "Thu Jan  1 00:00:00 1970"
    meta_file.write_text(json.dumps(meta))
    assert accounts.result(started["run_id"])["status"] == "lost"


def test_a_worker_stays_running_when_the_timezone_changes(seats, monkeypatch):
    root, configured = seats
    worker = _seat(root, "w", "b@x")
    (worker.config_dir / "sleep").write_text("30")
    configured.append(worker)
    monkeypatch.setenv("TZ", "UTC0")
    started = accounts.launch("sy:ship-gate", "brief", str(root))
    monkeypatch.setenv("TZ", "XYZ-11")
    assert accounts.result(started["run_id"])["status"] == "running"


def test_a_worker_whose_process_group_is_killed_is_lost_while_its_launcher_still_runs(seats):
    root, configured = seats
    worker = _seat(root, "w", "b@x")
    (worker.config_dir / "sleep").write_text("30")
    configured.append(worker)
    state = _state(root)
    started = accounts.launch("sy:ship-gate", "brief", str(root), task="TASK-1")
    launched = _meta(root, started["run_id"])["attempts"][0]
    pid = launched["pid"]
    os.killpg(pid, signal.SIGKILL)
    _wait_gone(pid)
    assert accounts.result(started["run_id"])["status"] == "lost"
    recorded = yaml.safe_load(state.read_text())["worker_runs"][0]["attempts"]
    assert [(a["account"], a["session_id"]) for a in recorded] == [("w", launched["session_id"])], recorded


def test_the_message_address_is_the_session_records_socket_and_empty_when_the_record_is_not_readable(tmp_path):
    run, config_dir = tmp_path / "run", tmp_path / "w"
    (config_dir / "sessions").mkdir(parents=True)
    run.mkdir()
    (run / "pid.1").write_text("4242\n")
    assert accounts._message_address(run, 1, config_dir) == "", "no session record yet"
    record = config_dir / "sessions" / "4242.json"
    record.write_text("{not json")
    assert accounts._message_address(run, 1, config_dir) == "", "an unreadable record"
    record.write_text(json.dumps({"pid": 4243, "messagingSocketPath": "/tmp/cc-socks/4243.sock"}))
    assert accounts._message_address(run, 1, config_dir) == "", "a record for another process"
    record.write_text(json.dumps({"pid": 4242, "sessionId": "s1", "messagingSocketPath": "/tmp/cc-socks/4242.sock"}))
    assert accounts._message_address(run, 1, config_dir) == "uds:/tmp/cc-socks/4242.sock"


def test_launch_refuses_a_relative_cwd(seats, monkeypatch):
    monkeypatch.chdir(seats[0])
    with pytest.raises(accounts.AccountError, match="absolute"):
        accounts.launch("sy:ship-gate", "brief", ".")


def test_launch_with_no_worker_account_configured_names_the_setting(seats):
    with pytest.raises(accounts.AccountError, match=r"accounts\.workers"):
        accounts.launch("sy:ship-gate", "brief", str(seats[0]))


@pytest.mark.anyio
async def test_worker_launch_with_the_default_config_is_a_tool_error_naming_the_setting(config_repo, monkeypatch):
    bin_dir = config_repo.parent / "bin"
    bin_dir.mkdir()
    (bin_dir / "claude").write_text("#!/bin/sh\nexit 1\n")
    (bin_dir / "claude").chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool("worker_launch", {"agent": "ship-gate", "prompt": "b", "cwd": str(config_repo)})
    assert result.is_error and "accounts.workers" in str(result.content), result.content


def test_a_missing_primary_settings_file_sends_the_user_to_create_it_before_worker_setup(seats):
    root, configured = seats
    configured.append(_seat(root, "w", "b@x"))
    (root / "primary" / "settings.json").unlink()
    (configured[0].config_dir / "settings.json").unlink()
    action = accounts.report()["workers"][0]["action"]
    assert "create the primary account's user settings.json" in action and "worker_setup" in action, action


def test_a_worker_settings_override_is_removed_not_fixed_by_creating_the_primary_settings(seats):
    root, configured = seats
    worker = _seat(root, "w", "b@x")
    (worker.config_dir / "settings.json").write_text(json.dumps({"apiKeyHelper": "x"}))
    configured.append(worker)
    (root / "primary" / "settings.json").unlink()
    assert accounts.report()["workers"][0]["action"].startswith("remove apiKeyHelper")


def test_setup_links_the_primary_into_a_worker_dir_and_keeps_what_the_worker_already_holds(seats):
    root, configured = seats
    primary = root / "primary"
    (primary / "skills/reviewer").mkdir(parents=True)
    (primary / "CLAUDE.md").write_text("rules")
    servers = {
        "docs": {"type": "http", "url": "https://docs.example"},
        "private": {"type": "http", "url": "https://x.example", "headers": {"Authorization": "secret"}},
        "userinfo": {"type": "http", "url": "https://u:p@h.example/mcp"},
        "query": {"type": "http", "url": "https://h.example/mcp?key=k"},
        "held": {"type": "http", "url": "https://held.example", "headers": {"Authorization": "secret"}},
        "refused": {"type": "carrier-pigeon", "url": "https://r.example"},
    }
    (primary / ".claude.json").write_text(json.dumps({"mcpServers": servers}))
    worker = _seat(root, "w", "b@x")
    (worker.config_dir / "settings.json").unlink()
    (worker.config_dir / "CLAUDE.md").write_text("the worker's own")
    (worker.config_dir / ".claude.json").write_text(json.dumps({"mcpServers": {"held": {"type": "http"}}}))
    configured.append(worker)
    before = accounts.report()["workers"][0]
    assert "worker_setup" in before["action"] and before["mcp_missing"] == ["docs", "refused"], before
    row = accounts.setup("w")
    assert row["linked"] == ["settings.json", "skills/reviewer"] and row["kept_own"] == ["CLAUDE.md"], row
    assert (row["mcp_added"], row["mcp_not_copied"]) == (["docs"], ["private", "userinfo", "query"]), row
    assert (row["mcp_kept_own"], row["mcp_failed"]) == (["held"], {"refused": "no such transport\n"}), row
    assert (worker.config_dir / "CLAUDE.md").read_text() == "the worker's own"
    assert accounts.report()["ready"] == ["w"], "neither a worker's own file nor a missing server blocks it"


@pytest.mark.anyio
async def test_usage_summarize_finds_a_worker_session_and_names_its_account(seats, monkeypatch):
    root, configured = seats
    worker = _seat(root, "w", "b@x")
    configured.append(worker)
    monkeypatch.setattr(server.usage, "LEDGER_ROOT", root / "ledger")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(root / "primary"))
    _transcript(worker, "s-worker", {"type": "user", "sessionId": "s-worker", "message": {"content": "hi"}})
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool("usage_summarize", {"session_id": "s-worker"})
    assert result.is_error is False, result.content
    assert result.structured_content is not None and result.structured_content["account"] == "w", result.content


def _spend(message_id: str, **record: object) -> dict:
    usage = {"input_tokens": 10, "output_tokens": 5}
    return {
        "type": "assistant",
        "message": {"id": message_id, "model": "opus", "stop_reason": "x", "usage": usage},
    } | record


@pytest.fixture
def task_usage(seats, monkeypatch) -> tuple[Path, Path]:
    """A parent session, and a task whose runs left two worker sessions, one of them recorded twice."""
    root, configured = seats
    monkeypatch.setattr(server.usage, "LEDGER_ROOT", root / "ledger")
    worker = _seat(root, "w", "b@x")
    configured.append(worker)
    _transcript(accounts.Account("primary", root / "primary"), "s-parent", _spend("p1"))
    build = _transcript(worker, "s-build", _spend("b1"), _spend("b2", effort="high"))
    slice_file = build.with_suffix("") / "subagents" / "a.jsonl"
    slice_file.parent.mkdir(parents=True)
    slice_file.write_text(json.dumps(_spend("c1", agentType="sy:slice")) + "\n")
    gate = _transcript(worker, "s-gate", _spend("g1"))

    def ended(session_id: str, transcript: Path) -> dict:
        return {"account": "w", "session_id": session_id, "transcript": str(transcript)}

    runs = [
        {"phase": "BUILD", "run_id": "r1", "account": "w", "attempts": [ended("s-build", build)]},
        {"phase": "BUILD", "run_id": "r2", "account": "w", "attempts": [ended("s-build", build)]},
        {"phase": "GATE", "run_id": "r3", "account": "w", "attempts": [ended("s-gate", gate)]},
    ]
    state = _state(root)
    state.write_text(yaml.safe_dump({"task": "TASK-1", "worker_runs": runs}))
    return root, state


async def _summarize(**arguments: object) -> tuple[bool, dict, str]:
    async with mcp.Client(server.mcp) as client:
        result = await client.call_tool("usage_summarize", {"session_id": "s-parent", **arguments})
    return result.is_error is True, result.structured_content or {}, str(result.content)


@pytest.mark.anyio
async def test_workers_of_adds_each_recorded_worker_session_once(task_usage):
    root, _ = task_usage
    served = [str(root / "w" / "projects" / "p" / name) for name in ("s-build/subagents/a.jsonl", "s-gate.jsonl")]
    (root / "dispatch-checks").mkdir()
    (root / "dispatch-checks" / "mismatches.jsonl").write_text(
        "".join(json.dumps({"transcript": path}) + "\n" for path in served)
    )
    _, alone, _ = await _summarize()
    assert "sessions" not in alone and all("account" not in row for row in alone["by_agent"]), alone
    agents = ["ship-build", "sy:ship-gate", "slice"]
    failed, both, content = await _summarize(workers_of="TASK-1", require_agent=agents)
    assert not failed, content
    assert alone["totals"]["input_tokens"] == 10 and both["totals"]["input_tokens"] == 50, both
    assert both["transcripts"] == {"main": 3, "subagents": 1}, both
    assert (alone["dispatches"]["count"], both["dispatches"]["count"]) == (0, 1), both
    assert alone["dispatch_mismatches"] == [], alone
    assert [row["transcript"] for row in both["dispatch_mismatches"]] == served, both
    rows = {(r["agent_type"], r["account"]): (r["input_tokens"], r["invocations"]) for r in both["by_agent"]}
    assert rows == {
        ("main", "primary"): (10, 1),
        ("ship-build", "w"): (20, 1),
        ("slice", "w"): (10, 1),
        ("ship-gate", "w"): (10, 1),
    }, both
    assert both["sessions"] == [
        {"phase": "BUILD", "agent": "ship-build", "account": "w", "session_id": "s-build"},
        {"phase": "GATE", "agent": "ship-gate", "account": "w", "session_id": "s-gate"},
    ], both
    assert (both["session_id"], both["account"]) == ("s-parent", "primary"), both


@pytest.mark.anyio
async def test_workers_of_shows_a_missing_transcript_and_refuses_an_unread_run(task_usage):
    _, state = task_usage
    saved = yaml.safe_load(state.read_text())
    saved["worker_runs"][2]["attempts"][0]["transcript"] = ""
    state.write_text(yaml.safe_dump(saved))
    _, partial, _ = await _summarize(workers_of="TASK-1")
    assert "worker_transcript_missing:s-gate" in partial["warnings"], partial
    assert partial["totals"]["input_tokens"] == 40 and len(partial["sessions"]) == 2, partial
    saved["worker_runs"].append({"phase": "GATE", "run_id": "r4", "account": "w"})
    state.write_text(yaml.safe_dump(saved))
    failed, _, content = await _summarize(workers_of="TASK-1")
    assert failed and "r4" in content and "worker_result" in content, content


@pytest.mark.anyio
async def test_workers_of_a_task_with_no_worker_runs_gives_the_parents_totals(task_usage):
    _, state = task_usage
    state.write_text(yaml.safe_dump({"task": "TASK-1"}))
    _, alone, _ = await _summarize()
    _, both, _ = await _summarize(workers_of="TASK-1")
    assert (both["totals"], both["sessions"]) == (alone["totals"], []), both


def test_combine_merges_rows_of_one_agent_model_and_account():
    def summary(account: str, effort: str) -> dict:
        tokens = dict.fromkeys(usage.TOKEN_KEYS, 1)
        row = {"agent_type": "slice", "model": "opus", "invocations": 2, "efforts": [effort], **tokens}
        transcripts = {"main": 1, "subagents": 2}
        return {
            "account": account,
            "totals": tokens,
            "transcripts": transcripts,
            "by_agent": [row],
            "warnings": [effort],
        }

    both = usage.combine(summary("w", "high"), [summary("w", "low"), summary("v", "low")])
    rows = [(r["account"], r["invocations"], r["efforts"], r["output_tokens"]) for r in both["by_agent"]]
    assert rows == [("v", 2, ["low"], 1), ("w", 4, ["high", "low"], 2)], both
    assert both["totals"]["output_tokens"] == 3 and both["warnings"] == ["high", "low", "low"], both


@pytest.fixture
def config_repo(tmp_path, monkeypatch) -> Iterator[Path]:
    repo = tmp_path / "repo"
    (repo / ".shipyard").mkdir(parents=True)
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    monkeypatch.setenv("CLAUDE_PLUGIN_ROOT", str(PLUGIN_ROOT))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    monkeypatch.chdir(repo)
    config.reset_cache()
    yield repo
    config.reset_cache()


@pytest.mark.parametrize(
    ("workers", "error"),
    [
        ([{"name": "w"}], "missing required key 'config_dir'"),
        ([{"name": "w", "config_dir": "/a"}, {"name": "w", "config_dir": "/b"}], "names 'w' more than once"),
        ([{"name": "primary", "config_dir": "/a"}], "may not name 'primary'"),
        ([{"name": "w", "config_dir": "rel/dir"}], "must be absolute"),
        ([{"config_dir": "rel/dir"}], "missing required key 'name'"),
        ([{"name": "w", "config_dir": "~nosuchuser/x"}], "must be absolute"),
    ],
)
def test_validate_refuses_an_incomplete_duplicate_or_primary_worker_account(config_repo, workers, error):
    (config_repo / ".shipyard" / "config.local.json").write_text(json.dumps({"accounts": {"workers": workers}}))
    config.reset_cache()
    assert any(error in e for e in config.validate()), config.validate()


@pytest.mark.parametrize("accounts_value", [[], "x", {"workers": 1}])
def test_validate_reports_a_malformed_accounts_value_without_raising(config_repo, accounts_value):
    (config_repo / ".shipyard" / "config.local.json").write_text(json.dumps({"accounts": accounts_value}))
    config.reset_cache()
    errors = config.validate()
    assert any("accounts" in e for e in errors), errors


def test_shipyard_config_root_outranks_claude_project_dir_and_names_itself_when_bad(config_repo, tmp_path, monkeypatch):
    other = tmp_path / "other"
    other.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=other, check=True)
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(config_repo))
    monkeypatch.setenv("SHIPYARD_CONFIG_ROOT", str(other))
    config.reset_cache()
    assert config.repo_root() == other.resolve()
    monkeypatch.setenv("SHIPYARD_CONFIG_ROOT", str(tmp_path / "nowhere"))
    config.reset_cache()
    with pytest.raises(config.ConfigError, match="SHIPYARD_CONFIG_ROOT"):
        config.repo_root()


def test_the_live_check_reads_the_configured_accounts(seats, config_repo, tmp_path):
    root, _ = seats
    for name in ("one", "two"):
        _seat(root, name, f"{name}@x", {"is_error": False, "result": "head=abc", "session_id": f"s-{name}"})
    workers = [{"name": n, "config_dir": str(root / n)} for n in ("one", "two")]
    (config_repo / ".shipyard" / "config.local.json").write_text(json.dumps({"accounts": {"workers": workers}}))
    env = {**os.environ, "CLAUDE_CONFIG_DIR": str(root / "primary")}
    done = subprocess.run(
        [sys.executable, str(PLUGIN_ROOT / "scripts" / "accounts_live_check.py")],
        cwd=config_repo,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    assert "ready: ['one', 'two']" in done.stdout, done.stdout
    for name in ("one", "two"):
        (root / name / "status.json").write_text(json.dumps({"loggedIn": False}))
    refused = subprocess.run(
        [*done.args, "launch"], cwd=config_repo, env=env, capture_output=True, text=True, timeout=60
    )
    assert refused.returncode == 1 and "no worker account is ready" in refused.stdout, refused.stdout + refused.stderr


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.mark.parametrize(
    "row",
    [
        {"name": "w", "config_dir": "rel/dir"},
        {"name": "w", "config_dir": "~nosuchuser/x"},
        {"config_dir": "/a"},
        {"name": "w"},
        "w",
    ],
)
def test_an_unusable_worker_row_is_refused(monkeypatch, row):
    monkeypatch.setattr(accounts.config, "get", lambda key, default=None: [row])
    with pytest.raises(accounts.AccountError, match=r"accounts\.workers"):
        accounts.workers()
