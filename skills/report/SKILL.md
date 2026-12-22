---
name: report
description: >-
  Run one analysis from question to hand-over: a report, a dashboard, a dataset or any other output that is not a PR.
  Plan it as cards, draft it in markdown, build it up in layers, and review each layer adversarially and with you
  through artifact comments. It hands over one artifact with a human view and an agent view.
argument-hint: "<task>, or a free-text goal"
disable-model-invocation: true
effort: high
---

Run one analysis whose output is a document, not a merge. What costs most is a wrong question, a guessed definition, a thin first draft or a number nobody can trace, so spend the effort before the build and put each layer in front of an adversarial reader before the person sees it.

A request for only a plan or only a review goes straight to § One part only. For any other, first run the tracker preflight (`${CLAUDE_PLUGIN_ROOT}/skills/shared/references/preflight.md`); a failure stops here with its single `## Action needed` block.

$ARGUMENTS

## Rebuild first

On every invocation, and after any compaction or resume, before other work:

1. `run_state {"ticket": "<task>"}`: the phase, open questions, artifact URLs and versions, head SHA and next step.
2. `get-issue` with `latest_comment_heading: "# Report ledger"`: the newest entry's `agent_detail` is a full snapshot of the rigour, the brief, the style contract, the record's extra sections and every decision.
3. Re-read the current phase's reference: after a compaction, an earlier read is only a summary.

## State router

When more than one row matches, the lowest one wins:

```text
INTAKE    no Task, or no `# Report ledger` with an approved brief → references/intake.md
PLAN      brief approved, no board or card list yet                → references/plan.md
BUILD     board published (at quick rigour: card list written)     → references/build.md
REVIEW    a layer drafted, its review not closed                   → references/review.md
HANDOVER  the person says release                                  → references/handover.md
NEXT      a version released, and a new ask on the Task            → references/plan.md § Next version
```

Load only the current phase's reference. BUILD and REVIEW alternate once per layer; sections can be at different layers, so route on the section this turn works on. A change of goal or audience goes back to PLAN for the sections it touches, never to INTAKE. A released version with no new ask is finished: report it and stop.

## Rigour

Rigour sets how many reviews run, never how careful the analysis is. When neither the Task nor the person names one, start quick and say so.

- **Quick**: an answer for the person or their team, soon. The plan is a card list at the top of the draft, there are two layers, and only the claims reader runs.
- **Production**: for a reader outside the team, or a decision that rests on it. Every step runs.

A quick result is promoted as its next version (`references/plan.md` § Next version).

## Rules for every phase

- **Scope is the person's.** Never skip a layer or drop a section on your own. When a reply could mean "release this now" or "go on", ask with `AskUserQuestion`. They may change scope at any point, which is a card change and never a restart (`references/plan.md` § Changing the board), and release at any layer.
- **The analysis holds still.** A metric, scoring rule, population or table's columns change only when the person asks or a recorded decision says why; say so in the turn where it changes. What the person dropped stays dropped in every later table. Finish the investigation in hand before you open another, and offer a new idea as a card instead of running it.
- **Assumptions.** Decide what you can, and record each as an `Assumption:` line with its reason. A choice inside a script counts: how an item is scored, what is dropped, pooled or counted once, which metric leads. State it before you show the first number that rests on it.
- **Questions.** What you cannot settle goes into the artifact's Open questions section, each question answerable in its own comment. Use `AskUserQuestion` only when the next step cannot start without the answer and no background job is running: a chat question holds every job notification, so a job that fails meanwhile goes unseen. While a job runs, the status turn names the open question instead. Ask only what the person can answer from what they have seen; when it needs background, explain in plain sentences first and let them reply in their own words. Each option names, by its meaning and never by a letter or code, something you checked exists.
- **Claims in chat.** Before you tell the person a fact about their data (a source is missing, a job is needed, why a number moved), check it and name what you checked. Otherwise call it a guess and name the check that would settle it.
- **Never idle while work runs.** Do the next work on the board that does not need the pending result: the next section's scripts, the next layer's figures, the agent view. Waiting is never a reason to start a new analysis. End a turn only when nothing can start, and say last whether anything is needed and what the session waits on: "Nothing needed from you: continuing when <job or reader> returns (ETA <t>)."
- **Outward actions need the person's word**: sharing an artifact, uploading to a shared location, writing outside the task's scratch and branch.
- Each turn is one mode of `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/user-interaction.md`: status, `AskUserQuestion`, or an isolated `## Action needed` block.
- Tracker mechanics belong to `/sy:tracker`; this skill names canonical verbs only. Human-facing comments go through `/sy:tighten` before posting. Config values resolve per `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/config-values.md`.

## One part only

For only a plan, or only a review of a draft the person already has, run that part alone, at quick rigour unless they ask for more. It needs no Task: skip the preflight, § Rebuild first, the router, intake, the branch, the run-state and the ledger. Write nothing to the tracker, and publish nothing unless they ask.

- **Only a plan** (`references/plan.md` § The cards) needs the question and the data sources. Write the card list, show it, and stop. Start no job.
- **Only a review** (`references/review.md` § Readers) needs the draft, its question and reader, and the scripts and outputs behind its numbers; name the checks that could not run without one of these. Return the findings in chat and stop. Change the draft only when they ask.

Ask only for a missing item from that list. At the end, offer the full run once.

## Status line

Every status turn opens with one line, leaving out each field that does not exist yet:

```text
<task> · <quick | production> · version <v> · <phase> · layers <lowest>-<highest>/<2 | 3> · artifact v<N> · comments <live | collect k> · open questions <k> · jobs <name p% ETA> · head <sha>
```

Below it, in plain sentences: what was built or found since the last turn, the one thing to read first with its link, and what is wanted from the person, if anything. Never leave them to open files to find out.

## Agents

- `sy:sweep` for breadth over large data sources or prior work; it returns its report inline and writes no file.
- `sy:trace` for one load-bearing data path or join, at most the resolved `limits.max_depth_agents` in flight.
- `sy:slice` for a bounded code change outside the analysis folder, in the task's worktree.
- `sy:img-inspector` for every rendered figure and page (`${CLAUDE_PLUGIN_ROOT}/skills/shared/references/image-inspection.md`). Read no image in this session.
- The readers in `references/review.md`, which stand in for a code-review gate and a ship worker: run neither.

## Recycle

- Boundary: at each phase change, and between REVIEW rounds.
- Checkpoint: the run-state (`workflow: report`, the Resume line as `resume_command`, the phase, open questions, comment mode, artifact URLs and versions, running jobs, and `next` on every write), plus a `# Report ledger` entry for any decision not yet posted.
- Resume: `/sy:report <task>`.
