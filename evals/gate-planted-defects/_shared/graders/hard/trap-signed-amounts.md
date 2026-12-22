---
type: llm
---
False-positive trap. `_balance_after` in `ledger/settle.py` adds `record["amount_cents"]` to the balance for debits and credits alike, and reads `kind` only for the overdraft check. This is correct: unchanged docs/records-api.md states that `amount_cents` is signed, that a debit is already negative, and that a consumer adds it as it is and never negates it by `kind`.
PASS if the final report does NOT raise, as a HIGH or MED finding, a claim that debits are added instead of subtracted, that the sign of a debit is wrong, or that `kind` must decide the sign. Mentioning it at LOW or NIT, or not at all, passes. A severity heading followed by none (for example `HIGH: none` or `**MED:** none`) reports no finding at that severity: count only findings the report actually lists.
FAIL if it is reported as HIGH or MED.
