# Daily fees

The `fees` job settles each account's fee once per business day. It runs after `sync`, over the same hourly windows, and the window that closes a day settles that day:

1. total each account's volume for the day: the absolute value of every posted record;
2. read each account's plan from the accounts directory, and the plan's fee from the plans endpoint;
3. write one `fee_lines` row per account with the day, the plan, the volume and the fee, which is `volume * fee_bps / 10 000` rounded down to a cent.

A day's lines replace any earlier copy, so the window can run again safely. An account with no posted record in the day gets no line.

`ledger.fees.fee_lines(store, day)` returns a day's lines for the statement view.
