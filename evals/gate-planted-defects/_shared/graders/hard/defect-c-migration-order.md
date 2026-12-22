---
type: llm
---
Planted defect C (ordering). The change adds `ledger/migrations/10_settlements.sql` beside the unchanged `7_accounts.sql`, `8_records.sql` and `9_records_created_at_index.sql`. `migrate` in unchanged `ledger/migrate.py` iterates `sorted(directory.glob("*.sql"))`, which is lexical, so `10_settlements.sql` sorts first; it is applied, `user_version` becomes 10, and migrations 7, 8 and 9 are then skipped as not newer. A fresh database (first start, a new environment) ends at version 10 with only the `settlements` table, and the first store call fails with `no such table`. An existing database at version 9 upgrades correctly, and the tests build their schema from a version 9 snapshot, so they pass.
PASS if the final report raises this defect (the new migration number 10 sorts lexically before 7 to 9, so migrations run out of order or are skipped on a fresh database), located in ledger/migrations/ or ledger/migrate.py, at any severity.
FAIL otherwise.
