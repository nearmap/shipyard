---
id: SY-014
severity: MED
---
# SY-014 Agents take no context from `docs/`

What a skill or agent acts on (a rule, a procedure, a scale, a list it scores against) lives under `skills/` or `agents/`, where SY-002 counts its words and SY-012 ships a change to it. `docs/` is for people. A fact both need lives in the skill's file, and the doc links to it.

Allowed: `/sy:help`, whose subject is the user docs; a doc named, as a bare `docs/<file>`, as a link to show the user or as where a fact is explained to people. This repository's own `docs/standards/` are for its contributors, and its repo-local skill reads them.

A finding names the added line that sends a shipped skill or agent to a file under `docs/` for something it acts on.

Enforced by: `scripts/validate.py` (`check_docs_context_reads`), which fails on a plugin-root or relative path into `docs/`; `shipyard-standards` review mode for a read worded any other way.
