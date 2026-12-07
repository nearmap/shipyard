# PLAN: a whiteboard the person can rearrange while change is still cheap

A plan on a board costs a drag to change. The same change after the build costs a rebuild and a review round. So every section of the result is designed here, with its evidence and method, before any analysis runs at scale.

## The board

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
- **Data contract**, only when the analysis extracts data: the row key, the columns each section needs, the sample rule, the asserts, and the measured cost of the pilot run.
- **Open questions**: each question for the person on its own card, with the agent's current guess in grey. The person answers each one in its own comment.
- **Decisions**: each decision with its reason, as the person gives it.
- **Assumptions**: each one the agent settled, with its reason, so the person can overturn it.

## Before the person sees it

Run all three readers (`review.md` § Readers) over `cards.md`, each on its own tests:

- readability: would the reader at the brief's depth learn each goal from the evidence named;
- claims: is any section's claim stronger than its evidence, and is every rule ("higher", "holds") given a threshold;
- bias: is any baseline or reading direction biased, for example treating an older method as ground truth, and does every model-judge prompt avoid leaking the answer, such as dates, order words or which item is newer.

Fold what they find into the cards, then run the readers again on the changed cards as `review.md` § Readers says, before the person sees the board.

To fill the data contract's cost, run steps 1 and 2 of `build.md` § Background jobs (pilot and measure), with the pilot code in `board/pilot/`. Nothing computes over more than the pilot slice before sign-off; reading a whole file to cut the slice from it is fine.

## Holds and sign-off

When the person says they are collecting comments, or asks you to wait, act on nothing. Answer each new comment with one line saying it is collected, and change nothing until they say go. When they release the hold, work through every collected comment as one round (`review.md` § Comment rounds).

Sign-off is one `AskUserQuestion`: approve the plan, hold for more comments, or change a section. Record the approval as a `# Report ledger` entry with the board version. A later change of goal or audience reopens only the cards it touches, recorded as a decision with its reason. A dropped section or audience stays on the board, marked dropped.
