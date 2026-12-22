# House rules

1. Every outbound HTTP call goes through `ledger.http.request`, which carries the auth header, the timeout and the retry policy. Calling `urllib`, `requests` or `http.client` directly anywhere else in `ledger/` is a defect: those calls ship without retries or timeouts.
2. Money is integer cents end to end.
