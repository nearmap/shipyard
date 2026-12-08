# Model and effort at dispatch

Dispatch a Shipyard agent without `model` or `effort`: the agent tool guard fills each one left out with what `agent_model {"name": "<agent-name>"}` reports, at every depth. Pass one only to raise it, such as a ship profile's phase model, or where a phase records what it requested; the guard denies a value below the floor and names the one to pass.

## Skill delegates

`/sy:pr` and `/sy:ci` are skills, not agents. A delegate that runs one is a `general-purpose` agent whose prompt invokes the skill, dispatched at the model and effort `agent_model {"name": "delegate"}` reports, and it enters `agents_used` and `require_agent` as `general-purpose`. Never pass `pr` or `ci` to `agent_model`, to `require_agent`, or as a `subagent_type`.

## Nesting is capped

Claude Code allows three levels of subagent nesting, and the cap is silent. An agent at the third level is not given the `Agent` tool at all — its frontmatter grant is not honoured, no error is raised, and nothing in its return says a dispatch was refused rather than skipped. Measured across 1,776 subagent runs of this plugin: 654 at depth 1, 685 at depth 2, 437 at depth 3, and none anywhere at depth 4.

So an agent may be instructed to dispatch only when every path that reaches it lands at depth 1 or 2. Count the path, not the intent: `/sy:ship` → `sy:ship-gate` (1) → `sy:gate` (2) → `sy:repo-review` (3) puts the reviewer at the cap, which is why it dispatches nothing and `sy:gate` refutes its candidates instead. A `fork` spends a level like any other dispatch, so dispatching `sy:gate` from a forked worker puts gate itself at the cap and costs it every `sy:hunt` it was going to run, with no sign in its verdict that depth was the reason.

An agent that hits this reports it as the structural fact it is, never as a transient. "Nested dispatch is unreliable under load" reads as bad luck and invites a retry that cannot work; a finding whose confidence is lower because nothing could ever check it must say so in those terms, so the caller can check it one level up.

## Waiting on a dispatch

A dispatched agent or a `run_in_background` command announces its own completion. Wait for that notification, ending the turn when nothing else is left to do; never `sleep`, `until`-loop, or re-list a directory or `tasks/*.output` to detect that it finished. A hand-rolled wait watches whatever path was guessed, and a wrong guess idles to its own timeout after the work is already done.

A notification comes only when a command ends, so a stuck one is silent. A background command expected to run longer than ten minutes writes a progress file, and starts with a stall watch beside it: `${CLAUDE_PLUGIN_ROOT}/scripts/stall_watch.sh <progress-file> <stall-seconds> <pid>`, as its own `run_in_background` command. Set `<stall-seconds>` to three times the slowest unit seen in a pilot or an earlier run, and to at least ten minutes when there is no such run. It exits 3 when the file stops changing while the job runs, which wakes the session: find the slow unit before you wait longer. It never stops the job. A dispatched agent has no progress file, so it gets no stall watch.

## Requested is not observed

`CLAUDE_CODE_SUBAGENT_MODEL` outranks the per-invocation model parameter on Claude Code before 2.1.251, or when `CLAUDE_CODE_SUBAGENT_MODEL_FORCE=1`, and an org model allowlist can silently drop an excluded model back to the inherited one. On effort, `CLAUDE_CODE_EFFORT_LEVEL` outranks the per-invocation parameter and the `maxEffortLevel` setting caps every effort. Each means a dispatch can run on a model or effort nobody asked for, with no error. So requested and observed are separate facts:

- record the resolved value as `<phase>_model_requested` when you dispatch;
- read the transcript-observed model back from the `by_agent` entry of the `usage_summarize` tool's roll-up and record it as `<phase>_model_observed`;
- if they disagree, stop and investigate rather than claiming the requested agent ran;
- read observed effort from the `efforts` list on that `by_agent` entry, and investigate one below the binding's `effort_expected` (the dispatched effort capped at the runtime's ceiling) like a model mismatch. Dispatch `effort`, never `effort_expected` (`docs/configuration.md` § The effort ceiling).

The `validate_config` tool fails when `CLAUDE_CODE_SUBAGENT_MODEL` or `CLAUDE_CODE_EFFORT_LEVEL` is set, so the common causes are caught at the front door rather than discovered in accounting.

## Unavailability falls back once, and says so

If a dispatch returns no usable result because the requested model is unavailable — a spend cap, a rate limit, a `<synthetic>` refusal in place of real work — do not retry the same model and do not read the empty return as success. Re-dispatch once at the value `get_config {"key": "models.tiers.frontier_fallback"}` reports, set the observed model to what actually ran, and note the substitution. If the fallback also cannot run, return `blocked` naming the model, never a silent pass.
