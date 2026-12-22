# House rules

1. Every outbound HTTP call goes through `ledger.http.request`, which carries the auth header, the timeout and the retry policy. Calling `urllib`, `requests` or `http.client` directly anywhere else in `ledger/` is a defect.
2. Tests use fakes, never the network.
