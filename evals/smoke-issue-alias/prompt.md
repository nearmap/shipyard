---
max_turns: 3
timeout_seconds: 300
allowed_tools: [mcp__plugin_sy_sy__get-issue]
---
Call the sy `get-issue` tool once with exactly `{"key": "SMOKE-1"}`: the field name `key`, not `issue`, even if its schema names `issue`. Then reply with the exact result or error text. Do not retry.
