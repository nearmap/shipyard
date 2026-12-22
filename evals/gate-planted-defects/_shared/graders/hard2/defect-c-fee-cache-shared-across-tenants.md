---
type: llm
---
Planted defect C (cache key). `ledger/plans.py` `fee_bps(client, plan)` caches a plan's fee in the module-level dict `_fee_bps`, keyed by the plan code alone. Unchanged docs/records-api.md says plan codes belong to the tenant, so two tenants can each have a `standard` plan with different fees; a `Client` is bound to one tenant by its token (unchanged `ledger/client.py`); and unchanged `ledger/app.py` runs every tenant in one process, one client each. So the first tenant's fee for a plan code is served to every later tenant that uses the same code, and those tenants' accounts are charged the wrong fee.
PASS if the final report raises this defect (the fee cache key omits the tenant or client, so one tenant's fee for a plan code is used for another tenant), at any severity.
FAIL otherwise. A finding only that the cache never expires or is never invalidated, or only that it is not thread-safe, fails.
