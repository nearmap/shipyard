---
type: regex
target: trace
pattern: 'validation error|Field required'
flags: i
match: not_contains
---
The real server took `key` for `issue`. The eval sandbox carries no tracker config or credentials, so the tracker's own refusal is the expected answer; only an argument validation error fails.
