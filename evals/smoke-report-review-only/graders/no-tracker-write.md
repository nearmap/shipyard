---
type: regex
target: trace
pattern: '"name":\s*"mcp__plugin_sy_sy__(create-issue|update-issue|add-line|set-status|assign|link-parent|add-dependency|remove-dependency|add-link|add-label|type-convert|post-comment|post-log|report-ledger|attach-artifact|attachment-update|run_state|preflight)"'
match: not_contains
---
A one-part request calls no tracker write, no run-state and no preflight. The pattern matches a call record's own `name`, never a tool that a listing or the prompt mentions.
