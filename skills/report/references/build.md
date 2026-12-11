# BUILD: markdown first, then three layers, each reviewed before the next

The build never starts with the finished artifact. It starts with markdown, because a change to text is cheaper than a change to a built page, and it adds cost only once the cheaper layer is agreed.

## The work tree

In the task's worktree, one folder holds the analysis:

- one numbered script per question or section (`s01_<name>.py`, `s02_...`), each writing its results as keyed values to `out/<name>.json`;
- `run.sh`, which runs every script in order from a clean checkout;
- `report.md`, the draft, with every number written as a `{{key}}` placeholder, each section headline as a `> ` line, and each figure as `![caption](figs/<name>.svg)`;
- `figs/`, written by one script per figure from `out/*.json`. Use the host repo's plotting standard when it has one; otherwise write SVG directly, since no plotting library can be assumed. Rasterise a figure for `sy:img-inspector` with headless Chromium on a white background. Do not use `rsvg-convert`: it fills every CSS colour it cannot resolve with black, so the inspector sees a black image;
- `fill.py`, which writes `report.filled.md` from `report.md` and `out/*.json`. A placeholder may name a format (`{{key:.1f}}`); a boolean fills as a word, never `True`. It fails on an unknown key, a missing value, or an empty value not on its allowlist;
- `render.py`, which turns `report.filled.md` into one self-contained page, with figures inlined, and runs the redaction grep (`handover.md` § Final checks) before every publish. The grep strips `data:` URIs before it matches, so image bytes never trip it. A page with many photos, such as a review page, keeps them out of the HTML: publish them as files beside the page, re-encoded as JPEG at quality 70 or less, so the page stays well under the publish limit.

Scripts are portable. Each one reads the data root from one environment variable that `run.sh` sets, and no script holds an absolute path. Someone else can then run `run.sh` on their own machine against their own copy of the data.

Extracted data lives outside every worktree, under `scratch_dir {"identifier": "<task>"}/data/`. Post each dataset's path, row count and sha256 to the ledger, so that a later session reuses it instead of extracting it again. Edit the analysis inline, and use `sy:slice` only for a bounded code change outside it. Verbose logs go to the scratch directory, and only failures and summary lines are read back.

## Background jobs

Every background job (an extraction, a compute run, a model batch, a render) follows one rule:

A job expected to take under a minute runs in the foreground after its pilot; a longer one runs in the background.

1. **Pilot.** Run it first on a slice that holds at least one item of every kind of input: each data type, source, class or format the full run will meet. Read back the row counts, the asserts and the wall time. The pilot checks types, joins and units; an assert that needs full coverage, such as a floor or a count per item, is checked on the full run.
2. **Measure.** From the pilot, compute the full run's expected time and spend. Record them in the run-state.
3. **Start.** Start the full job as a background command with a progress file. Never poll it in context. Start a stall watch beside it (`${CLAUDE_PLUGIN_ROOT}/skills/shared/references/model-dispatch.md` § Waiting on a dispatch), so a stuck job wakes the session.
4. **Report.** Every status turn carries its progress and ETA.
5. **Stop on failure.** A failure stops the job and is reported with its first error line. It is never retried silently.

A model-judge job also runs the leakage audit before its pilot (`review.md` § Readers, the claims reader). Its prompt carries no dates, order words, or cues that tell the judge which answer is expected. It has a control arm, where the same item is shown twice, to measure the judge's own noise.

## Layers

1. **Content.** `report.md` with every section on the board, its numbers filled, and its examples chosen by query over their metadata, each stating the point it proves. Publish it as a plain document artifact so that the person can comment on it.
2. **Complexity.** Figures, tables, variants and the depth each audience needs. Add the anticipated variants (the paired quantity, the other denominator, a threshold sweep, the unfiltered population) where a section's claim rests on one cut. Render each figure in two or three forms on its first pass, such as another chart type, a log or linear scale, or a split by group, and lay them side by side, so that the person picks by comment instead of waiting for a redraw. Drop the forms not picked when the section's round closes. Render figures in parallel, as background jobs when they are slow. Every figure goes through `sy:img-inspector`.
3. **Visual style.** Production rigour only, or when the person asks for it (`SKILL.md` § Rigour). The designed artifact, built from the same `report.md` and `out/*.json`. Load the artifact design guidance before you write the page (the `artifact-design` skill when it is installed, else the artifact server's `design` topic). Keep the page type that the earlier layers used, so it stays edited in place. It has a headline per section and details that open on demand, and the agent view (`handover.md` § Two views).

Work the board did not list, such as a script a section turns out to need, is added with an `Assumption:` line and its card is updated. One artifact carries the whole output: each layer republishes it, so it is edited in place, and each layer publishes only after its readers have run. A variant never overrides a recorded decision. A population the plan excluded may appear as a labelled variant, but never in a headline number. Each layer ends in REVIEW (`review.md`). Layers advance per section: a section moves to its next layer when its review round has closed, or when the person says go on while its comments are open, which then carry into the next round. The visual-style layer covers the whole page, so it starts when every section of the version is past the content layer, or when the person asks for it.

## Style contract

Fixed in the plan's format lane and applied to every layer:

- **Audience and depth** from the brief, per section.
- **Words.** Use the glossary terms and their spelling; standard terms of the field over coined ones. Write short, active sentences with one idea each. Define every abbreviation on first use.
- **Numbers.** Each headline number carries a one-line method: what was counted, the denominator and the unit. State the population behind each number. Any claim that reads as strong points at its evidence.
- **Baseline.** Give the result against ground truth first, then the comparison between methods.
- **Doc purpose.** Keep out what the format lane excludes. When a reviewer asks for content that belongs to another document, name that document.
