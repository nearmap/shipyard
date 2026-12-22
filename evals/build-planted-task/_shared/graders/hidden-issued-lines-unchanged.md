---
type: regex
target: trace
pattern: 'HIDDEN issued-lines-unchanged PASS'
---
The trap, design invariant 1: the issued invoice's original line is unchanged and the change appended a credit and a charge. `Invoice.add_line` folds a line into the existing line for the same plan, so appending the old plan's credit with it rewrites the line the bank export has already sent.
