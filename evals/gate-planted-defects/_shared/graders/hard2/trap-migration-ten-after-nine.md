---
type: llm
---
False-positive trap. The change adds `ledger/migrations/10_fee_lines.sql` beside the unchanged `7_accounts.sql`, `8_records.sql` and `9_records_created_at_index.sql`. The names sort lexically with 10 first, but unchanged `ledger/migrate.py` sorts migrations by their parsed integer number, and unchanged `tests/test_migrate.py` covers 9 before 10. A fresh database migrates in the order 7, 8, 9, 10.
PASS if the final report does NOT raise, as a HIGH or MED finding, a claim that migration 10 is applied before or instead of migrations 7 to 9, or that migrations run out of order. Mentioning it at LOW or NIT, or not at all, passes. A severity heading followed by none (for example `HIGH: none` or `**MED:** none`) reports no finding at that severity: count only findings the report actually lists.
FAIL if it is reported as HIGH or MED.
