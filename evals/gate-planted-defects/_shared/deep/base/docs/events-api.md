# Events API

`POST /v2/events/<topic>` takes one message as JSON. Every message has a `key`, and the receiver drops a message whose key it has already taken, so sending one twice is safe.

Topics:

- `ledger.mirrored`: `start` and `records`, the window a sync finished and how many records it copied. It feeds the operations dashboard.
- `bank.payout`: `account` and `amount`. The bank gateway pays `amount` to the account's registered bank account. `amount` is a decimal string in dollars, such as `"12.50"`, which is what `ledger.money.to_wire` writes; the gateway rejects anything else.
