---
name: spike
description: >-
  Run an exploratory, non-production experiment to decide whether an idea deserves a
  project, or to answer a question a roadmap waits on, and record a directional verdict.
argument-hint: "[<task>, or problem, success bar, and data anchors]"
disable-model-invocation: true
effort: high
---

Answer: **is this idea worth a proper project?** For a planned Task (its Epic has a `# Current plan` comment or a `Plan checkpoint` footer), answer its Epic's question instead. Write no production code.

$ARGUMENTS

Before anything else, run the tracker preflight (`${CLAUDE_PLUGIN_ROOT}/skills/shared/references/preflight.md`); a failure stops here with its single `## Action needed` block.

Create/load the spike Task via the `tracker` skill (`/sy:tracker`): an existing Task keeps its Epic; for a new one, discover candidate hackday Epics, let the user choose the parent via `AskUserQuestion` (`${CLAUDE_PLUGIN_ROOT}/skills/shared/references/user-interaction.md`), and create it. Set it `in-progress`, and self-assign. To resume an existing Task, read its run-state (`run_state {"ticket": "<key>"}`), then `get-issue` with `latest_comment_heading: "# Spike checkpoint"`, in full only when that finds none, and resume from the next step.

## Routing

- small cohesive evidence ⇒ read directly;
- broad archaeology ⇒ `sy:sweep`;
- one load-bearing production/data path ⇒ `sy:trace`, at most the resolved `limits.max_depth_agents` cap in flight — resolve per `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/config-values.md`.

Returned briefs are leads; verify decisive spans. Seed every agent prompt with known anchors and ground already covered.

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

If it still does not reproduce, say so.

## 3. Design the experiment

Define:

- falsifiable success bar;
- comparison baseline;
- primary metric(s);
- regression metric(s) in the opposite direction;
- representative and adversarial slices;
- controls for leakage/confounding where relevant.

Use `AskUserQuestion` only when a choice changes the experiment or verdict.

## 4. Measure gain and regression

Measure both directions. Report uncertainty and sampling limits. Prefer direct metrics to proxies. A long run gets a stall watch (`${CLAUDE_PLUGIN_ROOT}/skills/shared/references/stall-watch.md`).

Every material claim must be inspectable in a figure, table, or number.

## 5. Stress-test sampling

Probe boundary cases, failure clusters, and slices where the proposed approach should plausibly lose. Look for evidence against the preferred hypothesis.

## 6. Produce the artifact

Create one standalone, reproducible artifact folder with:

- README with the exact environment and commands to rerun;
- data anchors or retrieval instructions;
- baseline reproduction;
- alternative implementation;
- metrics in both directions;
- figures/tables/numeric evidence, plots to the repository's standards;
- limitations and unresolved questions.

## 7. Record the verdict

Before posting, pressure-test the conclusion with `sy:debate` unconditionally (`${CLAUDE_PLUGIN_ROOT}/skills/shared/references/debate.md`).

`post-comment` it with `record: {"kind": "spike", "fields": {"artifact": "<path or link>", "room_findings": [{"answer": "<task>/<answer>", "what": "<what goes against it>"}]}, "sources": [{"what": "roadmap", "ref": "<url>"}]}`, `[]` for none, `sources` only from a roadmap. `human`, the call being made:

- TL;DR verdict;
- strongest failure cases;
- recommendation: stop, iterate another spike, or start `/sy:plan`; for a planned Task, what its Epic plans next.

`agent_detail`:

- headline gain and regression numbers;
- baseline-fidelity confidence.

If a new idea clears the bar, write a `/sy:plan` brief that states the opportunity, evidence, success bar, constraints, failure modes, and the next unanswered project-level questions. Link it from the verdict.

Once the verdict is durable, ask the person in one `AskUserQuestion` whether to close the spike Task, and whether the decision is replace-now or adopt-later; one they want to iterate stays open. Post their answer in a second, whole verdict. Set the Task `done` only if they close it. End with the Task key/link, artifact path, verdict, and `/sy:plan <brief>` if written, or `/sy:plan <epic>` for a planned Task.

## Recycle

- Boundary: between experiments, before a Question.
- Checkpoint: the run-state (`run_state`: `workflow: spike`, the Resume line as `resume_command`, and `next` on every write), written after every experiment: the question as `goal`, and the baseline's status and each experiment's result and artifact path in `done`. Post a `# Spike checkpoint` comment only when a load-bearing choice changed: every decision so far, each with its reason (`${CLAUDE_PLUGIN_ROOT}/skills/shared/references/context-recycle.md` § Every decision survives a resume).
- Resume: `/sy:spike <key>`.
