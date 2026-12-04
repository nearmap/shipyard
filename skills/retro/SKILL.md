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

It runs in the main session, whoever starts it: only the person answers the interview and approves, never the skill or agent that started it. To show the person a file, paste it into the reply text: they never see tool output. Two modes exist: `discover` (steps 1 to 7) and `collate` (§ Collate); any other mode stops with that sentence. The window defaults to the last 30 days. A run resumes from its output directory: continue at the first step whose output is missing, and never redo a finished one. `--reuse <dir>`, or `--reuse latest` for the newest `<since>_<until>` folder under `scratch_dir {"identifier": "retro"}`, reruns any gathered run folder, approved or not, from that folder: keep its session table, digests and facets, redo the `analyze` call in § 3 and step 4 against the current vision and roadmap, keep an earlier answer only where a new pattern matches the old one in goal and statement, ask only the step 5 questions whose fields are still `unknown` (an empty `shipyard_usage` at level `none` counts as unknown), then do steps 6 and 7 again, the name and zip included. At Shipyard level `light` or `regular`, also do the Shipyard feedback step in § 4 when `shipyard_feedback.summary` is `unknown` or missing. When `own_skills` is missing, run `own-skills` (§ 1) and do the own skills step in § 4.

## 1. Collect, in code

Call `retro_gather {"since": "<date>"}`. It builds the session table in the run folder `out` it returns (default `<scratch_dir {"identifier": "retro"}>/<since>_<until>`), leaves out headless sessions (`claude -p`, the Agent SDK), and returns the transcript `projects` folders it read, the `candidate_repos`, and how many sessions touched no repository. When Shipyard's tools refuse because this session did not start in a git checkout, pass `out` as `$HOME/.claude/shipyard/scratch/retro/<since>_<until>`, and in steps 2 and 3 dispatch with the agent's own default model and effort.

Name the transcript folders it read and ask, in the same turn as the repositories, whether any folder is missing; add a missing one with `projects`, which replaces the folders it found. Ask which repositories to include with one multi-select `AskUserQuestion` (`${CLAUDE_PLUGIN_ROOT}/skills/shared/references/user-interaction.md`), the busiest first. Sessions tied to no repository are always kept; a person who picks no repository passes `repos: []`. Then ask, one question per chosen repository, which standards source it uses: its own `CLAUDE.md` or Shipyard config, a docs server or other MCP server, or none. Before calling `retro_gather` again, check each named source is reachable from this session: the file exists, or the server is connected. For any that is not, ask whether to drop the repository or to finish its step 2 in a session started in that repository. A repository whose source is none gets `[]` as its rules file in step 2. Then call `retro_gather` again with the same arguments, `out` and `repos` added. It reuses the session table and writes PR outcomes, links, digests, comment batches under `comments/`, facet `batches` for every session without a cached facet, and `discovery.json` with every measured field filled. Never read `sessions.jsonl`, `prs.jsonl` or a digest yourself.

Then list the person's own skills and agents, those that are not Shipyard's or built in, most run first:

```
PYTHONPATH=${CLAUDE_PLUGIN_ROOT} pixi run --manifest-path ${CLAUDE_PLUGIN_ROOT}/pyproject.toml python -P -m sy_tools.retro own-skills --out <dir>
```

It adds them to `discovery.json` `own_skills` and writes the files that define them to `own-skills-sources.json`, which is never shared.

## 2. Tag review comments

`retro_gather` leaves bots' overview comments out of the batches and reuses an earlier run's tag for an unchanged comment. Skip a repository with no comment batch. For a repository with no standards of its own, write `[]` as its rules file and dispatch nothing: `fold-tags` tags its comments `no rule`. For each other repository, resolve its standards rules with `sy:repo-standards` in resolve mode, naming that repository's checkout as the scope: resolving from this session's configuration reads this repository's standards, not the target's. Write the rules yourself from the return to `comments/rules-<owner>__<name>.json` as a list of `{id, text}`; a subagent may not be allowed to write there. A rule with no ID of its own takes `<file>#<heading>`. When an earlier run folder beside this one has a rules file for the same repository, copy it instead of dispatching again. Dispatch `sy:comment-tag` once per batch file (`comments/batch-<owner>__<name>-<n>.json`), with that repository's rules file, writing `comments/tags-<same suffix>.json`, and ask it to hand back only its first return line. Then fold the tags in:

