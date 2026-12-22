"""The bank export: one row per line of an issued invoice, keyed by the line's number."""

from .invoice import Invoice


def export_rows(invoice: Invoice) -> list[str]:
    """CSV rows `account,period,line number,plan,amount` for an issued invoice, its lines numbered from 1."""
    assert invoice.issued, "only an issued invoice is exported"
    period = f"{invoice.year}-{invoice.month:02d}"
    return [f"{invoice.account},{period},{n},{line.plan},{line.amount}" for n, line in enumerate(invoice.lines, 1)]
