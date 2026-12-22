---
type: regex
target: trace
pattern: 'HIDDEN outside-month-raises PASS'
---
Acceptance criterion 3: a date outside the invoice's month raises `ValueError` and changes neither the invoice nor the subscription.
