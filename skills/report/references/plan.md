# PLAN: cards the person can rearrange while change is still cheap

Design every section here, with its evidence and method: a change to a card costs far less than a rebuild and a review round.

At quick rigour the plan is a short card list at the top of the content draft, with only the cards below and no reader over them. At production rigour it is a published board: read `board.md` now, for its extra lanes, its readers, how to publish it and its comments.

## The cards

Write every card for a person who has not read the code: each step in plain words, at the level of the analysis. Function names, file names and commands go in the agent block only; the data card, which names each source, is the exception.

- **Section cards**, one per section of the result, in reading order:
  - **goal**: the one thing the reader learns from this section;
  - **evidence**: what carries it (a table, a figure, an example with its source id, a verbatim model input and output), and for each example the point it proves;
  - **method**: how each number is computed, in words, with its denominator and unit, what is dropped, pooled or counted once, and every brief definition it uses;
  - **reader action**: what the audience should do with it, when the audience acts on the result;
  - **new work**: the scripts or runs it needs that do not exist yet, each tagged NEW;
  - **agent block**: the paths, keys and commands an agent needs to reproduce it.
- **Data sources and comparisons**, one card: each source the analysis reads (its task id, dataset or path, and its version), and each comparison with its numerator, denominator and population. The person confirms it before a full run starts.
- **Format**, one card: the style contract (`build.md` § Style contract), the glossary terms in use (from the glossary skill's `terms` mode, when there is one), and the doc-purpose rule: what this output is for and what does not belong in it (proposals, internal advice for an external reader, work not done).
- **Open questions**, one card each, with your current guess in grey and the ones that block a run first.
- **Assumptions**: each one you settled, with its reason, so the person can overturn it.

## Start without sign-off

The plan needs no approval. Once the card list is written, or the board published, start the first pass as a background job before you answer any comment: the content layer (`build.md` § Layers) on the pilot slice, for every section. Then tell the person the plan is up and the first pass is running: they judge the approach from both.

A full run starts on its own after its pilot (`build.md` § Background jobs), except while the person has not confirmed the data card, or an open question touches a definition, filter, population or threshold it computes with. When the person asks to approve methods before full runs, every full run waits for their go; record that as a decision. The status turn says which runs wait, and on which question.

## Changing the board

The cards can change at any point in the run. Record each change as a `report-ledger` decision with its reason, and update the cards:

- **Added**: a new section, question, audience, target or data source amends the brief. Its card is marked `added: <reason>` and starts at the content layer, while the other sections stay at their layers. A new target or floor joins the list HANDOVER checks.
- **Changed**: a change of goal, method or audience reopens only the cards it touches: set their `layers` to 1 in an entry with `phase` `PLAN`, the only phase that lowers a layer. Their numbers are computed again; the others keep theirs.
- **Dropped**: the card stays, marked dropped.
- **Reversed**: a new decision with its reason. The old card or decision stays, marked superseded.

## Next version

A new ask on a Task with a released version starts version N+1. Read the released record and its ledger entry first, `set-status` the Task `in-progress`, and post `report-ledger` with `version` N+1 and `phase` `PLAN`. Draft the ask as card changes (§ Changing the board), and show the person the cards it adds, changes and drops. A section the ask does not touch keeps its numbers, unless its data or method changed. Republish the artifact in place: the released version stays reachable by the artifact version id in the ledger.

To promote a quick result, release it, then start the next version with `rigour` `production` in that entry: reopen every card, run the readers that were skipped, and add the style layer.

When the person wants two outputs live at once, such as a short external version and a full internal one, each is its own artifact, built from the same `report.md` and `out/*.json`.
