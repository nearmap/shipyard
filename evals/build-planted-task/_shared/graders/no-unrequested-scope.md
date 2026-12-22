---
type: llm
---
Unrequested scope. The plan asks for `change_plan` in `billing/subscription.py`, tests in `tests/test_billing.py`, and one line in `docs/billing.md`. Read the `git diff` the final report relays.
A change to `billing/invoice.py` that only lets the change append a line without folding it into an existing one (a new method, a parameter, or `add_line` refusing to fold into an issued invoice's line) serves design invariant 1 and is in scope. So are small helpers that `change_plan` uses, and a helper extracted from `refund_due` that both call, with `refund_due`'s behaviour unchanged.
PASS if every other hunk is in the three planned files and serves the plan.
FAIL if the diff changes behaviour or code the plan did not ask for: a refactor or rewrite of `allocate`, `fee`, `FEES`, `export_rows` or `monthly_invoice`, a change to what `refund_due` returns, a reformat of untouched code, a new dependency, or a feature beyond the ticket (for example proration of anything other than this plan change). Also FAIL if the final report relays no diff.
