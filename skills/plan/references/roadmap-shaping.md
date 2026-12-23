# Roadmap shaping

## Debate before the ladder

Pressure-test the objective's shape and its load-bearing premise unconditionally, with `sy:debate`, before building the ladder. See `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/debate.md` for dispatch, and let the user steer the disagreement first.

## Find seams

Locate low-coupling cut points and real dependency order.

Hunt hidden serialization: shared schemas/tables/config, generated artifacts, migrations, deployment order, or API/format compatibility that make apparently parallel work sequential.

## Build the ladder backwards

- Name the capabilities composing the North Star; let conceptual fan-out follow reality.
- Sequence the critical path and identify the parallel-safe set.
- Pick the near horizon using critical-path pressure and uncertainty reduction.
- Existing active work counts against the resolved `plan.max_active_tasks` cap (resolve per `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/config-values.md`).

## Create only near executable leaves

Create only Tasks/Bugs ready to start: one PR, one spike question or one report each. Each needs goal, boundary, adjacent interfaces, blockers/dependencies, and enough project context to explain how it fits. Create direct under the Epic in `ready-to-spec`, or `backlog` while an open blocker holds it; record dependencies with the tracker's `add-dependency`.

Over the cap, create only the critical/uncertainty-reducing subset and keep the rest conceptual in the checkpoint.

## Plan stacks on purpose

A stack is a chain of leaves where each one builds on the code of the one below it, and each ships as its own PR on top of the PR below.

- Plan a stack when a later leaf needs an earlier leaf's code before that code merges, and reviewing the two PRs apart is cheaper than reviewing one large PR. Leaves that share no code stay parallel.
- Record each link with `add-dependency`: the upper leaf is blocked by the leaf directly below it, and by nothing else that is not done. `/sy:ship` stacks a Task on its blocker's open PR only when that blocker is its one not-done blocker (`${CLAUDE_PLUGIN_ROOT}/skills/ship/SKILL.md` § Invariants). Detection stacks only on a blocker based on the target, so two open layers at a time: a third waits for the bottom layer to land.
- Every layer counts against `plan.max_active_tasks`. In a longer chain, activate the bottom layers.
- Layers ship bottom up: `/sy:ship` on a layer needs the PR of the layer below to exist, and its GATE starts only after that PR leaves draft. Each person who ships a layer needs `gh extension install github/gh-stack`, and the stack lands as one `gh stack merge`.

When shape decisions are settled, load `checkpoint-handoff.md`.
