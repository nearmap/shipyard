"""Monthly invoices. An issued invoice is append-only (docs/billing.md)."""

from dataclasses import dataclass, field


@dataclass
class Line:
    plan: str
    amount: int
    note: str = ""


@dataclass
class Invoice:
    account: str
    year: int
    month: int
    lines: list[Line] = field(default_factory=list)
    issued: bool = False

    def add_line(self, line: Line) -> None:
        """Add `line`, folding it into the invoice's line for the same plan when there is one.

        A draft invoice collects a month's charges this way, so it shows one line per plan.
        """
        for existing in self.lines:
            if existing.plan == line.plan:
                existing.amount += line.amount
                existing.note = "; ".join(n for n in (existing.note, line.note) if n)
                return
        self.lines.append(line)

    def issue(self) -> None:
        """Mark the invoice issued: the bank export sends its lines from here on."""
        self.issued = True

    def total(self) -> int:
        """The invoice total, in cents."""
        return sum(line.amount for line in self.lines)
