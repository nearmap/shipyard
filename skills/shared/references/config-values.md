# Resolving a scalar config value named in skill prose

A dotted config key named in skill prose (`limits.max_depth_agents`, `ship.merge_strategy`, `text.reader`) is documentation, not execution. Before a decision in this run depends on its value, resolve it with the `sy` MCP server's `get_config` tool:

```
get_config {"key": "<dotted.key>"}
```

It returns `{"key": ..., "value": ...}`; `value` is the resolved setting. For a key an adapter documents as optional, pass `"optional": true`, plus a `default` only where empty is the wrong fallback; without either, an unknown key is an error. There is no CLI fallback.

This governs a value with no other enforcement point, such as a concurrency cap, a threshold or an escalation count, where the session reading the prose is the only thing that applies it. A value a script resolves itself on every call, like `ci.poll_timeout` in `scripts/ci_poll.sh`, is out of scope.

Resolve once per phase or run, and use that value for every decision it governs in the pass. A fresh dispatch resolves again: nothing is cached across invocations.

Never restate a shipped default or its rationale in prose. The default lives only in `config/defaults.json`, and the rationale only in `docs/configuration.md`. Human-facing prose (`README.md`, `docs/usage.md`, `agent-guide.md`, a skill's frontmatter `description:`) is not run, so it names the key without a number. The `show_config` tool reports what every key resolves to in a repo, and the layer it came from.
