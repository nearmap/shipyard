---
name: spike
description: >-
  Run an exploratory, non-production experiment to decide whether an idea deserves a
  project, and record a directional verdict plus a /sy:plan-ready brief when warranted.
argument-hint: "[problem, success bar, and data anchors]"
disable-model-invocation: true
effort: high
---

Answer: **is this idea worth a proper project?** Write no production code.

$ARGUMENTS

Before anything else, run the tracker preflight (`${CLAUDE_PLUGIN_ROOT}/skills/shared/references/preflight.md`); a failure stops here with its single `## Action needed` block.

Create/load the spike Task via the `tracker` skill (`/sy:tracker`): discover candidate hackday Epics in the configured project, let the user choose the parent via `AskUserQuestion` (`${CLAUDE_PLUGIN_ROOT}/skills/shared/references/user-interaction.md`), create the Task, set it `in-progress`, and self-assign. To resume an existing Task, read its run-state (`run_state {"ticket": "<key>"}`), then `get-issue` with `latest_comment_heading: "# Spike checkpoint"`, in full only when that finds none, and resume from the next step.

## Routing

- small cohesive evidence ⇒ read directly;
- broad archaeology ⇒ `sy:sweep`;
- one load-bearing production/data path ⇒ `sy:trace`, at most the resolved `limits.max_depth_agents` cap in flight — resolve per `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/config-values.md`.

Returned briefs are leads. Verify decisive spans and own the experimental conclusions. Seed every agent prompt with known anchors — paths, symbols, data locations — and name ground already covered.

## 1. Establish the baseline

Locate the real production behaviour and enough representative data to reproduce it offline. Treat production as a **baseline/reference implementation**, not an oracle: the experiment may exist because production is wrong.

Validate baseline fidelity against known examples before comparing alternatives. Record any irreducible mismatch.

## 2. Validate reproduction

A failed reproduction is not yet a negative result. First verify:

- premise;
- data selection;
- baseline fidelity;
- ordering/configuration assumptions;
- sampling bias.

If the problem still does not reproduce, report that plainly.

## 3. Design the experiment

Define:

- falsifiable success bar;
- comparison baseline;
- primary metric(s);
- regression metric(s) in the opposite direction;
- representative and adversarial slices;
- controls for leakage/confounding where relevant.

Surface to the user via `AskUserQuestion` only when a load-bearing choice changes the experiment or verdict interpretation.

## 4. Measure gain and regression

Measure both directions. Use representative shapes and report uncertainty/sampling limits. Prefer direct metrics over proxy storytelling. A long run gets a stall watch (`${CLAUDE_PLUGIN_ROOT}/skills/shared/references/stall-watch.md`).

Every material empirical or spatial claim must be directly inspectable in a figure, table, or number, whichever is clearest.

## 5. Stress-test sampling

Probe boundary cases, failure clusters, and slices where the proposed approach should plausibly lose. Look specifically for evidence against the preferred hypothesis.

## 6. Produce the artifact

Create one standalone, reproducible artifact folder with:

- README with the exact environment and commands to rerun;
- data anchors or retrieval instructions;
- baseline reproduction;
- alternative implementation;
- metrics in both directions;
- figures/tables/numeric evidence;
- limitations and unresolved questions.

Plots follow the repository's own standards.

## 7. Record the verdict

Before posting it, pressure-test the directional conclusion with `sy:debate` unconditionally, not only when the result looks contested (`${CLAUDE_PLUGIN_ROOT}/skills/shared/references/debate.md`).

Post a tracker verdict comment. Its `human` part is the call being made:

- TL;DR verdict;
- strongest failure cases;
- recommendation: stop, iterate another spike, or start `/sy:plan`.

Its `agent_detail` part is what a later session reruns or cites from:

- headline gain and regression numbers;
- baseline-fidelity confidence;
- artifact path/link.

If the idea clears the bar, write a `/sy:plan` brief that states the opportunity, evidence, success bar, constraints, failure modes, and the next unanswered project-level questions. Link it from the verdict.

Once the verdict is durable, ask the person in one batched `AskUserQuestion` call whether to close the spike Task, and whether the decision is replace-now or adopt-later; a spike they want to iterate stays open. Record their answer on the verdict, and set the Task's status to `done` via the `tracker` skill only when they chose to close it. End with the Task key/link, artifact path, verdict, and `/sy:plan <brief>` kickoff when applicable.

## Recycle

- Boundary: between experiments, before a Question.
- Checkpoint: the run-state (`run_state`: `workflow: spike`, the Resume line as `resume_command`, and `next` on every write), written after every experiment: the question as `goal`, and the baseline's status and each experiment's result and artifact path in `done`. Post a `# Spike checkpoint` comment only when a load-bearing choice changed: every decision so far, each with its reason (`${CLAUDE_PLUGIN_ROOT}/skills/shared/references/context-recycle.md` § Every decision survives a resume).
- Resume: `/sy:spike <key>`.
