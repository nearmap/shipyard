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

Discovery mode: evidence of how one person works, linked to what their PRs did, scored against the goals in `${CLAUDE_PLUGIN_ROOT}/docs/vision.md`. Analysis comes first; the interview then asks what stands in the way of each goal. Nothing here reads the tracker, and nothing leaves this machine until the person approves it.

$ARGUMENTS

It runs in the main session, whoever starts it: only the person answers the interview and approves, never the skill or agent that started it. To show the person a file, paste it into the reply text: they never see tool output. Two modes exist: `discover` (steps 1 to 7 of `references/discover.md`) and `collate` (`references/collate.md`); any other mode stops with that sentence. The window defaults to the last 30 days. A run resumes from its output directory: continue at the first step whose output is missing, and never redo a finished one. `--reuse <dir>`, or `--reuse latest` for the newest folder under `scratch_dir {"identifier": "retro"}` that holds a `discovery.json`, reruns any gathered run folder, approved or not, from that folder: keep its session table, digests and facets, redo the `retro_analyze` call in `discover.md` § 3 and step 4 against the current vision and roadmap, keep an earlier answer only where a new pattern matches the old one in goal and statement, ask only the step 5 questions whose fields are still `unknown` (an empty `shipyard_usage` at level `none` counts as unknown), then do steps 6 and 7 again, the name and zip included. At Shipyard level `light` or `regular`, also do the Shipyard feedback step (`references/shipyard-feedback.md`) when `shipyard_feedback.summary` is `unknown` or missing. When `own_skills` is missing, call `retro_own_skills` (`discover.md` § 1) and do the own skills step in `discover.md` § 4.

Read the mode's file by path, then follow it:

```text
discover → ${CLAUDE_PLUGIN_ROOT}/skills/retro/references/discover.md
collate  → ${CLAUDE_PLUGIN_ROOT}/skills/retro/references/collate.md
```
