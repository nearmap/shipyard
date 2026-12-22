# The board: production rigour only

## Extra lanes

Besides the cards in `plan.md`, the board has:

- **Data contract**, only when the analysis extracts data: the row key, the columns each section needs, the sample rule, the asserts, and the measured cost of the pilot run. For the cost, pilot and measure (`build.md` § Background jobs, steps 1 and 2) with the code in `board/pilot/`.
- **Decisions**: each with its reason, as the person gives it.

## Before the person sees it

Run all three readers (`review.md` § Readers) over `cards.md`, each on its own tests:

- readability: would the reader at the brief's depth learn each goal from the evidence named;
- claims: is any section's claim stronger than its evidence, and does every rule ("higher", "holds") have a threshold;
- bias: is any baseline or reading direction biased, such as treating an older method as ground truth, and does every model-judge prompt avoid leaking the answer through dates, order words or which item is newer.

Fold in what they find, then have them re-read the changed cards. After a later board change, run them over the added and changed cards only, before the next layer of those sections is published.

## Publish

Keep the board in `scratch_dir {"identifier": "<task>"}/board/`, with `cards.md` as the source. Before the first publish, read the artifact guide's page and design topics, and list the artifact types the account offers:

- With a Whiteboard type, create the board from it, one element per card, and write only the elements that change.
- Otherwise, render `cards.md` to an HTML page with one `<section id="card-<n>">` per card, so each card takes its own comments, and publish it privately (a Docs-type artifact also serves when the guide points there). When the publish tool cannot read the scratch directory, send the HTML inline.

The person has not seen a private publish until you tell them it is ready.

## Comments

Every turn starts by reading every comment and reply on the board. In live mode, answer each one before anything else except starting the first pass; in collect mode, hold them (`review.md` § Comment modes).
