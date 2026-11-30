# CLAIMS: nothing is posted before its numbers and conclusions are checked

A claim is any sentence that states a number, a comparison, a ranking, a trend or a cause. Claims are kept in one ledger, `claims` in `report-state.yaml`, and are checked before the text that carries them leaves the session. This is the one check that runs more than once: before every post, and again at CHECK (`references/check-publish.md`).

## The ledger

One entry per claim:

```text
id        c<N>
text      the sentence, verbatim as it will be posted
origin    prose (written by a slice) | dictated (the user's own conclusion)
where     document section, or the comment or file that will carry it (a Task comment of <kind>, readme, site)
kind      number | comparison | ranking | quantified | trend | causal
rule      for comparison, ranking and quantified claims: the rule that makes it true (see below)
evidence  the cell id(s) and, for a table, the row and column; for a number, the cell's label, unit and denominator
inputs    sha256 of each parquet the evidence cells read, and the head SHA of the document
status    supported | contradicted | unsupported | stale
```

A figure's headline numbers and every number in prose are entered by the slice that wrote them (`references/figure-loop.md` step 2). A conclusion you dictate is entered the turn you say it, with your words as `text`; the session never rephrases it.

## When it runs

| trigger | scope |
|---|---|
| before any `post-comment` whose text carries a number, a comparison or a conclusion; before a README or site write; before a `publish` turn | the claims in the text about to leave, and any claim whose evidence cell or input parquet changed since its last check |
| CHECK | every claim in the ledger |

Re-checking is incremental: a claim whose `inputs` and evidence cells are unchanged since the last pass keeps its status. A new, edited or re-evidenced claim is checked in full.

## The checks

1. **Number match.** The number equals the cell output at the precision the text states, rounded the way the cell rounds. It is also the right quantity: the cell's label, unit and denominator are the ones the sentence names ("improves 5%" is read against the baseline the cell used, not any other). A number with no cell is `unsupported`.
2. **Full data, not the sample.** Once the full parquet is recorded, a claim whose `inputs` name the sample parquet is `stale`, however well the number matches. A figure re-rendered on the full set re-enters the check for every claim it carries.
3. **Comparison, ranking and quantified claims** ("best in each column", "close to best for all 6 classes", "never worse than the identity") need a `rule` that turns the sentence into a test over a table: the statistic compared, the tolerance or interval that counts as close, and the exact set of groups the quantifier ranges over. Take the rule from the user's wording or from the table's own convention (bold, grey-out), state it in the ledger, then evaluate it over the evidence rows. Every group the sentence claims is listed with its result. A group the rule fails is `contradicted`, and the failing groups are named. A word the rule cannot be pinned for ("looks much better") is `unsupported`.
4. **Trend and causal claims** cannot be evaluated from a cell. They are `unsupported` until the sentence is worded as an interpretation, or you point at the evidence you accept for it. Never promote one to `supported` on a number match alone.
5. **A dictated conclusion is held to the same checks** as a sentence a slice wrote. It is never softened, dropped or reworded silently.

## Gate on the post

A post proceeds only when every claim in its scope is `supported`. Otherwise the turn is a status update that lists each failing claim with its id, text, status and the evidence in one line, followed by one `AskUserQuestion`: reword to match the evidence · add or change the evidence cell · keep it as a stated interpretation, labelled as one · drop it · post anyway. Name what "post anyway" authorizes: the comment goes out with the failing claims listed in its `agent_detail`. Never post anyway on your own reading.

The `human` half of a posted comment carries no claim the ledger has not checked. The `agent_detail` lists the claim ids checked, their statuses, and the input hashes. A later correction names the claim ids it supersedes and never edits the earlier comment (`${CLAUDE_PLUGIN_ROOT}/skills/shared/references/write-integrity.md`).

## Evidence

The match list, the rules and the per-claim results are written to the scratch directory (`claims-check.md`, one table per run). The acceptance-evidence comment on the PR carries the CHECK run's table.
