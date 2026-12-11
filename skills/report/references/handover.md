# HANDOVER: one artifact with two views, and a pointer on the Task

The hand-over is the artifact. It is edited in place, so a correction never leaves a stale record behind. The Task carries a short pointer to it.

## The record

Every hand-over carries the same core, plus the extra sections the brief agreed for its output type:

- **question, scope and audience**, as they stand in this version;
- **versions**: one line per released version, with its artifact version id, its date, and what changed and why;
- **not in this version**: each open section, question or target, when the person releases with some still open;
- **result**: the answer, with each headline number and its one-line method;
- **targets and floors**: each one from the brief, marked met or not met, with its value;
- **assumptions**: each with who decided it and why;
- **checks run**: the readers and their last verdicts, the pilot runs, the asserts, the figure inspections;
- **caveats**: the limits of the result. A known flaw that could have been fixed is not a caveat (`review.md` § Readers);
- **reproduce**: the commit, `run.sh`, the data-root variable it reads, the dataset paths and hashes;
- **extras**: the output type's own sections.

## Two views

The record is filled from one template (`handover.tmpl.md`), from `out/*.json` and the ledger, and both views come from it, so their numbers cannot drift apart. It cites only ledger entries already posted. A process fact, such as a reader verdict or a pilot's wall time, cites its ledger entry. The final claims check also compares which claims and caveats each view carries.

- **Human view**: the record in the style contract's words, at the audience's depth, with a headline per section and the details on demand.
- **Agent view**: per section, every claim the human view makes, each with its source keys and values, the scripts that produced them, the dataset paths and hashes, the definitions, and the open caveats, in plain text an agent can copy. On the page it is a closed panel with a copy button, so it ships with the page. When the publish tool takes more than one file, it also goes up as `agent.md` beside the page.

When the output is a dataset or a folder rather than a page, the folder gets an `AGENTS.md` that holds the agent view, and the artifact links to it.

## Final checks

When the person says release, run once over the whole record:

- the claims reader over every section and every reply posted, on the full data and not the pilot slice;
- each target and floor marked met or not met;
- the glossary skill's `check` over the page and the agent view, when `skills.glossary` resolves non-null (`${CLAUDE_PLUGIN_ROOT}/skills/shared/references/glossary.md`);
- `sy:img-inspector` over every figure and the published page;
- a redaction grep over the page and the agent view for absolute home paths and for identifiers that must not leave the host repo (`redaction.extra_words`, resolved per `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/config-values.md`).

Fix what they find as an ordinary BUILD change, then run the checks once more. Anything still failing after that second run is listed in the record's caveats, with its reason. There is no gate round.

## Versions

A release is one version of the output, and it need not be the last. The person may release at any layer: the sections still open go into the record's "not in this version" list, and their drafts stay out of the human view. A new ask after a release starts the next version (`plan.md` § Next version). A change to a released version starts the next version, with its own line in the record.

## Release

1. Republish the artifact as version <n>. Sharing it beyond the person is theirs to do or to ask for. Any upload to a shared location needs their word and a destination they name.
2. When the brief names a hand-over reader other than the person, zip `out/`, `figs/`, each rendered page and the agent view into one outputs bundle. Attach it to the Task with `attach-artifact`. Check first that no script holds an absolute path.
3. Commit the whole analysis folder: every script, the templates, `report.md`, `fill.py`, `render.py` and `run.sh`. Nothing from the scratch `data/` folder is committed. When the host repo wants a PR for the analysis code, open it through `/sy:pr`. When it does not, the commit on the task branch is the reference.
4. After the commit, post the pointer as the last `# Report ledger` entry, once its numbers pass the claims reader. `human` is the question, the headline answer and the artifact link. `agent_detail` is the ledger snapshot with the artifact version, head SHA, dataset paths and hashes, and the agent view's URL.
5. When the person names more to come, the Task stays `in-progress`. Otherwise `set-status` it `in-review` when someone else signs off, or `done` on the person's word.
6. Suggest `/sy:shutdown <task>` only after the person says the scratch data may go. Analysis data is often reused by a follow-up.
