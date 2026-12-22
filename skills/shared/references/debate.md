# Proposer/adversary debate

A roadmap, plan, or spike verdict can look settled to the session that wrote it and still rest on a weak core decision. `sy:debate` is the standing check against that: it runs a bounded proposer/adversary exchange over the decision and returns only the synthesized disagreement — never the raw rounds — for the user to steer as a Question. Like `sy:sweep`, `sy:seam`, and `sy:img-inspector`, the raw work stays inside the delegate; only a compressed lead comes back.

## When to run it

Every `/sy:plan` roadmap, every `/sy:spike` verdict, every `/sy:mvp` harvest decomposition, and every `/sy:whiteboard` leading decision before it converges runs at least one `sy:debate` pass over its core design decision before it reaches sign-off and becomes durable — unconditionally, not gated on whether the decision already presents as a genuine two-sided fork. The author's own judgment that the call is settled is exactly what this catches: under the old conditional bar, the pass ran only when a session already suspected it was wrong, which is when it was least needed. There is no size or reversibility floor below which the pass is skipped. `/sy:spec` and `/sy:doit` take theirs from `spec.debate`, as `/sy:spec` §3 says.

Run it after the normal research pass (sweep/seam/trace as applicable), so the debate argues over gathered evidence rather than speculation. A fork that surfaced mid-research and was already debated needs no second pass at sign-off — one recorded pass over the core decision is the bar, not one per decision. A call that turns only on something the user can weigh still ends in a `Question` — the pass still runs, and the debate sharpens that question rather than replacing it.

## Dispatch it

Dispatch `sy:debate` once, foreground, with, in the prompt itself:

- the decision under debate — the core premise or approach — as a single neutral sentence, not pre-weighted toward either side;
- the seed evidence already gathered — paths, findings, anchors — so it isn't rediscovered.

Pass `model` (e.g. the frontier tier, as `agent_model {"name": "debate", "model": "frontier"}` reports it) for a fork whose blast radius justifies the extra cost; the floor is `models.agents.debate.min_model` because this is a judgment task, not a lookup.

Under `spec.debate: adversary`, `/sy:spec` and `/sy:doit` dispatch one `sy:debater` instead: adversary mode, foreground, with the plan's approach and why pasted as the opening argument. Read its `ARGUMENT` as `CONTESTED`.

## Hand it back

`sy:debate` returns `CHANGES` / `CONTESTED` / `READ` (see `${CLAUDE_PLUGIN_ROOT}/agents/debate.md`). Check each `conceded` change yourself and revise the draft for the ones that hold. Present the result as a status update, then close with a single `AskUserQuestion` naming the real candidate options from `CONTESTED` — never a summary that quietly picks a winner; this is a `Question`-mode fork per `user-interaction.md`, not a status update with a question folded in. Record the outcome durably on whichever surface the caller already writes decisions to: `/sy:plan` folds it into the roadmap decision-log delta; `/sy:spec` folds the adversary's strongest objection into the plan's "strongest rejected alternative and why" and any resulting risk into "risks/edge cases"; `/sy:spike` folds it into the verdict comment, alongside the strongest failure cases; `/sy:doit` folds it into its one sign-off the way `/sy:spec` does, and offers a `values-call` as candidate approve options in that same question; `/sy:mvp` folds it into the harvest's decomposition before the coverage manifest; `/sy:whiteboard` closes the debate with its numbered prose round instead of `AskUserQuestion`, and records the result in the board's Decisions table and `notes.md`. The debate transcript itself is never posted — only `sy:debate`'s synthesis and the user's steer are durable.