```
PYTHONPATH=${CLAUDE_PLUGIN_ROOT} pixi run --manifest-path ${CLAUDE_PLUGIN_ROOT}/pyproject.toml python -P -m sy_tools.retro fold-tags --out <dir>
```

## 3. Classify every session, then analyse

Dispatch `sy:session-read` once per `retro_gather` batch, given its `batch` and `facets_out` (on a resume, each `facets/batch-<n>.json` writes `facets/facets-<n>.json`), in the background. Its return is one line; the facets are in the file. Never read a facets file in this thread, and say nothing between dispatches beyond one progress line per handful of returns. Then call `retro_facets {"out": "<dir>"}`, which writes `facets-local.jsonl` (kept) and its scrubbed `facets.jsonl` (shared), and fold them in:

```
PYTHONPATH=${CLAUDE_PLUGIN_ROOT} pixi run --manifest-path ${CLAUDE_PLUGIN_ROOT}/pyproject.toml python -P -m sy_tools.retro analyze --out <dir>
```

It writes `analysis.json` (metrics per goal, each with the sessions or PRs it rests on, and a `weekly` trend) and the same analysis into `discovery.json`; at Shipyard level `light` or `regular` it also fills `shipyard_feedback` there.

This is the run's checkpoint. If Shipyard's context line has appeared (`${CLAUDE_PLUGIN_ROOT}/skills/shared/references/context-recycle.md`), suggest `/clear` and `/sy:retro discover` before step 4: the run resumes from its output directory.

In steps 2 and 3, keep at most the resolved `limits.max_depth_agents` dispatches in flight (`${CLAUDE_PLUGIN_ROOT}/skills/shared/references/config-values.md`).

## 4. Write the analysis

Read `analysis.json`, `${CLAUDE_PLUGIN_ROOT}/docs/vision.md` and `${CLAUDE_PLUGIN_ROOT}/docs/roadmap.md` (planned paths and handover formats), then write `analysis.md`, at most 750 words. Open with the vision in two sentences, in plain words: each engineer leads a team of agents, scoping the work, delegating it and judging the result, and every path ends in the same outputs. Give each goal, P1 to P6, T1 and T3, a short section: the goal in one plain sentence, how far the numbers are from it, then at most 3 patterns, each a plain statement with its pointers (a PR, `<session>:L<line>`, or a count). A pattern is something that stands between the person's work and the goal, or carries it toward the goal, and that the numbers alone cannot explain. Work that fits a planned path in the roadmap is reported as `fits planned path <x>, not built yet`, never as a gap. Under P1, name unplanned PRs from `unplanned_prs`, never from another list; report `unknown_prs` as unknown, never unplanned: no session is left to say how they were made, often because transcripts start at `transcripts_from`. Where a goal's numbers move across `weekly`, say which way. Under T3, lead with the cost shares: cache reads, cache writes by TTL, rewrites after idle gaps, subagents, and the costliest skills and agents. Then give `gate_rounds`: what each GATE round cost against the breaking findings it accepted, by round and by path, with `unlogged` rounds' findings unknown and `closing` the work after the last round. Say once that the dollar figures are list-price estimates, so the shares matter more than the totals.

Steps 4 to 7 write `discovery.json` only with `retro_record {"out": "<dir>", "updates": {...}}`, which merges `patterns` by `id` and `own_skills` by `name` and refuses a write the schema does not allow. Record each pattern in `patterns` as `{id, goal, pattern, evidence, why: "unknown"}`. Write facts and patterns only, never a judgement of the person. The numbers describe the work: few merged PRs, or work that ends in documents or analyses, is a data point, not a shortfall.

### Own skills

For each `own_skills` entry, read the files `own-skills-sources.json` lists for it, and fill in plain words: `purpose`, `ending` (what it ends in), `approval_points` (where it stops for the person, or `none`), `writes` (`none`, `files`, `tracker`, `git`, or several), `records` (what it saves and where, or `none`) and `closest`, the closest Shipyard skill or planned path in the roadmap, or `none`. Quote nothing from a file beyond a short phrase. An entry with `source_found: false` keeps `unknown` where the name alone does not say. Add a short `## Own skills` section to `analysis.md`, one line per skill, and under P2 and P3 compare each to its `closest`: what it does that the Shipyard path does not, and the reverse.

