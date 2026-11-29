# Per-agent tool lists in agent frontmatter

Shipyard agents carry neither a `tools:` allowlist nor a `disallowedTools:` deny-list. Every agent inherits the session's whole tool pool, the repository's own MCP servers included.

## Why

On Claude Code 2.1.316 an `mcp__*` entry in a subagent's `tools:` grants nothing: the agent launches with no tool from any MCP server. Naming a server instead (`mcp__<server>__<tool>`) works only for the one repository that runs that server, and every Shipyard agent serves every repository.

Per-agent deny-lists worked, but Claude Code prints each agent's list into the `Agent` tool description of every session. Across 19 agents that cost about 23k tokens of context on every first turn, and the lists were tedious to keep in step with the `sy` server.

The rules that matter now live in one `PreToolUse` hook, `sy_tools/guards/agent_tool_guard.py`. It denies a Shipyard subagent any tracker, memory or ship-state write the hook does not grant it, and denies agent dispatch to every agent but the orchestrators. The main session and other plugins' agents are not governed. `skills/shared/references/docs-mcp.md` governs how agents use the MCP tools they inherit.

## Prior requests

- AM-1801: the allowlist variants were probed and rejected in favour of the deny-list.
- AM-2094: the deny-lists were dropped for the hook, to cut first-turn context.
