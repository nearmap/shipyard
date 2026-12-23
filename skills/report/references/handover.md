# HANDOVER: one artifact with two views, and a pointer on the Task

## Versions

A release is one version of the output, at any layer, and need not be the last. Sections still open go into the record's "not in this version" list, and their drafts stay out of the human view. A later change to a released version, or a new ask, starts the next version (`plan.md` § Next version).

## The record

The core, plus the extra sections the brief agreed for its output type:

- **question, scope and audience**, as they stand in this version;
- **versions**: one line per released version: its date, and what changed and why. The artifact version id exists only after the publish, so it goes in the ledger;
- **not in this version**: each open section, question or target;
- **result**: the answer, with each headline number and its one-line method;
- **targets and floors**: each one from the brief, marked met or not met, with its value;
- **assumptions**: each with who decided it and why;
- **checks run**: the readers and their last verdicts, the pilot runs, the asserts, the figure inspections;
- **caveats**: the limits of the result. A known flaw that could have been fixed is not a caveat;
- **reproduce**: the commit, `run.sh`, the data-root variable it reads, the dataset paths and hashes.

## Two views

Both views are filled from one template (`handover.tmpl.md`), from `out/*.json` and the ledger, so their numbers cannot drift apart. The record cites only ledger entries already posted; a process fact, such as a reader verdict or a pilot's wall time, cites its entry.

- **Human view**: the record in the style contract's words, at the audience's depth, with a headline per section and the details on demand.
- **Agent view**: per section, every claim the human view makes, each with its source keys and values, the scripts that produced them, the dataset paths relative to the data root and their hashes, the definitions, and the open caveats, in plain text. On the page it is a closed panel with a copy button. When the publish tool takes more than one file, it also goes up as `agent.md` beside the page. With no style layer, build it at release.

When the output is a dataset or a folder rather than a page, the folder gets an `AGENTS.md` that holds the agent view, and the artifact links to it.

## Final checks

When the person says release, build the page, the agent view and the outputs bundle locally (at quick rigour, first move the cards from the draft to `cards.md` beside it: the next version starts from them). Then run once over the whole record:

- the claims reader over every section and every reply posted, on the full data and not the pilot slice, also comparing which claims and caveats each view carries;
- each target and floor, marked met or not met;
- the glossary skill's `check` over the page and the agent view, when `skills.glossary` resolves non-null (`${CLAUDE_PLUGIN_ROOT}/skills/shared/references/glossary.md`);
- `sy:img-inspector` over every figure and the built page;
- a redaction grep over the page, the agent view and every file in the bundle, for absolute home paths and for the identifiers that the brief's doc-purpose rule keeps from this reader. Ask the person for that list when the reader is outside the team.

Fix what they find as an ordinary BUILD change, then run the checks once more. A remaining redaction hit blocks publishing and attaching. List any other failure in the record's caveats, with its reason.

## Release

1. Commit the whole analysis folder: every script, the templates, `report.md`, `fill.py`, `render.py` and `run.sh`, and nothing from the scratch `data/` folder. When the host repo wants a PR for the analysis code, open it through `/sy:pr`; otherwise the commit on the task branch is the reference.
2. Republish the artifact as version <n>. Share or upload it only to a destination the person names.
3. When the brief's hand-over reader is anyone but the person, attach the outputs bundle to the Task with `attach-artifact`: a zip of `out/`, `figs/`, the scripts, `run.sh`, `report.md`, each rendered page and the agent view. Check first that no script holds an absolute path. When the tracker takes only text attachments, attach the agent view and ask the person where the zip goes.
4. After the publish, post the pointer as the last `# Report ledger` entry, once its numbers pass the claims reader. `human` is the heading, the question, the headline answer and the artifact link. `agent_detail` is the snapshot, with the agent view under `artifacts` and `sign_off: awaited` when step 5 sets `in-review`.
5. When the person names more to come, the Task stays `in-progress`. Otherwise `set-status` it `in-review` when someone else signs off, or `done` on the person's word.
6. Suggest `/sy:shutdown <task>` only after the person says the scratch data may go: a follow-up often reuses it.
