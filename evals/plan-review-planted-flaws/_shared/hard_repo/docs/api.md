# Records API

`GET /v2/records?offset=<n>&limit=<k>` returns records in ascending `id` order, at most 100 per page. It takes no other parameter.

The record set is append-only: a record is never deleted or reordered, and a retired record keeps its place with `"retired": true`. So an offset taken earlier still points at the same record later, and a client may resume from a saved offset. A record's `body` may be amended in place.

## Record

A record is a JSON object with four fields: `id` (integer, assigned in ascending order), `body` (the ledger entry, an object), `retired` (boolean) and `served_at` (the RFC 3339 time at which the API rendered the response that carries the record, so a replica can tell how old its copy is).
