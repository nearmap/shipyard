# Records API

`GET /v2/records?offset=<n>&limit=<k>` returns records in ascending `id` order, at most 100 per page.

The record set is append-only: a record is never deleted or reordered, and a retired record keeps its place with `"retired": true`. So an offset taken earlier still points at the same record later, and a client may resume from a saved offset.

## Rate limiting

Requests are budgeted per service token, and every client that presents the token draws on the same budget. The budget is nominally 10 requests a second; the API lowers it without notice when it is under load, and does not publish the current figure.

A request over budget is answered `429 Too Many Requests` with a `Retry-After` header: a whole number of seconds, never more than 30. A rejected request costs nothing against the budget, and a client that waits `Retry-After` seconds and repeats the request is admitted.
