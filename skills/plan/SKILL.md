---
name: plan
description: >-
  Turn a large objective or existing Epic into a living roadmap with a configured cap
  (plan.max_active_tasks) of active Tasks, real seams, dependency order, and flat
  tracker execution.
argument-hint: "[large objective or existing epic key (<epic>)]"
disable-model-invocation: true
effort: high
---

Build or revise one **living Epic roadmap**. The Epic body holds the goals, and its newest `# Current plan` comment the whole current plan; executable Tasks/Bugs remain direct children. End at the roadmap and the active set's status table. Never implement or spec leaves.

Plan against fresh `origin/main` unless the user names another base. Work code read-only. Tracker writes use the `tracker` skill (`/sy:tracker`).

Before anything else, run the tracker preflight (`${CLAUDE_PLUGIN_ROOT}/skills/shared/references/preflight.md`). A failure stops here with its single `## Action needed` block.

$ARGUMENTS

## Invariants

- Work backwards: North Star → capabilities → dependency order → near executable leaves.
- Premise + prior-work check comes first: validate the objective's premise and search for existing, shipped, duplicate, or sibling work (tracker `find-issues` plus a code/PR search); prior delivery or duplication reshapes or ends the roadmap.
- At most the resolved `plan.max_active_tasks` cap of leaves may be active (`ready-to-spec` to `in-review`) at once — resolve per `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/config-values.md`.
- One Task/Bug ≈ one coherent PR, spike or report. Keep far work conceptual until evidence justifies decomposition.
- An issue surfaced mid-ship earns its own leaf only when `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/scope-discipline.md` does not fold it into the current PR.
- Roadmap, Epic and leaf text uses the repository's glossary terms when `skills.glossary` resolves non-null, per `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/glossary.md` § Text.
- The objective is stable; the path adapts to shipped evidence.
- Ask through `AskUserQuestion` only when the answer changes seam, sequence, blocker, or outcome — see `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/user-interaction.md`. At an approval point that authorizes tracker writes, name the mutations the go-ahead covers — create/edit the Epic, create/edit its children, and post the plan checkpoint.

## Scope and delegation

Use `sy:sweep` for large code/ticket/PR/docs surfaces and `sy:seam` only for one unresolved boundary that changes roadmap shape. At most the resolved `limits.max_depth_agents` cap in flight — resolve per `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/config-values.md`. Agent returns are leads; verify decisive spans.

Read durable memory early (`memory_list`), per `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/memory.md`, and refute a lesson this research contradicts with `memory_refute`.

Seed every agent prompt with known anchors and ground already covered.

Briefs and checkpoints are written under `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/context-economy.md`.

## State router

```text
NEW       objective, no Epic yet        → references/new-objective.md
REENTRY   existing Epic                 → references/reentry.md
SHAPING   evidence gathered             → references/roadmap-shaping.md
CAPTURE   roadmap decisions settled     → references/checkpoint-handoff.md
```

Load only the current state's reference.

## Recycle

- Boundary: between SHAPING and CAPTURE, before a Question. Before the Epic exists, key the run-state by a short slug of the objective; CAPTURE posts its `decisions` in the new Epic's first checkpoint.
- Checkpoint: the run-state (`run_state`: `workflow: plan`, the Resume line as `resume_command`, and `next` on every write): the objective as `goal`, its `decisions`, and the evidence already read in `dont_reread`.
- Resume: `/sy:plan <epic>`, or `/sy:plan <slug>` before the Epic exists; either reads that run-state first.

## Completion bar

A planning run that changes the plan ends with one full checkpoint posted, and the Epic body untouched unless the goals changed or it still held an old map. The next checkpoint corrects an overruled one, per the retroactive-honesty invariant in `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/write-integrity.md`.

When every horizon is delivered and every child is `done` for delivered reasons, set the Epic `done`.
