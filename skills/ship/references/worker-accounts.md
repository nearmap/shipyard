# Worker accounts: BUILD and GATE as process workers

Load before a BUILD or GATE dispatch when `get_config {"key": "accounts.workers"}` is non-empty (`${CLAUDE_PLUGIN_ROOT}/skills/ship/SKILL.md` § Worker contract). That phase's worker then runs as a separate Claude Code process signed in to another claude.ai seat. The tools write `worker_runs`, choose the account and bound the retries; the parent reads only the worker's return block.

## Dispatch

1. Call `accounts`. Tell the user which `mcp_missing` servers a worker lacks until `worker_setup` adds them. When `ready` is empty, tell the user each worker's `action` and that the phase runs on this session's account, then dispatch it through the Agent tool and stop reading this file.
2. Call `ship_phase` `dispatch` for the phase, then `worker_launch {agent: "ship-build" or "ship-gate", prompt, cwd: <recorded build worktree>, task, model, effort}` with the Agent dispatch's prompt, `model` and `effort`, and these two lines added to the prompt. That one `ship_phase` `dispatch` also covers every retry and the Agent-tool fallback below.
   - `Give every background command an explicit timeout: claude -p stops one without it after 10 minutes.`
   - `Run slice-worktree commands in a subshell: (cd <slice worktree> && <command>).`
3. Run the returned `wait_command` as one `run_in_background` Bash call. On its notification, whatever its exit code, call `worker_result {run_id, wait_seconds: 0}`. On `running`, run the new `wait_command` the same way.
4. `SendMessage` to a `running` result's `message_address` reaches the worker at its next tool round, and the worker may reply. Its `notify_when_idle` notice is not a return: only `worker_result` is.

## Results

- `done` with a `result` that ends in one status block of the phase agent's § Return contract (`${CLAUDE_PLUGIN_ROOT}/agents/ship-build.md` or `${CLAUDE_PLUGIN_ROOT}/agents/ship-gate.md`): process that block as the worker's return.
- `limited`, `lost`, `done` without that block, or `done` with `is_error`: the worker returned nothing. Run `references/resume-checks.md` § Reconcile against ground truth and § Adopt in-flight work, then call `worker_launch` with `retry_of: <run_id>` and a continuation prompt that carries the adopted work.
- `no_account` from `worker_launch`: tell the user its `reason` and that the phase runs on this session's account, then send that same prompt through the Agent tool.
- `worker_launch` refuses, naming a live worker pid: wait in a `run_in_background` Bash call until that process is gone, then reconcile, adopt and launch again. Never use the Agent tool while it lives: two workers would write one worktree.
- `worker_launch` refuses because two runs ended without a return: ask the user with `AskUserQuestion`.
- `worker_launch` or `usage_summarize` refuses because a run has no recorded end: call `worker_result` for it and act on its status before calling again.
- Any other ToolError from `accounts`, `worker_launch` or `worker_result`: show the user its message and ask with `AskUserQuestion` whether to dispatch the phase through the Agent tool.

`worker_result` replaces `worker_handbacks` for a process worker.

## Accounting

The `usage_summarize` call with `workers_of` (`references/handoff-accounting.md` § 2) covers every worker session, and its `by_agent` rows name their `account`. On a `worker_transcript_missing:<session_id>` warning, say in the retrospective that the totals lack that session.
