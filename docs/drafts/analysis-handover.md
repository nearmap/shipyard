# Draft: the analysis handover (Phase 5, non-PR outputs)

Status: draft from the `/sy:report` MVP. It is written from one reference analysis run and the team's discovery files, before any pilot run. Pilot runs will confirm, change or drop each part.

## The gap

Phase 5 standardises the outputs of paths that end in a spec or a PR. Much analysis work ends in neither: it ends in a report, a dashboard, a dataset or a labelled set. Today each person hands these over in their own shape, so a reader, or the next agent, has to work out what was checked, what was assumed and how to reproduce it.

## Proposal: an analysis record

Add one row to the roadmap's handover formats.

| Handover | What it holds | Why it exists |
|---|---|---|
| Analysis record | A fixed core: the question, scope and audience; the result, each headline number with a one-line method; each target and floor, marked met or not met; the assumptions and who decided each; the checks run; the caveats; how to reproduce it. It adds the extra sections its output type needs, which the run defines at its start. A human view and an agent view are built from one source. | An analysis is trusted for its checks and assumptions, not its look. The next person or agent needs both, without asking. |

It is a heavier form of the evidence record. A spike's evidence record sets a success bar and returns a verdict. An analysis record answers a question for an audience, and carries the targets and floors in place of a success bar.

## Where it lives

The artifact is the primary record. It is edited in place, so a correction never leaves a stale copy behind. The record store holds a short pointer: the question, the headline answer, the artifact link and version, the commit and the dataset hashes. When the output is a folder or a dataset, an `AGENTS.md` beside it holds the agent view.

Shipyard holds no list of output types. A run names its type at the start and agrees the extra sections with the person. If the same type keeps recurring, a repo can record its extras as its own default.

## What stands in for the gate

A code gate fits analysis badly: rounds hunt for code defects while the costly errors in analysis are a guessed definition, a biased baseline or a number nobody can trace. In place of the gate, every layer of the output goes through:

- a pilot run of every background job, on a slice that covers every kind of input;
- each target and floor checked and marked met or not met;
- numbers filled from computed outputs, never typed by hand, with one source key per number and a check that it agrees everywhere it appears;
- a leakage audit of any model-judge prompt, with a control arm;
- adversarial readers: one on readability and explainability, one on claims, one on bias and baseline;
- figure inspection on every rendered figure.

A known flaw is fixed or left out. It is never shipped with a caveat in its place.

These map onto acceptance-check kinds the roadmap already names: a metric against a baseline and threshold (targets and floors), an output against a reference with a tolerance (source-key consistency), and a pipeline run (the pilot).

## Where the person decides

- The question, audience, depth and the consumer's own definitions, at intake.
- The plan: a board of section cards they can rearrange at any point; work starts without its sign-off, and scope can grow or a new version start mid-run.
- Each assumption the agent cannot settle. Most go into the artifact's Open questions section, answered one at a time; a question goes in chat only when the next step cannot start without it.
- Each layer, through comment rounds on the artifact.
- Every outward action: sharing, uploading to a shared place, writing outside the task.

## Retro outcome measures

The retro has no measured outcome for analysis work yet. These candidates come from the friction the reference run and the discovery files show. Each is cheap to count from the run's own record:

- **reruns after a failed run**: background jobs restarted because a pilot did not cover an input kind;
- **figures regenerated after first inspection**;
- **corrections of a result**: comments that change a definition, a baseline or a number, as against wording;
- **relabels**: a comment that had to be made twice because its first fix changed only a label;
- **conclusion reopened**: the record's answer changed after hand-over;
- **comments per round and rounds per layer**: whether review concentrates on the plan, where change is cheap.

The first pilot runs decide which of these are recorded in the run record.

## Open

- Whether the analysis record is a format of its own or a mode of the evidence record.
- Whether a repo can make a PR for the analysis code optional, with the commit on the task branch as the reference.
- How a record follows the output when the artifact is shared outside the team.
