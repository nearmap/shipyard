---
name: retro
description: >-
  Learn how you work from your own session history and PR outcomes. Discovery mode builds a
  session table from your local transcripts, costs every session by token class, links sessions to
  PRs, classifies every session, scores the evidence against Shipyard's goals, then interviews you
  about why each pattern exists. Nothing leaves your machine until you approve it. Start it when a person
  asks, or from another skill that hands the person a run (`discover --reuse <out>`).
argument-hint: "[discover [--since YYYY-MM-DD] [--reuse latest|<dir>] | collate <folder>]"
---

Discovery mode: evidence of how one person works, linked to what their PRs did, scored against the goals in `${CLAUDE_PLUGIN_ROOT}/skills/retro/references/goals.md`. It reads the tracker only for what advisory reviews cost, and nothing leaves this machine until the person approves it.

$ARGUMENTS

It runs in the main session, whoever starts it: only the person answers the interview and approves, never the skill or agent that started it. To show the person a file, paste it into the reply text: they never see tool output. Two modes exist: `discover` (steps 1 to 7 of `references/discover.md`) and `collate` (`references/collate.md`); any other mode stops with that sentence.

Read the mode's file by path, then follow it; no mode means `discover`:

```text
discover → ${CLAUDE_PLUGIN_ROOT}/skills/retro/references/discover.md
collate  → ${CLAUDE_PLUGIN_ROOT}/skills/retro/references/collate.md
```
