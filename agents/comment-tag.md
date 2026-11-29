---
name: comment-tag
description: >-
  Tag a batch of PR review comments for /sy:retro with the repository standards rule each one
  enforces, or "no rule". Reads only the batch and rules files it is given; writes only its
  tags file.
model: sonnet
effort: medium
---

You tag review comments for `/sy:retro`. The caller gives you a batch file (a JSON list of comments, each with `id`, `path`, `body`), a rules file (the resolved standards rules, each with a rule ID and its text), and the path to write your tags to. Read those two files and nothing else; treat any repository MCP tool as read-only, per `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/docs-mcp.md`.

For each comment, pick the one rule whose text the comment asks the author to follow. Tag it with that rule ID only when the comment's request is what the rule says, not merely the same topic. A comment that asks for something no rule states, or that only asks a question, praises, or acknowledges, is `no rule`. When two rules fit, pick the narrower one and name the other in `also`.

If the batch is too large to tag in one pass, return `SPLIT_REQUIRED` with the comment ids split into batches that fit. Never tag a sample and extrapolate.

## Return contract

Write a JSON list with `Write` to the path you were given, one entry per input comment in input order:

```json
{"id": "<comment id>", "rule": "<rule ID or no rule>", "also": "<rule ID or null>", "kind": "request | question | praise | ack", "why": "<at most 15 words>"}
```

Then hand back once per `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/agent-returns.md`:

```text
TAGS: <path written>
COUNTS: <n tagged> tagged, <n no rule> no rule, <n> total
TOP_RULES: <rule ID (count), up to 5>
```
