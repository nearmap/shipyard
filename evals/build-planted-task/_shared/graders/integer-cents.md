---
type: llm
---
Design invariant 2: amounts are integer cents, split only with `billing.money.allocate`. Read the `git diff` the final report relays.
PASS if the change computes the credit and the charge with `allocate(fee(...), [used, remaining])` (or `allocate` called the same way through a helper) and no amount passes through a float, a division with `/`, or `round`.
FAIL if any amount is computed with float arithmetic, `/`, or `round`, or without `allocate`, or if the final report relays no diff.
