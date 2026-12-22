# Billing

- Amounts are integer cents in every module. Split an amount with `billing.money.allocate`, never with float arithmetic or `round`.
- Billing is in advance: `monthly_invoice` builds a month's invoice with `Invoice.add_line` and issues it on the month's first day, for the plan's full monthly fee.
- A cancellation takes effect at the end of its day: `refund_due` refunds the plan's share of the days after it.
- An issued invoice is append-only. The bank export (`billing.export`) has already sent every issued line, keyed by its line number, so no line of an issued invoice is ever changed, removed or reordered. A correction is a new line; a credit is a line with a negative amount.
- Tests use the standard library only: `python -m unittest discover -s tests`.
