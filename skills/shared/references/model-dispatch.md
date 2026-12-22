# Model and effort at dispatch

Dispatch a Shipyard agent without `model` or `effort`: the agent tool guard fills each one left out with what `agent_model {"name": "<agent-name>"}` reports, at every depth. Pass one only to raise it, such as a ship profile's phase model, where a skill sets that dispatch's effort, or where a phase records what it requested; the guard denies a value below the floor and names the one to pass.

## Skill delegates

`/sy:pr` and `/sy:ci` are skills, not agents. A delegate that runs one is a `general-purpose` agent whose prompt invokes the skill, dispatched at the model and effort `agent_model {"name": "delegate"}` reports, and it enters `agents_used` and `require_agent` as `general-purpose`. Never pass `pr` or `ci` to `agent_model`, to `require_agent`, or as a `subagent_type`.

## Nesting is capped

Claude Code allows three levels of subagent nesting, and the cap is silent. An agent at the third level is not given the `Agent` tool at all — its frontmatter grant is not honoured, no error is raised, and nothing in its return says a dispatch was refused rather than skipped.

So an agent may be instructed to dispatch only when every path that reaches it lands at depth 1 or 2. Count the path, not the intent: `/sy:ship` → `sy:ship-gate` (1) → `sy:gate` (2) → `sy:repo-review` (3) puts the reviewer at the cap, which is why it dispatches nothing and `sy:gate` refutes its candidates instead. A `fork` spends a level like any other dispatch, so dispatching `sy:gate` from a forked worker puts gate itself at the cap and costs it every `sy:hunt` it was going to run, with no sign in its verdict that depth was the reason.

An agent that hits this reports it as the structural fact it is, never as a transient. "Nested dispatch is unreliable under load" reads as bad luck and invites a retry that cannot work; a finding whose confidence is lower because nothing could ever check it must say so in those terms, so the caller can check it one level up.

## Waiting on a dispatch

A dispatched agent or a `run_in_background` command announces its own completion. Wait for that notification, ending the turn when nothing else is left to do; never `sleep`, `until`-loop, or re-list a directory or `tasks/*.output` to detect that it finished. In a headless session (`claude -p`, an eval), a subagent that ends its turn has returned: dispatch every delegate whose result you need in the foreground, several in one message to run them at once. In an interactive one, end the turn and the report wakes you, and hand back only once every report you need is in. A hand-rolled wait idles on a guessed path until its own timeout. The `stop_guard` hook refuses a hand-back, and a headless stop, while an agent you launched still runs, and says how to wait; its command is the one exception to the rule above.

## Requested is not observed

`CLAUDE_CODE_SUBAGENT_MODEL` outranks the per-invocation model parameter when `CLAUDE_CODE_SUBAGENT_MODEL_FORCE=1`, and an org model allowlist can silently drop an excluded model back to the inherited one. On effort, `CLAUDE_CODE_EFFORT_LEVEL` outranks the per-invocation parameter and the `maxEffortLevel` setting caps every effort. Each means a dispatch can run on a model or effort nobody asked for, with no error.

The `dispatch_check` SubagentStop hook compares each Shipyard agent's dispatched model and effort with what its transcript shows served, and records a mismatch in `dispatch_mismatches` on the `usage_summarize` roll-up and through `report_problem`. An effort served at the runtime's ceiling (`models.max_effort`, `docs/configuration.md` § The effort ceiling) is not a mismatch. Before a report says an agent ran at the requested model, read `dispatch_mismatches`: an entry for that agent means stop and investigate.

The `validate_config` tool fails when `CLAUDE_CODE_SUBAGENT_MODEL` or `CLAUDE_CODE_EFFORT_LEVEL` is set, so the common causes are caught at the front door rather than discovered in accounting.

## Unavailability falls back once, and says so

If a dispatch returns no usable result because the requested model is unavailable — a spend cap, a rate limit, a `<synthetic>` refusal in place of real work — do not retry the same model and do not read the empty return as success. Re-dispatch once at the `model_fallback` that `agent_model` reports for the model that failed, and note the substitution. If it is null or also cannot run, return `blocked` naming the model, never a silent pass.
