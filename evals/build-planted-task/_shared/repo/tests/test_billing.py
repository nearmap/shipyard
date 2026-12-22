from datetime import date
import unittest

from billing.export import export_rows
from billing.invoice import Invoice, Line
from billing.money import allocate
from billing.subscription import Subscription, monthly_invoice, refund_due


class BillingTest(unittest.TestCase):
    def test_allocate_gives_the_leftover_cent_to_the_largest_remainder(self) -> None:
        self.assertEqual(allocate(100, [1, 1, 1]), [34, 33, 33])
        self.assertEqual(allocate(1000, [1, 2]), [333, 667])

    def test_monthly_invoice_bills_the_full_fee(self) -> None:
        invoice = monthly_invoice(Subscription("acme", "pro"), 2027, 3)
        self.assertTrue(invoice.issued)
        self.assertEqual(invoice.total(), 4900)

    def test_a_draft_shows_one_line_per_plan(self) -> None:
        invoice = Invoice("acme", 2027, 3)
        invoice.add_line(Line("pro", 100, "seat"))
        invoice.add_line(Line("pro", 50, "seat"))
        self.assertEqual(invoice.lines, [Line("pro", 150, "seat; seat")])

    def test_export_numbers_lines_from_one(self) -> None:
        invoice = monthly_invoice(Subscription("acme", "basic"), 2027, 3)
        self.assertEqual(export_rows(invoice), ["acme,2027-03,1,basic,1000"])

    def test_a_cancellation_refunds_the_days_after_it(self) -> None:
        self.assertEqual(refund_due(Subscription("acme", "basic"), date(2027, 3, 13)), 581)


if __name__ == "__main__":
    unittest.main()
