---
name: report
description: >-
  Run one analysis from question to hand-over: a report, a dashboard, a dataset or any other output that is not a PR.
  Plan it on a whiteboard while change is cheap, draft it as markdown, build it up in layers, and review every layer
  adversarially and with you through artifact comments. It hands over one artifact with a human view and an agent view.
argument-hint: "<task>, or a free-text goal"
disable-model-invocation: true
effort: high
---

Run one analysis whose output is a document, not a merge. The expensive mistakes in analysis work are a wrong question, a guessed definition, a thin first draft and a number nobody can trace. So this skill spends its effort before the build, on a plan you can still move around, and it puts every layer of the result in front of an adversarial reader before you see it.

Before anything else, run the tracker preflight (`${CLAUDE_PLUGIN_ROOT}/skills/shared/references/preflight.md`); a failure stops here with its single `## Action needed` block.

$ARGUMENTS

## Rebuild first

On every invocation, and after any compaction or resume, before other work:

1. `run_state {"ticket": "<task>"}`; with none, this is INTAKE. It holds the phase, the open questions, the artifact URLs and versions, the head SHA and the next step.
2. `get-issue` with `latest_comment_heading: "# Report ledger"` and read that entry's `agent_detail`: the brief, the style contract, the record's extra sections, every decision. The newest entry is a full snapshot.
3. Re-read the reference for the current phase. A reference read earlier in this session is only a summary after compaction.

## Invariants

- **Rigour is chosen at intake, and it sets the path** (§ Rigour). A quick investigation runs a short path; a production report runs every step below. A quick result can be promoted later as its next version.
- **The plan is cheap and comes first, but it is not a gate.** The whiteboard plan (`references/plan.md`) is where a change costs least. Work does not wait for its approval: a first pass on the pilot slice starts when the board is published, so you judge the approach from a first result. Only a full run whose method has an open question waits for your answer. Comments are live or collected, as you choose (`references/review.md` § Comment modes): when you say you are collecting comments, nothing acts until you say go, and that one go acts on all of them.
- **Scope and output change mid-run** (§ Iteration). A change is a new card or a new version, never a restart.
- **Markdown first, then layers.** The first draft is markdown, with every number written as a `{{key}}` placeholder that is filled from computed outputs. The draft grows in three layers, each reviewed before the next: content, then complexity (figures, variants, depth), then visual style (`references/build.md`).
- **Every layer is reviewed twice.** First adversarial readers run, one of them on readability and explainability alone. Then you review through artifact comments (`references/review.md`).
- **A finding is fixed or left out.** A known flaw, such as a leaked cue in a judge prompt or a biased baseline, is never shipped with a caveat in place of a fix.
- **No number is typed by hand.** Each number has one source key, the same key gives the same value in every section, and a number written in a comment reply is checked like one in the report.
- **Assumptions are recorded, and the ones the agent cannot settle are put to you.** The agent decides what it can and records each as an `Assumption:` line with its reason. The rest go into the artifact's Open questions section, one per question for you to answer in its own comment, or into an `AskUserQuestion` when the next step cannot start without the answer and no background job is running. A chat question holds every job notification until you answer it, so a job that fails meanwhile goes unnoticed: while a job runs, the question goes into Open questions, and the status turn names it. Each option you offer names something you have checked exists.
- **Never idle while work runs.** While a job or a reader runs, do the next work that does not need its result: the next section's scripts, the next layer's figures, the agent view. End a turn only when nothing is left that can start. That turn's last line says whether anything is needed from you, and what the session waits on: "Nothing needed from you: continuing when <job or reader> returns (ETA <t>)." A bare status line reads as a wait on you.
- **Your word sets scope, never the agent's reading of it.** The agent never skips a layer or drops a section on its own. When a reply could mean "release this now" or "go on", ask with `AskUserQuestion`.
- **Background work is piloted first.** Every background job (an extraction, a compute run, a model batch, a render) runs first on a slice that covers every kind of input, and is measured. It then starts on its own. Every status turn carries its progress and ETA. A failure stops and is reported, never retried silently.
- **The artifact is the hand-over.** It holds the human view and an agent view built from the same source, and it is edited in place. The tracker gets a short pointer comment (`references/handover.md`).
- **Outward actions stay with you.** Sharing an artifact, uploading to a shared location, or writing outside the task's scratch and branch each needs your word.
- Talking to you follows exactly one of three modes per turn: status update, `AskUserQuestion`, or an isolated `## Action needed` block. See `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/user-interaction.md`.
- Tracker mechanics belong to the `tracker` skill (`/sy:tracker`); this skill names canonical verbs only. Human-facing comments go through `/sy:tighten` before posting.
- Config values (`worktree.root`, scratch dir) resolve per `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/config-values.md`.

