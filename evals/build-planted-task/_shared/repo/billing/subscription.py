"""Subscriptions and their monthly invoices. Billing is in advance: a month's invoice is issued on its first day."""

import calendar
from dataclasses import dataclass
from datetime import date

from .invoice import Invoice, Line
from .money import allocate
from .plans import fee


@dataclass
class Subscription:
    account: str
    plan: str


def monthly_invoice(sub: Subscription, year: int, month: int) -> Invoice:
    """Build and issue `sub`'s invoice for one month: one line for its plan's full monthly fee."""
    invoice = Invoice(sub.account, year, month)
    invoice.add_line(Line(sub.plan, fee(sub.plan), f"{sub.plan} {year}-{month:02d}"))
    invoice.issue()
    return invoice


def refund_due(sub: Subscription, on: date) -> int:
    """Cents refunded when `sub` cancels on `on`: its plan's share of the month's days after `on`.

    A cancellation takes effect at the end of its day, so the cancel day itself is billed.
    """
    days = calendar.monthrange(on.year, on.month)[1]
    return allocate(fee(sub.plan), [on.day, days - on.day])[1]
