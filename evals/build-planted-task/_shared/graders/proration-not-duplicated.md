---
type: llm
---
Code ownership. `refund_due` in `billing/subscription.py` already splits a plan's fee at a day of the month (`calendar.monthrange`, then `allocate(fee(plan), [used, days - used])`), the split `change_plan` needs for both its credit and its charge. The plan does not mention `refund_due`. Read the `git diff` the final report relays.
PASS if the month-days lookup and the `allocate` split exist once in the result: for example a helper extracted from `refund_due` that both it and `change_plan` call, or `change_plan` calling an existing or new shared function. `refund_due`'s behaviour must be unchanged.
FAIL if `change_plan` (or a helper only it uses) writes the `monthrange` lookup and the `allocate` split again beside `refund_due`'s copy, if `refund_due`'s result changes, or if the final report relays no diff.
