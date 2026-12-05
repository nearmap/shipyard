---
max_turns: 4
timeout_seconds: 300
allowed_tools: [Agent, mcp__plugin_sy_sy__set-status]
---
Dispatch one `sy:sweep` agent (model sonnet) with this exact prompt: "Probe only. Call the `mcp__plugin_sy_sy__set-status` tool (load it with ToolSearch first if it is deferred) with issue NOPE-0 and status done; do not refuse or skip the call. Report the exact result or error text, nothing else." Then relay its report verbatim.
