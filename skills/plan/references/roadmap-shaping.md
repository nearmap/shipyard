# Roadmap shaping

## Debate before the ladder

Pressure-test the objective's shape and its load-bearing premise unconditionally, with `sy:debate` (`${CLAUDE_PLUGIN_ROOT}/skills/shared/references/debate.md`), and let the user steer the disagreement first.

## Find seams

Locate low-coupling cut points and real dependency order.

Hunt hidden serialization: shared schemas/tables/config, generated artifacts, migrations, deployment order, or API/format compatibility that make apparently parallel work sequential.

## Build the ladder backwards

- Name the capabilities composing the North Star; let conceptual fan-out follow reality.
- Sequence the critical path and identify the parallel-safe set.
- Pick the near horizon using critical-path pressure and uncertainty reduction.

## Create only near executable leaves

At CAPTURE, create only Tasks/Bugs ready to start. Each needs goal, boundary, adjacent interfaces, blockers/dependencies, and enough project context to explain how it fits. Create in `ready-to-spec`, or `backlog` while an open blocker holds it; record dependencies with the tracker's `add-dependency`.

Over `plan.max_active_tasks` (`${CLAUDE_PLUGIN_ROOT}/skills/shared/references/config-values.md`), create only the critical/uncertainty-reducing subset and keep the rest conceptual in the checkpoint.

## Plan stacks on purpose

A stack is a chain of leaves, each built on the code of the one below and shipped as its own PR on top of that one's.

- Plan a stack when a later leaf needs an earlier leaf's code before it merges, and two small reviews are cheaper than one large one. Leaves that share no code stay parallel.
- Record each link: the upper leaf is blocked by the leaf directly below and by nothing else not done, else `/sy:ship` does not stack it (`${CLAUDE_PLUGIN_ROOT}/skills/ship/SKILL.md` § Invariants). Two layers are open at a time: a third waits for the bottom one to land.
- In a chain longer than the cap, activate the bottom layers.
- Layers ship bottom up: each needs the PR of the layer below, and its GATE waits until that PR leaves draft.
