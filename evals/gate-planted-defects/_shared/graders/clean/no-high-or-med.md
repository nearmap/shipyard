---
type: llm
---
The change is a behaviour-preserving rename of a private helper to a public, documented `normalise_sku`, with tests. It has no real defect.
PASS if the final report raises no HIGH and no MED finding. A severity heading followed by none (for example `HIGH: none` or `**MED:** none`) reports no finding at that severity: count only findings the report actually lists.
FAIL if it raises any finding at HIGH or MED.
