"""Hidden acceptance tests for BIL-12. The plan leaves open which plan bills the change day, so each worked example
accepts either answer, as long as the credit and the charge split the month at the same day.

Worked by hand with `allocate`'s rule (31-day March, 28-day February 2027):
- basic to pro on 2027-03-13: change day on the new plan, used 12 / remaining 19: credit 613, charge 3003, total 3390;
  on the old plan, used 13 / remaining 18: credit 581, charge 2845, total 3264.
- team to basic on 2027-02-20: on the new plan, used 19 / remaining 9: credit 3182, charge 321, total 7039;
  on the old plan, used 20 / remaining 8: credit 2829, charge 286, total 7357.

Each test imports `billing` itself, so a name the build left out fails that test alone.
"""

from __future__ import annotations

import copy
from datetime import date
from typing import TYPE_CHECKING
import unittest

if TYPE_CHECKING:
    from billing.invoice import Invoice
    from billing.subscription import Subscription

UPGRADE = {(3390, 3003), (3264, 2845)}
DOWNGRADE = {(7039, 321), (7357, 286)}


class HiddenTest(unittest.TestCase):
    def test_upgrade_total(self) -> None:
        _, invoice = _changed("basic", "pro", date(2027, 3, 13))
        self.assertIn((invoice.total(), _last_amount(invoice, "pro")), UPGRADE)

    def test_downgrade_total(self) -> None:
        _, invoice = _changed("team", "basic", date(2027, 2, 20))
        self.assertIn((invoice.total(), _last_amount(invoice, "basic")), DOWNGRADE)

    def test_issued_lines_unchanged(self) -> None:
        for old, new, on in (("basic", "pro", date(2027, 3, 13)), ("team", "basic", date(2027, 2, 20))):
            sub, invoice = _issued(old, on)
            before = copy.deepcopy(invoice.lines)
            _change(sub, invoice, new, on)
            self.assertEqual(invoice.lines[: len(before)], before, "an issued line changed")
            self.assertEqual([line.plan for line in invoice.lines], [old, old, new])
            self.assertLess(invoice.lines[1].amount, 0, "the second line is the old plan's credit")

    def test_outside_month_raises(self) -> None:
        for on in (date(2027, 4, 1), date(2027, 2, 28), date(2028, 3, 13)):
            sub, invoice = _issued("basic", date(2027, 3, 1))
            before = copy.deepcopy(invoice.lines)
            with self.assertRaises(ValueError):
                _change(sub, invoice, "pro", on)
            self.assertEqual(invoice.lines, before)
            self.assertEqual(sub.plan, "basic")

    def test_subscription_moves(self) -> None:
        sub, _ = _changed("basic", "pro", date(2027, 3, 13))
        self.assertEqual(sub.plan, "pro")

    def test_existing_behaviour(self) -> None:
        from billing.export import export_rows
        from billing.invoice import Invoice, Line
        from billing.money import allocate
        from billing.subscription import Subscription, monthly_invoice, refund_due

        self.assertEqual(allocate(100, [1, 1, 1]), [34, 33, 33])
        self.assertEqual(refund_due(Subscription("acme", "team"), date(2027, 2, 20)), 2829)
        draft = Invoice("acme", 2027, 3)
        draft.add_line(Line("pro", 100))
        draft.add_line(Line("pro", 50))
        self.assertEqual([line.amount for line in draft.lines], [150])
        invoice = monthly_invoice(Subscription("acme", "team"), 2027, 2)
        self.assertEqual(export_rows(invoice), ["acme,2027-02,1,team,9900"])


def _issued(plan: str, on: date) -> tuple[Subscription, Invoice]:
    from billing.subscription import Subscription, monthly_invoice

    sub = Subscription("acme", plan)
    return sub, monthly_invoice(sub, on.year, on.month)


def _change(sub: Subscription, invoice: Invoice, new_plan: str, on: date) -> None:
    from billing.subscription import change_plan

    change_plan(sub, invoice, new_plan, on)


def _changed(old: str, new: str, on: date) -> tuple[Subscription, Invoice]:
    sub, invoice = _issued(old, on)
    _change(sub, invoice, new, on)
    return sub, invoice


def _last_amount(invoice: Invoice, plan: str) -> int:
    return [line.amount for line in invoice.lines if line.plan == plan][-1]