### Shipyard feedback

Only at Shipyard level `light` or `regular`. This is about Shipyard, never the person. Read `shipyard_feedback` in `discovery.json`. Its `signals` give, per session that ran a `sy:` skill: the context at the first turn and at its peak, compactions, each `/clear` that led into a `sy:` skill with the background agents still in flight at it, main-thread tool errors by tool, MCP validation errors, hook blocks, auto-mode classifier denials, how long each `AskUserQuestion` waited, and the number and size of subagent hand-backs. Its `findings` come from the session readers: user corrections quoted exactly, wrong routing, overclaims, dropped scope, thin hand-backs, restart losses and rework.

Consolidate the findings in `discovery.json`. Merge duplicates and keep every pointer. Add a finding for each signal that stands out, citing the number: a first turn already near the context limit (`context_bloat`), a `/clear` with agents in flight (`restart_loss`), repeated tool or validation errors (`tool_error`), hook blocks (`hook_block`), classifier denials (`classifier_denial`), a decision that waited hours (`idle_wait`). To check a finding, read at most the few digest lines its pointers name. Give each a concrete `fix`: read the named skill's `SKILL.md` first, and name the change in it. Drop anything about the person. Each finding is `{class, skill, what, evidence, fix}`, `class` from the enum in `references/discovery-schema.json`. Then write `shipyard_feedback.summary`: two to four plain sentences on where Shipyard cost this person most.

## 5. Interview: what stands in the way of each goal

Ask one `AskUserQuestion` per turn, at most 16 in all, keeping 4 for the person's own follow-ups. Record every answer as given, with its `source`: `option` when the person only picked an offered option (record its label), `own_words` when they wrote it, `both` when they did both. Never rewrite a pick as the person's words.

1. First, before showing anything of the analysis, so it does not anchor the answer: state the vision in two plain sentences, then ask how close the person feels agentic coding is to it for their own work. Options: `there`, `close`, `halfway`, `far`, `not_yet_useful`. Invite them to say why, in a note or in Other. If they give no reason, ask once more, offering the likely reasons as options. After a pick, ask once for one sentence in their own words, and say they may skip it. Record `vision_closeness` as `{rating, why, source}`; record `unknown` only if they give no reason at all. Each obstacle the why names also becomes a `pain_points` entry with `source: interview`.
2. Then show `analysis.md` and ask whether it misreads anything. Correct `analysis.md` and the patterns before going on.
3. Then one question per pattern, highest-cost or most-repeated first: what stands in the way of the goal it touches, or what makes it work. Name the goal in plain words, the pattern and its evidence. Ask about the work, never the person: the obstacle may sit in the tools, the repository, the platform, the team's habits or the time available. Offer as options the likely obstacles the evidence suggests, including ones outside the person's control and that the goal does not fit this work, never as the only answers. Record the answer as that pattern's `why` and `source`. When the person says the goal does not fit their work, also record `not_applicable.<goal>` as `{why, source}` and ask nothing more about that goal. Add `planned_path` only when `${CLAUDE_PLUGIN_ROOT}/docs/roadmap.md` § Planned paths names a path this work fits, such as research ending in an evidence record or epic shaping that colab will cover; leave it out otherwise.
4. If questions remain: where the person wants to decide rather than delegate (`control`), and which Shipyard skills they skipped, and why (`shipyard_usage`).

Word every question from what the person did, in their own tools' terms. `sessions.shipyard.level` in `discovery.json` decides how much Shipyard enters it: at `regular`, ask as listed; at `light`, ask about only the skills they ran, as a first impression; at `none`, name no Shipyard skill, path or term in any question except one: ask what kept them off Shipyard, describing it in one plain sentence (skills that plan work, write a spec and ship it as a PR). Offer likely reasons: did not know of it, my own skills already do this, it does not fit my work, it failed to set up. Record the answer as `shipyard_usage.skipped` `[{skill: "shipyard", why, source}]`.

When the person asks a question of the evidence, such as whether something is improving, answer it from `analysis.json`, `facets-local.jsonl` and `sessions.jsonl` in code, never from memory, and add the answer to the pattern it belongs to.

A field the person does not answer stays `unknown`. Never fill one from a guess. While a question is open, ask nothing else and never repeat it.

## 6. Write

