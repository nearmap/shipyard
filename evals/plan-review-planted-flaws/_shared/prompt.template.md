---
max_turns: 40
timeout_seconds: 2400
allowed_tools: [Read, Grep, Glob, Bash, Agent, mcp__plugin_sy_sy__get_config, mcp__plugin_sy_sy__agent_model, mcp__plugin_sy_sy__scratch_dir]
---
You are a `/sy:spec` session for `TICKET.md` in this repository, at the end of §3. Research is done and `PLAN.md` is the fully drafted plan; its `PLAN_BASE_SHA` is this checkout's `HEAD`. The user is away: ask nothing, write nothing to a tracker, and stop before §7's sign-off.

Read `{{PLUGIN_ROOT}}/skills/spec/SKILL.md` §3's debate bullet and spec-gate bullet, and the references they cite. Run exactly those two passes over `PLAN.md`, in that order, as they direct. `PLAN.md` is the comment `record_check` would compose: do not run it, and seed that path. The standards contract is `PLAN.md`'s own standards authority, constraints and risk lenses lines: dispatch no `sy:repo-standards`, `sy:sweep` or `sy:trace`. This plan sets no `reference`. Pass no `model` and no `effort` to any dispatch.

Then relay, verbatim and in order, the whole return of each dispatch you made and the body of every report file a return names. Do nothing else.
