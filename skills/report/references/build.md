# BUILD: markdown first, then layers, each reviewed before the next

## The work tree

In the task's worktree, one folder holds the analysis:

- one numbered script per question or section (`s01_<name>.py`, `s02_...`), each writing its results as keyed values to `out/<name>.json`;
- `run.sh`, which runs every script in order from a clean checkout;
- `report.md`, the draft, with every number written as a `{{key}}` placeholder and never typed by hand, each section headline as a `> ` line, and each figure as `![caption](figs/<name>.svg)`;
- `figs/`, written by one script per figure from `out/*.json`. Use the host repo's plotting standard when it has one; otherwise write SVG directly, since no plotting library can be assumed. Rasterise a figure for `sy:img-inspector` with headless Chromium on a white background, never `rsvg-convert`, which fills every CSS colour it cannot resolve with black;
- `handover.tmpl.md`, the record's template (`handover.md` § The record). On the page, the record comes after the report body;
- `fill.py`, which writes `report.filled.md` from `report.md` and `out/*.json`. A placeholder may name a format (`{{key:.1f}}`); a boolean fills as a word, never `True`. It fails on an unknown key, a missing value, or an empty value not on its allowlist;
- `render.py`, which turns `report.filled.md` into one self-contained page with figures inlined, and before every publish runs the redaction grep (`handover.md` § Final checks) with `data:` URIs stripped, so image bytes never trip it. A page with many photos publishes them as files beside it, re-encoded as JPEG at quality 70 or less, to stay well under the publish limit.

Scripts are portable: each reads the data root from one environment variable that `run.sh` sets, made absolute before it changes folder, and none holds an absolute path.

Extracted data lives outside every worktree, under `scratch_dir {"identifier": "<task>"}/data/`. Post each dataset's path, row count and sha256 to the ledger, so a later session reuses it. Edit the analysis inline. Verbose logs go to the scratch directory; read back only failures and summary lines.

## Background jobs

Every extraction, compute run, model batch and render follows these steps. A job expected to take under a minute runs in the foreground after its pilot; a longer one in the background.

1. **Pilot** it on a slice with at least one item of every kind of input the full run will meet: each data type, source, class or format. Read back the row counts, the asserts and the wall time. An assert that needs full coverage, such as a floor or a count per item, is checked on the full run.
2. **Measure.** Record the full run's expected time and spend, from the pilot, in the run-state.
3. **Start** the full job with a progress file and a stall watch (`${CLAUDE_PLUGIN_ROOT}/skills/shared/references/stall-watch.md`). Never poll it in context.
4. **Report** its progress and ETA in every status turn.
5. **Stop on failure** and report its first error line. Never retry silently.

A model-judge job also passes the claims reader's leak audit before its pilot (`review.md` § Readers): its prompt carries no dates, order words or other cues to the expected answer. A control arm shows the judge the same item twice, to measure its own noise.

## Layers

1. **Content.** `report.md` with every section on the board, its numbers filled, and its examples chosen by query over their metadata, each stating the point it proves. Publish it as a plain document artifact, so the person can comment on it.
2. **Complexity.** Figures, tables, variants and the depth each audience needs. Where a claim rests on one cut, add the variants a reader would ask for (the paired quantity, the other denominator, a threshold sweep, the unfiltered population). Render each figure in two or three forms on its first pass, such as another chart type, a log or linear scale, or a split by group, stacked at full width, so the person picks by comment; drop the forms not picked when the section's round closes. Render figures in parallel. Every figure goes through `sy:img-inspector`.
3. **Visual style**, at production rigour or when the person asks. The designed artifact, from the same `report.md` and `out/*.json`: a headline per section, details that open on demand, and the agent view (`handover.md` § Two views). Load the artifact design guidance before you write the page (the `artifact-design` skill when it is installed, else the artifact server's `design` topic). Keep the earlier layers' page type, so it stays edited in place.

One artifact carries the whole output: each layer republishes it in place, after its readers have run, and ends in REVIEW. A section moves to its next layer when its review round has closed, or when the person says go on while comments are open, which then carry into the next round. The visual-style layer covers the whole page, so it starts when every section of the version is past the content layer, or when the person asks for it.

Work the board did not list, such as a script a section turns out to need, gets an `Assumption:` line and a card update. A variant never overrides a recorded decision: a population the plan excluded may appear as a labelled variant, never in a headline number.

## Style contract

Fixed in the plan's format card and applied to every layer:

- **Audience and depth** from the brief, per section.
- **Words.** Use the glossary terms and their spelling, and the field's standard terms over coined ones. Write short, active sentences with one idea each. Define every abbreviation on first use.
- **Numbers.** Each headline number carries a one-line method: what was counted, the population, the denominator and the unit. A claim that reads as strong points at its evidence.
- **Baseline.** Give the result against ground truth first, then the comparison between methods.
- **Doc purpose.** Keep out what the format card excludes. When a reviewer asks for content that belongs to another document, name that document.
