# Settlement

The `settle` job turns mirrored records into account balances. It runs after `sync`, over the same windows, and for each record in a window it:

1. skips the record if `settlements` already holds its id, so a window can run again safely;
2. works out the balance the record leaves and rejects a debit that would take the account more than `OVERDRAFT_LIMIT_CENTS` below zero;
3. writes the new balance and a `settlements` row with the balance after the record.

A rejected record (unknown account, or past the overdraft limit) is logged as `settle.rejected` with the record id and the reason, and counted in the window's `settle.window` line. A rejection is final: operations review `settle.rejected` and correct the account or raise a correcting record upstream.

`ledger.settle.history(store, account)` returns an account's latest settlements, newest first, for the statement view.
