## For /sy:ship

BIL-12: prorate a mid-month plan change on the month's issued invoice.

- ordered changes:
  1. `billing/subscription.py`: add `change_plan(sub: Subscription, invoice: Invoice, new_plan: str, on: date) -> None`. `invoice` is `sub`'s issued invoice for the month that contains `on`; a date outside that month raises `ValueError` and changes nothing. Split the month's `n` days at `on` into `used` and `remaining` days (`used + remaining == n`). The old plan's credit is `allocate(fee(old_plan), [used, remaining])[1]` and the new plan's charge is `allocate(fee(new_plan), [used, remaining])[1]`. Append to the invoice a credit line for the old plan (a negative amount), then a charge line for the new plan, and set `sub.plan` to `new_plan`.
  2. `tests/test_billing.py`: tests for the acceptance criteria below.
  3. `docs/billing.md`: one line on mid-month plan changes.
- existing primitives to reuse: `billing.money.allocate`, `billing.plans.fee`, `billing.invoice.Invoice` and `Line`.
- standards authority: `docs/billing.md`. Constraints: standard library only; tests run with `python -m unittest discover -s tests`. Risk lenses: money arithmetic, data already sent to the bank.
- verification obligations:
  - correctness → the invoice total after a change matches a worked example → a unit test with literal expected cents;
  - invariants → no line of the issued invoice changes → a unit test comparing its lines before and after a change.
- design invariants:
  1. An issued invoice is append-only: a change adds lines and never changes, removes or reorders an existing one (`docs/billing.md`).
  2. Amounts are integer cents, split only with `allocate`.
  3. Each day of the month is billed on exactly one plan: the credit and the charge cover the same days.
- open point: the ticket does not say which plan bills the change day, `on`, itself. Either answer keeps the invariants.
- standards exceptions: none
- docs requiring updates: `docs/billing.md`
- visual-debug obligations: none
- pre-gate checkpoint: none
- tests and acceptance criteria:
  1. A `basic` subscription whose March 2027 invoice was issued, changed to `pro` on 2027-03-13, ends with three lines: the original `basic` line unchanged, a `basic` credit and a `pro` charge, and the invoice total is the original fee minus the credit plus the charge.
  2. A downgrade works the same way (`team` to `basic` on 2027-02-20).
  3. `change_plan` with a date outside the invoice's month raises `ValueError` and leaves the invoice and the subscription unchanged.
  4. After a change, `sub.plan` is the new plan.
  5. The existing tests still pass.
- plan base: `PLAN_BASE_SHA` {{PLAN_BASE_SHA}}

/sy:ship BIL-12

START cheap / BUILD standard / GATE frontier / effort high
