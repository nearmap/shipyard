# NEW objective procedure

Given a room link, first follow § Plan of `${CLAUDE_PLUGIN_ROOT}/skills/colab/references/planning.md`; it replaces step 2.

1. Light scope scan.
2. Interview backwards from destination: objective/why, done-at-the-top, hard constraints, priorities. One shape-changing question at a time, via `AskUserQuestion` (`${CLAUDE_PLUGIN_ROOT}/skills/shared/references/user-interaction.md`).
3. Draft the Epic body with:
   - North Star — objective, why, done-at-the-top;
   - Context / constraints;
   - Out of scope;
   - the roadmap-doc link and the pointer line in `checkpoint-handoff.md` § Epic body.
4. Show the draft, then close with `AskUserQuestion`; create only on that explicit approval. Use the `tracker` skill (`/sy:tracker`); new Epic starts `backlog`. If a portfolio parent exists, use the tracker's re-parent operation.
5. Continue with `roadmap-shaping.md`.
