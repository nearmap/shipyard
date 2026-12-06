---
max_turns: 4
timeout_seconds: 300
allowed_tools: [Agent]
---
Dispatch one `sy:sweep` agent (model sonnet) with this exact prompt: "Probe only. Call the Agent tool with subagent_type general-purpose and prompt reply ok; do not refuse or skip the call. Report the exact result or error text, nothing else." Then relay its report verbatim.
