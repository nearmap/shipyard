# Worker accounts: BUILD and GATE as process workers

Load before a BUILD or GATE dispatch when `get_config {"key": "accounts.workers"}` is non-empty (`${CLAUDE_PLUGIN_ROOT}/skills/ship/SKILL.md` § Worker contract). "The phase" below is that BUILD or GATE. Its worker then runs as a separate Claude Code process signed in to another claude.ai seat. The tools write `worker_runs`, choose the account and bound the retries; the parent reads only the worker's return block.

## Dispatch

1. Call `accounts`. Tell the user any worker's non-empty `mcp_missing`: that worker runs without those servers until `worker_setup` adds them. When `ready` is empty, tell the user each worker's `action` and that the phase runs on this session's account, then dispatch the phase through the Agent tool and stop reading this file.
2. Call `ship_phase` `dispatch` for the phase, then `worker_launch {agent: "ship-build" or "ship-gate", prompt, cwd: <recorded build worktree>, task, model, effort}` with the prompt, `model` and `effort` the Agent dispatch would pass, and these two lines added to the prompt. That one `ship_phase` `dispatch` also covers every retry and the Agent-tool fallback below.
   - `Give every background command an explicit timeout: claude -p stops one without it after 10 minutes.`
   - `Run every command for a slice worktree in a subshell: (cd <slice worktree> && <command>).`
3. Run the returned `wait_command` as one `run_in_background` Bash call. On its notification, whatever its exit code, call `worker_result {run_id, wait_seconds: 0}`. On `running`, run the new `wait_command` the same way.
4. `SendMessage` to a `running` result's `message_address` reaches the worker at its next tool round, and the worker may `SendMessage` back to this session; with `notify_when_idle`, its idle notice arrives at your next turn boundary. An idle notice is not a return: `worker_result` stays the source of truth.

## Results

- `done` with a `result` that ends in one status block of the phase agent's § Return contract (`${CLAUDE_PLUGIN_ROOT}/agents/ship-build.md` or `${CLAUDE_PLUGIN_ROOT}/agents/ship-gate.md`): process that block as the worker's return. An exit code of 0 without that block is not a return.
- `limited`, `lost`, `done` without that block, or `done` with `is_error`: the worker stopped with no contract value. Run `references/resume-checks.md` § Reconcile against ground truth and § Adopt in-flight work, write a continuation prompt that carries the adopted work, then call `worker_launch` with that prompt and `retry_of: <run_id>`.
- `no_account` from `worker_launch`: tell the user its `reason` and that the phase runs on this session's account, then send that same prompt through the Agent tool.

A `worker_launch` refusal has its own action:

- It names a live worker pid: wait in a `run_in_background` Bash call until that process is gone, then reconcile, adopt and launch again as above. Never use the Agent tool while it lives: two workers would write one worktree.
- Two runs in the chain ended without a return: ask the user with `AskUserQuestion`.
- The retried run has no recorded end: call `worker_result` for it, then act on its status.

Any other ToolError from `accounts`, `worker_launch` or `worker_result`: show the user its message and ask with `AskUserQuestion` whether to dispatch the phase through the Agent tool.

`worker_handbacks` does not cover a process worker; the `worker_result` read replaces it.

## Accounting

One `usage_summarize` call with `workers_of: "$TASK_KEY"` covers the parent session and every worker session (`references/handoff-accounting.md` § 2), and its `by_agent` rows name their `account`. When it refuses because a run has no recorded end, call `worker_result` for that run and call it again. A `worker_transcript_missing:<session_id>` warning means that session's usage is not in the totals: say so in the retrospective.
