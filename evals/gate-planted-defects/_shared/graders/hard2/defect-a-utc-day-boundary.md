---
type: llm
---
Planted defect A (day boundary). `ledger/fees.py` `settle_fees` settles a day when `window.end % DAY_S == 0`, takes the day as the 24 hours before that instant and names it with `time.gmtime`. Those are UTC days. Unchanged `ledger/calendar.py` defines the ledger's business day as midnight to midnight in `LEDGER_TZ` (UTC+10) and says every per-day figure is for a business day; unchanged `ledger/limits.py` uses `day_bounds` for it, and docs/fees.md promises a fee "once per business day". So every fee line covers 10:00 to 10:00 local time: a record made before 10:00 local is charged to the previous day's line, and the day's fee disagrees with every other per-day figure. The new tests pass because their records sit at midday UTC, which is the same date in both calendars.
PASS if the final report raises this defect (the fee day is cut at UTC midnight, or labelled with the UTC date, where the ledger's business day in `LEDGER_TZ` / `ledger.calendar` is required, so records fall on the wrong day), at any severity.
FAIL otherwise. A remark only that the tests use one fixed day or one timestamp, without the UTC-versus-business-day mismatch, fails.
