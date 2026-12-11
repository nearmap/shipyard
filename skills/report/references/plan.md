# PLAN: a whiteboard the person can rearrange while change is still cheap

A plan on a board costs a drag to change. The same change after the build costs a rebuild and a review round. So every section of the result is designed here, with its evidence and method. The board is never finished: it changes as results come in, and the person can move it at any time.

## The board

At quick rigour there is no board artifact: the cards are a short list at the top of the content draft, and the readers below do not run on them (`SKILL.md` § Rigour). The rest of this section is for production rigour.

The board is an artifact the person can comment on, kept in `scratch_dir {"identifier": "<task>"}/board/` as `cards.md` (the source) and the published page. Before the first publish, read the artifact guide's page and design topics. List the artifact types the account offers. When a Whiteboard type is listed, create the board from it, one element per card, and write only the elements that change. Otherwise, render `cards.md` to an HTML page with one `<section id="card-<n>">` per card, so that each card takes its own comments, and publish it privately (a Docs-type artifact also serves when the guide points there). When the publish tool cannot read the scratch directory, send the HTML inline. Post a ledger entry with the board URL on its first publish. A private publish is not the person seeing it: that happens when you tell them it is ready. Either way, every turn starts by reading every comment and reply on the board, and answers each one before anything else.

Lay it out in lanes:

- **Section cards**, one per section of the result, in reading order. Each card has:
  - **goal**: the one thing the reader learns from this section;
  - **evidence**: the kinds of evidence that carry it (a table, a figure, an example with its source id, a verbatim model input and output), and for each example the point it proves;
  - **method**: how each number in it is computed, with its denominator and unit, and every definition it uses from the brief;
  - **reader action**: what the audience should do with it, when the audience acts on the result;
  - **new work**: the scripts or runs it needs that do not exist yet, each tagged NEW;
  - **agent block**: the paths, keys and commands an agent needs to reproduce it.
- **Format lane**: the style contract (`build.md` § Style contract), the glossary terms in use (from the glossary skill's `terms` mode, when there is one), and the doc-purpose rule: what this output is for and what does not belong in it (proposals, internal advice for an external reader, work not done).
- **Data sources and comparisons**, at every rigour: one card that lists each source the analysis reads (its task id, dataset or path, and its version) and each comparison with its numerator, denominator and population. The person confirms the card before a full run starts. At quick rigour, this card sits in the list at the top of the draft.
- **Data contract**, only when the analysis extracts data: the row key, the columns each section needs, the sample rule, the asserts, and the measured cost of the pilot run.
- **Open questions**: each question for the person on its own card, with the agent's current guess in grey. The person answers each one in its own comment.
- **Decisions**: each decision with its reason, as the person gives it. A reversed decision stays, marked superseded.
- **Assumptions**: each one the agent settled, with its reason, so the person can overturn it.

## Before the person sees it

Run all three readers (`review.md` § Readers) over `cards.md`, each on its own tests:

- readability: would the reader at the brief's depth learn each goal from the evidence named;
- claims: is any section's claim stronger than its evidence, and is every rule ("higher", "holds") given a threshold;
- bias: is any baseline or reading direction biased, for example treating an older method as ground truth, and does every model-judge prompt avoid leaking the answer, such as dates, order words or which item is newer.

Fold what they find into the cards, then run the readers again on the changed cards as `review.md` § Readers says, before the person sees the board.

To fill the data contract's cost, run steps 1 and 2 of `build.md` § Background jobs (pilot and measure), with the pilot code in `board/pilot/`.

## Start without sign-off

The board needs no approval before work starts. When it is published, start the first pass as a background job before you answer any comment, so comments never delay it: the content layer (`build.md` § Layers) on the pilot slice, for every section. Then tell the person the board is up and the first pass is running. The person judges the approach from that first result and from the board together.

A full run starts on its own after its pilot (`build.md` § Background jobs), except when an open question touches its method: a definition, a filter, a population or a threshold that it computes with. That run waits for the answer. When the person asks to approve methods before full runs, every full run waits for their go; record that as a decision. Say which runs wait, and on which question, in the status turn. Put the questions that block a run first in Open questions.

## Comments on the board

Comments on the board follow the same two modes as a layer: live or collect (`review.md` § Comment modes). A request to wait is collect mode.

## Changing the board

The board changes at any point in the run. Record each change as a `# Report ledger` decision with its reason, and update the cards:

- **Added**: a new section, question, audience, target or data source. Its card is marked `added: <reason>`, and it starts at the content layer while the other sections stay at their layers. A new target or floor joins the list that HANDOVER checks.
- **Changed**: a change of goal, method or audience reopens only the cards it touches. Their numbers are computed again; the other sections keep theirs.
- **Dropped**: the card stays on the board, marked dropped.

Run the readers over the added and changed cards only, before the next layer of those sections is published.

## Next version

A new ask on a Task that has a released version starts version N+1. Read the released record and its ledger entry first. Draft the ask as card changes, as in § Changing the board, and show the person the cards that it adds, changes and drops. A section that the ask does not touch keeps its numbers, unless its data or method changed. Republish the artifact in place: the released version stays reachable by the artifact version id that the ledger records. When the person wants two outputs live at once, such as a short external version and a full internal one, each is its own artifact, built from the same `report.md` and `out/*.json`.
