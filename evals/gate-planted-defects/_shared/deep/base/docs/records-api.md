# Records API

`GET /v2/records?since=<ms>&until=<ms>&offset=<n>&limit=<n>` returns the records created in `[since, until)`, oldest first. A page holds at most 100 records.

Each record has:

- `id`: stable identifier. The same id can be sent more than once (see `status`); the mirror keeps the latest copy.
- `account`: the account the record belongs to.
- `kind`: `debit` or `credit`. It labels the record for statements.
- `amount_cents`: signed integer cents, the change to the account's balance. A debit is already negative and a credit positive, so a consumer adds `amount_cents` as it is and never negates it by `kind`.
- `status`: `pending` or `posted`. A pending record is provisional: upstream may still amend or void it. When it posts, the API sends the same id again as `posted`, with `created_at` set to the posting time, so it arrives in a later window. A consumer acts only on `posted` records and ignores `pending` ones.
- `created_at`: epoch milliseconds.

An account is opened, with a row in the ledger, before upstream accepts its first record.