## State router

Classify before loading detailed procedure:

```text
INTAKE    no Task, or no `# Report ledger` with an approved brief → references/intake.md
PLAN      brief approved, no board published                       → references/plan.md
BUILD     board published, a section's layer in progress           → references/build.md
REVIEW    a layer drafted, its review not closed                   → references/review.md
HANDOVER  you say release                                          → references/handover.md
NEXT      a version released, and a new ask on the Task            → references/plan.md § Next version
```

Load only the reference for the current phase. BUILD and REVIEW alternate once per layer. Sections can be at different layers: route on the section that the turn works on. A change of goal or audience goes back to PLAN for the sections it touches, never to INTAKE.

## Rigour

Intake asks this first (`references/intake.md`), unless the Task already says it:

- **Quick investigation**: an answer for you or your team, soon. No board artifact: the plan is a short card list at the top of the content draft. Layer 1 is the content draft; layer 2 builds figures with their variants; there is no visual-style layer unless you ask for it. Only the claims reader runs, once per layer. `sy:img-inspector` checks each figure. Every number still comes from a source key, and background jobs are still piloted.
- **Production report**: for a reader outside the team, or for a decision that rests on it. Every step in this skill runs.

To promote a quick result, release it as a version, then start the next version at production rigour. The next version reopens every card, runs the readers that were skipped, and adds the style layer.

## Iteration

Analysis scope moves as results come in. Two moves are normal:

- **Scope grows mid-run.** A new question, section, audience, target or data source becomes a card marked added, with its reason, and a ledger decision that amends the brief. The new card starts at the content layer, and the other sections stay at their layers (`references/plan.md` § Changing the board).
- **A new version.** You may release a version at any point, with the sections still open listed in it (`references/handover.md` § Versions). A later ask on the same Task starts the next version. The board carries over, only the cards that the ask touches reopen, and the record keeps one line per version that says what changed and why.

A change that reverses a decision is a new decision with its reason. The old card stays on the board, marked superseded.

## Status line

Every status turn opens with one line, leaving out each field that does not exist yet:

```text
<task> · <quick | production> · version <v> · <phase> · layers <lowest>-<highest>/<2 | 3> · artifact v<N> · comments <live | collect k> · open questions <k> · jobs <name p% ETA> · head <sha>
```

## Agents

- `sy:sweep` for breadth over large data sources or prior work. It returns its report inline and writes no file.
- `sy:trace` for one load-bearing data path or join, at most the resolved `limits.max_depth_agents` cap in flight.
- `sy:slice` for bounded code and document edits in the task's worktree.
- `sy:img-inspector` for every rendered figure and page (`${CLAUDE_PLUGIN_ROOT}/skills/shared/references/image-inspection.md`). No image is read in this session.
- The adversarial readers in `references/review.md`.

There is no code-review gate and no ship worker: the readers above stand in for them.

## Recycle

- Boundary: at each phase change, and between REVIEW rounds.
- Checkpoint: the run-state (`workflow: report`, `resume_command: /sy:report <task>`, the phase, the open questions, artifact URLs and versions, running jobs, and `next` on every write), plus a `# Report ledger` entry for any decision not yet posted. After a compaction, the SessionStart hook prints this run's resume block.
- Resume: `/sy:report <task>`.
