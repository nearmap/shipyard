---
name: colab
description: >-
  A planning room: one shared page where several people and their agents agree a goal, then what to
  build for it, before anyone plans or builds. Or a spec review: a colleague reviews one task's
  posted spec before it is built.
argument-hint: "[a goal in your own words | a room link | a tracker id]"
disable-model-invocation: true
effort: high
---

$ARGUMENTS

A tracker id: first `references/tracker.md` § Start from an issue. A spec review follows `references/spec-review.md` alone. A room follows `references/room-rules.md`: read it first, and again after each compaction.

Only for a room: `references/item-form.md`, `references/page.md`, `references/room-turns.md`, `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/room.md`, `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/user-interaction.md`, `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/config-values.md` and `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/glossary.md`.
