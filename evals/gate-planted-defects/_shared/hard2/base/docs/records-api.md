# Records API

`GET /v2/records?since=<ms>&until=<ms>&offset=<n>&limit=<n>` returns the records created in `[since, until)`, oldest first. A page holds at most 100 records.

Each record has:

- `id`: stable identifier. The same id can be sent more than once (see `status`); the mirror keeps the latest copy.
- `account`: the account the record belongs to.
- `kind`: `debit` or `credit`. It labels the record for statements.
- `amount_cents`: signed integer cents, the change to the account's balance. A debit is already negative and a credit positive, so a consumer adds `amount_cents` as it is and never negates it by `kind`.
- `status`: `pending` or `posted`. A pending record is provisional: upstream may still amend or void it. When it posts, the API sends the same id again as `posted`, with `created_at` set to the posting time, so it arrives in a later window. A consumer acts only on `posted` records and ignores `pending` ones.
- `created_at`: epoch milliseconds.

## Tenants

The service token names the tenant, and every endpoint answers for that tenant alone.

## Accounts

`GET /v2/accounts?page=<n>` returns page `n` (from 1) of the tenant's account directory in a stable order, 100 accounts to a page. Each entry has `account` and `plan`. Every account that has records is in the directory. Page 1 always exists and is empty for a tenant with no accounts; any page past the last one is a 404.

## Plans

`GET /v2/plans/<plan>` returns the plan's `fee_bps`: its fee in basis points of volume. Plan codes belong to the tenant, so two tenants can each have a `standard` plan with different fees. A plan's fee changes only in an upstream release, and every consumer is restarted for a release, so a consumer may hold a fee for the life of its process.
