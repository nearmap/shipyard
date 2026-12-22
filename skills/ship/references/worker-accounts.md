# Worker accounts: GATE as a process worker

Load before a GATE dispatch when `get_config {"key": "accounts.workers"}` is non-empty (`${CLAUDE_PLUGIN_ROOT}/skills/ship/SKILL.md` § Worker contract). The GATE worker then runs as a separate Claude Code process signed in to another claude.ai seat. The tools write `worker_runs`, choose the account, bound the retry and fail over; the parent reads only the worker's return block.

## Dispatch

1. Call `accounts`. When its `ready` list is empty, tell the user each worker's `action` and that GATE runs on this session's account, then dispatch GATE through the Agent tool and stop reading this file.
2. Call `ship_phase` `dispatch` for GATE, then `worker_launch {agent: "ship-gate", prompt, cwd: <recorded build worktree>, task}` with the prompt the Agent dispatch would carry. That one `ship_phase` `dispatch` also covers the retry and the Agent-tool fallback below.
3. Run the returned `wait_command` as one `run_in_background` Bash call. On its notification, whatever its exit code, call `worker_result {run_id, wait_seconds: 0}`. On `running`, run the new `wait_command` the same way.
4. `SendMessage` to a `running` result's `message_address` reaches the worker at its next tool round, and the worker may `SendMessage` back to this session; with `notify_when_idle`, its idle notice arrives at your next turn boundary. An idle notice is not a return: `worker_result` stays the source of truth.

## Results

- `done` with a `result` that ends in one status block of `${CLAUDE_PLUGIN_ROOT}/agents/ship-gate.md` § Return contract: process that block as the worker's return. An exit code of 0 without that block is not a return.
- `done` without that block, `done` with `is_error`, or `lost`: the worker stopped with no contract value. Reconcile (`references/resume-checks.md` § Reconcile against ground truth), then call `worker_launch` once more with `retry_of: <run_id>`. When `worker_launch` refuses it because that run was itself a retry, ask the user with `AskUserQuestion`.
- `exhausted`: tell the user every worker account is at its usage limit and GATE runs on this session's account, then dispatch GATE through the Agent tool.
- A ToolError from `accounts`, `worker_launch` (other than the retry-of-a-retry refusal) or `worker_result`: show the user its message and ask with `AskUserQuestion` whether to dispatch GATE through the Agent tool.

`worker_handbacks` does not cover a process worker; the `worker_result` read replaces it.

## Accounting

HANDOFF runs `usage_summarize` once for the parent session and once per `session_id` in the `attempts` of every `worker_runs` entry, each with the `require_agent` names of its own tree and its own `output` file, and posts each with `post-log`. Each summary names its `account`. No total is summed by hand. `require_agent` names `gate`, never `ship-gate`, only for an attempt whose `transcript` contains `"subagent_type":"sy:gate"` (check with `grep -c`); that session's `ship-gate` usage is the `main` row, and any other attempt names none. An attempt whose `transcript` is empty is not summarised; its post-log names its session and account and says it left no transcript.
