# Model and effort at dispatch

Dispatch a Shipyard agent without `model` or `effort`: the agent tool guard fills each one left out with what `agent_model {"name": "<agent-name>"}` reports, at every depth. Pass one only to raise it, such as a ship profile's phase model, or where a phase records what it requested; the guard denies a value below the floor and names the one to pass.

## Skill delegates

`/sy:pr` and `/sy:ci` are skills, not agents. A delegate that runs one is a `general-purpose` agent whose prompt invokes the skill, dispatched at the model and effort `agent_model {"name": "delegate"}` reports, and it enters `agents_used` and `require_agent` as `general-purpose`. Never pass `pr` or `ci` to `agent_model`, to `require_agent`, or as a `subagent_type`.

## Nesting is capped

Claude Code allows three levels of subagent nesting, and the cap is silent: an agent at the third level is not given the `Agent` tool at all, with no error. So an agent may be told to dispatch only when every path reaching it lands at depth 1 or 2. `/sy:ship` → `sy:ship-gate` (1) → `sy:gate` (2) → `sy:repo-review` (3) puts the reviewer at the cap, which is why it dispatches nothing. A `fork` spends a level like any other dispatch. An agent that hits the cap reports it as the structural fact it is, never as a transient worth retrying.

## Waiting on a dispatch

A dispatched agent or a `run_in_background` command announces its own completion. Wait for that notification; never `sleep`, `until`-loop, or re-list a directory to detect that it finished.

## Requested is not observed

Environment overrides (`CLAUDE_CODE_SUBAGENT_MODEL`, `CLAUDE_CODE_EFFORT_LEVEL`), an org model allowlist, or the `maxEffortLevel` cap can run a dispatch on a model or effort nobody asked for, with no error. Record the dispatched values as `<phase>_model_requested`, read what ran from the `by_agent` entry of `usage_summarize` as `<phase>_model_observed`, and stop to investigate a model mismatch or an observed effort below the binding's `effort_expected` (the dispatched effort capped at the runtime's ceiling). Dispatch `effort`, never `effort_expected`.

## Unavailability falls back once

If a dispatch returns no usable result because the requested model is unavailable (a spend cap, a rate limit, a `<synthetic>` refusal), re-dispatch once at the value `get_config {"key": "models.tiers.frontier_fallback"}` reports, record the model that actually ran, and note the substitution. If the fallback also cannot run, return `blocked` naming the model.
