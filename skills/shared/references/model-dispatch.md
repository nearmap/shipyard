# Model and effort at dispatch

Before dispatching a Shipyard agent, call `agent_model {"name": "<agent-name>"}` and pass the reported `model` and `effort` as the `Agent` invocation's own `model` and `effort` parameters, never as prompt text. A ship profile's phase model or effort goes in as the call's `model` or `effort` argument; the report is already clamped to the agent's floor in `config/floors.json`. A nested `Agent` call does not inherit a model override, and does not inherit an effort override either, so pass both on every dispatch at every depth. The agent tool guard denies a dispatch whose `model` or `effort` is below the binding and names the values to pass.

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