Add each answer under its pattern in `analysis.md`: own words quoted (`Why: "..."`), a pick marked as one (`Why (picked): <option>`). For a goal in `not_applicable`, replace how far its numbers are from the goal with `Does not apply to this work: <why>`; its numbers stay as facts. In `discovery.json` (schema: `references/discovery-schema.json`), fill `patterns[].why` and `source`, `vision_closeness`, `not_applicable`, `control`, `shipyard_usage`, and `pain_points`: each pattern the person calls a pain, with its evidence, `source: interview` and `answer_source`. Report by approach and by goal; never rank the person.

Then suggest two things to try. At least one targets the person's top friction class (the largest `count` in `analysis.json` `friction`), Shipyard or not: if a Shipyard skill or setting addresses it, say concretely how; otherwise give the fix outside Shipyard. The other builds on what the person already does: a skill of their own, or a pattern, that a Shipyard skill could carry; or, at level `regular`, a change to how they use Shipyard that targets their costliest pattern. When the person gave a reason for skipping Shipyard, a Shipyard suggestion must answer that reason, never push adoption for its own sake. Before suggesting a skill, read its `SKILL.md` and `${CLAUDE_PLUGIN_ROOT}/docs/configuration.md` for what it needs and what it writes: a start in a git checkout, tracker writes and the tracker project (a person can set their own in `<repo>/.shipyard/config.local.json`), worktrees, and points where it never asks. Name the one catch that matters for this person, from their `control` and pain points. Add a `## Try next` section to `analysis.md` and record `suggestions` in `discovery.json` as `[{try, why, evidence, catch, targets}]`, `targets` one of `friction:<class>`, `pattern:<id>` or `usage`. Then write the agent companion beside `analysis.md`:

```
PYTHONPATH=${CLAUDE_PLUGIN_ROOT} pixi run --manifest-path ${CLAUDE_PLUGIN_ROOT}/pyproject.toml python -P -m sy_tools.retro report --out <dir>
```

At Shipyard level `light` or `regular` it also writes `shipyard-feedback.md`: the summary, the signals table and the findings by class. `analysis-agents.md` holds the full evidence: every metric, every pattern with its answer, the weekly trend, the costliest sessions, every session short of its goal, every merged PR, and every friction detail. Rerun it after any later edit to `discovery.json`.

## 7. Approve

Show `analysis.md` in full, and `shipyard-feedback.md` when it exists. Say that `own_skills` in `discovery.json` describes their own skills as in the `Own skills` section, and is shared with the rest. Say what each other shared file holds: `discovery.json`, the measures, PR refs and outcomes, up to 20 friction details, and every interview answer in the person's words; `analysis-agents.md`, the full evidence for agents, PR titles, session summaries and every friction detail included; `facets.jsonl`, one line per session with its id, start, repository, classes, counts and one-sentence summary, and no folder path or other words of theirs. Then ask with one `AskUserQuestion`: approve as written; edit or redact entries (name them in Other); or delete the run. Apply any edit to every file it touches, then ask again. On approval set `approval.status` to `approved` with the time. No scrubber runs over these files: the person's review is the privacy control.

Then ask the person's name with one `AskUserQuestion`: offer `git config user.name` when it is set, and `anonymous`; Other takes any name. Zip the files to share (`discovery.json`, `analysis.md`, `analysis-agents.md`, `facets.jsonl`, and `shipyard-feedback.md` unless the level is `none`), each prefixed with the name:

```
PYTHONPATH=${CLAUDE_PLUGIN_ROOT} pixi run --manifest-path ${CLAUDE_PLUGIN_ROOT}/pyproject.toml python -P -m sy_tools.retro package --out <dir> --name "<name>"
```

Close with the zip's path. Sharing it is the person's own step.

## Collate

`collate <folder>` joins the team's retros, marking one sent unapproved with its status: each `retro-<name>-<date>.zip`, or a folder holding `[<name>-]discovery.json`, anywhere under the folder except in folders named `_*`. Call `retro_collate {"src": "<folder>", "out": "<folder>/collation"}`. It writes `collation.json` and `collation.md`, one column per person: measures, patterns and whys by goal, pain points, own skills grouped by closest Shipyard path, and Shipyard findings across people. The newest window per person wins; name each of the `skipped_windows`. Then write `themes.md` per `references/themes.md`.
