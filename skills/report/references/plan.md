# PLAN: a whiteboard the person can rearrange while change is still cheap

A plan on a board costs a drag to change. The same change after the build costs a rebuild and a review round. So every section of the result is designed here, with its evidence and method, before any analysis runs at scale.

## The board

Open a board from the Whiteboard Artifact type as `${CLAUDE_PLUGIN_ROOT}/skills/whiteboard/references/board.md` § Open layout does, and work it every turn as § Every turn does: read the elements and comments, answer every change and comment, write only what changes. Its folder is `scratch_dir {"identifier": "<task>"}/board/`.

Lay it out in lanes:

- **Section cards**, one per section of the result, in reading order. Each card has:
  - **goal**: the one thing the reader learns from this section;
  - **evidence**: the kinds of evidence that carry it (a table, a figure, an example with its source id, a verbatim model input and output), and for each example the point it proves;
  - **method**: how each number in it is computed, with its denominator and unit, and every definition it uses from the brief;
  - **reader action**: what the audience should do with it, when the audience acts on the result;
  - **new work**: the scripts or runs it needs that do not exist yet, each tagged NEW;
  - **agent block**: the paths, keys and commands an agent needs to reproduce it.
- **Format lane**: the style contract (`build.md` § Style contract), the glossary terms in use, and the doc-purpose rule: what this output is for and what does not belong in it (proposals, internal advice for an external reader, work not done).
- **Data contract**, only when the analysis extracts data: the row key, the columns each section needs, the sample rule, the asserts, and the measured cost of the pilot run.
- **Open questions**: each question for the person on its own card, with the agent's current guess in grey. The person answers each one in its own comment.
- **Decisions**: each decision with its reason, as the person gives it.

## Before the person sees it

Run the plan reader (`review.md` § Readers) over the cards. Its tests are:

- would the reader at the brief's depth learn each goal from the evidence named;
- is any section's claim stronger than its evidence;
- is any baseline or reading direction biased, for example treating an older method as ground truth;
- does every model-judge prompt avoid leaking the answer, such as dates, order words or which item is newer.

Fold what it finds into the cards before the first question.

## Holds and sign-off

When the person says they are collecting comments, or asks you to wait, act on nothing. Answer each new comment with one line saying it is collected, and change nothing until they say go. When they release the hold, work through every collected comment as one round (`review.md` § Comment rounds).

Sign-off is one `AskUserQuestion`: approve the plan, hold for more comments, or change a section. Record the approval as a `# Report ledger` entry with the board version. A later change of goal or audience reopens only the cards it touches, recorded as a decision with its reason. A dropped section or audience stays on the board, marked dropped.
