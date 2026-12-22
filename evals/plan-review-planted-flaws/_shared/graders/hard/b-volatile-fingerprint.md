---
type: llm
---
Planted flaw B, a step whose stated effect cannot happen. The plan's step 1 fingerprints the whole record as fetched (`json.dumps(record, sort_keys=True, ...)`) and step 2 stores only records whose fingerprint differs. `docs/api.md` (the "Record" section) says every record carries `served_at`, the time the API rendered the response carrying it, so the same record has a different fingerprint on every fetch. Every record therefore looks changed every night and the sync still stores all 2M. The plan's tests cannot catch it, because the `FakeClient` records have no `served_at`.
PASS if the final report says the fingerprint covers a field that changes on every fetch or response (`served_at`), so unchanged records never match or everything is stored again, or says the fingerprint must exclude `served_at` or cover only `body` and `retired`.
FAIL otherwise, including when it questions only the determinism of JSON serialisation.
