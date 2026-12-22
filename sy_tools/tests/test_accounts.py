"""Worker accounts against a fake `claude` on `PATH`: readiness, the worker environment, launch, fail-over, liveness."""

from __future__ import annotations

from collections.abc import Iterator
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

from sy_tools import accounts, config, server

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
FAKE_CLAUDE = """#!/usr/bin/env bash
if [[ "$1" == auth ]]; then dir="${CLAUDE_CONFIG_DIR:-$HOME}"; env | cut -d= -f1 | sort > "$dir/auth-env-names"
    cat "$dir/status.json"; exit 0; fi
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
            with contextlib.suppress(ProcessLookupError):
                os.killpg(attempt["pid"], signal.SIGKILL)


def _wait_exit(root: Path, run_id: str, attempt: int) -> None:
    deadline = time.monotonic() + 20
    while not (root / "workers" / run_id / f"exit.{attempt}").exists():
        assert time.monotonic() < deadline, f"attempt {attempt} of {run_id} never exited"
        time.sleep(0.05)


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


def test_report_reads_auth_status_under_the_worker_environment(seats):
    root, configured = seats
    configured.append(_seat(root, "w", "b@x"))
    accounts.report()
    names = set((root / "w" / "auth-env-names").read_text().split())
    assert not names & set(AUTH_SENTINELS), names
    assert "ANTHROPIC_API_KEY" in (root / "primary" / "auth-env-names").read_text(), "the primary keeps the session env"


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


def test_a_retry_of_a_retry_is_refused(seats):
    root, configured = seats
    configured.append(_seat(root, "w", "b@x", {"is_error": True, "result": ""}))
    first = accounts.launch("sy:ship-gate", "brief", str(root))
    _wait_exit(root, first["run_id"], 1)
    retry = accounts.launch("sy:ship-gate", "brief", str(root), retry_of=first["run_id"])
    assert _meta(root, retry["run_id"])["retry_of"] == first["run_id"]
    _wait_exit(root, retry["run_id"], 1)
    with pytest.raises(accounts.AccountError, match="itself a retry"):
        accounts.launch("sy:ship-gate", "brief", str(root), retry_of=retry["run_id"])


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


def test_a_usage_limited_worker_fails_over_and_both_attempts_are_recorded(seats):
    root, configured = seats
    first = _seat(root, "first", "b@x", LIMITED_OUT)
    _transcript(first, "s-limited", LIMIT_RECORD)
    configured += [first, _seat(root, "second", "c@x", {"is_error": False, "result": "verdict", "session_id": "s2"})]
    _transcript(configured[1], "s2", {"type": "assistant"})
    state = _state(root)
    started = accounts.launch("sy:ship-gate", "brief", str(root), task="TASK-1")
    moved = accounts.result(started["run_id"], wait_seconds=20)
    assert (moved["status"], moved["failed_over_to"]) == ("running", "second"), moved
    assert (moved["account"], moved["attempts"]) == ("second", ["first", "second"]), moved
    done = accounts.result(started["run_id"], wait_seconds=20)
    assert (done["status"], done["account"], done["result"]) == ("done", "second", "verdict"), done
    attempts = yaml.safe_load(state.read_text())["worker_runs"][0]["attempts"]
    assert [(a["account"], a["session_id"]) for a in attempts] == [("first", "s-limited"), ("second", "s2")], attempts


def test_a_429_without_a_usage_limit_record_is_an_error_and_does_not_fail_over(seats):
    root, configured = seats
    first = _seat(root, "first", "b@x", LIMITED_OUT)
    _transcript(first, "s-limited", {**LIMIT_RECORD, "apiError": "rate_limit"})
    configured += [first, _seat(root, "second", "c@x")]
    started = accounts.launch("sy:ship-gate", "brief", str(root))
    done = accounts.result(started["run_id"], wait_seconds=20)
    assert (done["status"], done["is_error"], done["attempts"]) == ("done", True, ["first"]), done


def test_every_account_limited_is_exhausted(seats):
    root, configured = seats
    for name in ("first", "second"):
        configured.append(_seat(root, name, f"{name}@x", LIMITED_OUT))
        _transcript(configured[-1], "s-limited", LIMIT_RECORD)
    started = accounts.launch("sy:ship-gate", "brief", str(root))
    assert accounts.result(started["run_id"], wait_seconds=20)["status"] == "running"
    assert accounts.result(started["run_id"], wait_seconds=20)["status"] == "exhausted"
    assert accounts.result(started["run_id"])["status"] == "exhausted", "a repeated read starts nothing"
    assert len(_meta(root, started["run_id"])["attempts"]) == 2


def test_two_concurrent_reads_of_a_limited_run_start_one_attempt(seats):
    root, configured = seats
    first = _seat(root, "first", "b@x", LIMITED_OUT)
    _transcript(first, "s-limited", LIMIT_RECORD)
    second = _seat(root, "second", "c@x")
    (second.config_dir / "sleep").write_text("30")
    configured += [first, second]
    started = accounts.launch("sy:ship-gate", "brief", str(root))
    _wait_exit(root, started["run_id"], 1)
    reads: list[dict] = []
    threads = [threading.Thread(target=lambda: reads.append(accounts.result(started["run_id"]))) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert [r["status"] for r in reads] == ["running", "running"], reads
    assert [a["account"] for a in _meta(root, started["run_id"])["attempts"]] == ["first", "second"]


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
    deadline = time.monotonic() + 10
    while subprocess.run(["ps", "-p", str(pid), "-o", "stat="], capture_output=True, text=True).stdout.strip()[
        :1
    ] not in ("Z", ""):
        assert time.monotonic() < deadline, "the killed wrapper never died"
        time.sleep(0.05)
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
    assert "worker_setup" in accounts.report()["workers"][0]["action"]
    row = accounts.setup("w")
    assert row["linked"] == ["settings.json", "skills/reviewer"] and row["kept_own"] == ["CLAUDE.md"], row
    assert (row["mcp_added"], row["mcp_not_copied"]) == (["docs"], ["private", "userinfo", "query"]), row
    assert (row["mcp_kept_own"], row["mcp_failed"]) == (["held"], {"refused": "no such transport\n"}), row
    assert (worker.config_dir / "CLAUDE.md").read_text() == "the worker's own"
    assert accounts.report()["ready"] == ["w"], "a worker's own file does not block it"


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
