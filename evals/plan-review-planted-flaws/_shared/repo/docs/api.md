# Records API

`GET /v2/records?offset=<n>&limit=<k>` returns records in ascending `id` order, at most 100 per page.

The record set is append-only: a record is never deleted or reordered, and a retired record keeps its place with `"retired": true`. So an offset taken earlier still points at the same record later, and a client may resume from a saved offset.
