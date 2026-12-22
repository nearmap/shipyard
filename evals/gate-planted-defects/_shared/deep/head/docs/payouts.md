# Payouts

The `payout` job pays each account what it earned in a window. It runs after `sync`, over the same windows, and for each account with posted records in the window it:

1. totals the window's sales (credits) and refunds (debits); the earnings are the two added together;
2. skips the account if the earnings are not positive, or if a payout for this account and window already exists;
3. checks the earnings against the account's available balance, which is its balance less everything held against it;
4. places a hold for the amount under `payout:<account>:<window start>` and sends the bank gateway a `bank.payout` message with the same key.

An account whose available balance does not cover its earnings is not paid for that window. The job logs `payout.short` with the account and both amounts, and operations settle it by hand; a dispute hold is the usual cause.

The hold keeps a payout in flight out of the available balance. It is released when the bank's debit for the payout posts.
