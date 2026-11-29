---
name: retro
description: >-
  Learn how you work from your own session history and PR outcomes. Discovery mode builds a
  session table from your local transcripts, costs every session by token class, links sessions to
  PRs, classifies every session, scores the evidence against Shipyard's goals, then interviews you
  about why each pattern exists. Nothing leaves your machine until you approve it.
argument-hint: "[discover [--since YYYY-MM-DD] [--reuse latest|<dir>] | collate <folder>]"
disable-model-invocation: true
---

Discovery mode: evidence of how one person works, linked to what their PRs did, scored against the goals in `${CLAUDE_PLUGIN_ROOT}/docs/vision.md`. Analysis comes first; the interview then asks what stands in the way of each goal. Nothing here reads the tracker, and nothing leaves this machine until the person approves it.

$ARGUMENTS

Two modes exist: `discover` (steps 1 to 7) and `collate` (§ Collate); any other mode stops with that sentence. The window defaults to the last 30 days. A run resumes from its output directory: continue at the first step whose output is missing, and never redo a finished one. `--reuse <dir>`, or `--reuse latest` for the newest dated folder under the output root, reruns an approved run from its own folder: keep its session table, digests, facets and analysis, ask only the step 5 questions whose fields are still `unknown` (an empty `shipyard_usage` at level `none` counts as unknown), then do steps 6 and 7 again, the name and zip included. At Shipyard level `light` or `regular`, also do the Shipyard feedback step in § 4 when `shipyard_feedback.summary` is `unknown` or missing. When `own_skills` is missing, run `own-skills` (§ 1) and do the own skills step in § 4.

## 1. Collect, in code

Resolve the output directory as `scratch_dir {"identifier": "retro-discovery"}` plus a UTC date folder. When Shipyard's tools refuse because this session did not start in a git checkout, use `$HOME/.claude/shipyard/scratch/retro-discovery`, the folder that tool resolves to, and in steps 2 and 3 dispatch with the agent's own default model and effort. Build the session table, in the background, and wait for its completion notice. It reads every Claude Code transcript folder it finds (`CLAUDE_CONFIG_DIR`, and every `.claude*` folder in the home folder or one level below), and prints those folders, the candidate repositories, and how many sessions touched no repository:

```
PYTHONPATH=${CLAUDE_PLUGIN_ROOT} pixi run --manifest-path ${CLAUDE_PLUGIN_ROOT}/pyproject.toml python -P -m sy_tools.retro discover --since <date> --out <dir>
```

Name the transcript folders it read and ask, in the same turn as the repositories, whether any folder is missing; add a missing one with `--projects <dir>...`, which replaces the folders it found. Ask which repositories to include with one multi-select `AskUserQuestion` (`${CLAUDE_PLUGIN_ROOT}/skills/shared/references/user-interaction.md`), the busiest first. Sessions tied to no repository are always kept; a person who picks no repository passes `--repo` with no names. Then confirm each chosen repository's standards resolve from this session: they may need that repository's own MCP servers. For any that cannot, ask whether to drop it or to finish its step 2 in a session started in that repository. Then run the same command with `--repo <owner/name>...` added. It reuses the session table and writes `prs.jsonl`, `links.json`, one digest per session under `digests/`, facet batches under `facets/`, comment batches under `comments/`, and `discovery.json` with every measured field filled, costs included. Never read `sessions.jsonl`, `prs.jsonl` or a digest yourself.

Then list the person's own skills and agents, those that are not Shipyard's or built in, most run first:

```
PYTHONPATH=${CLAUDE_PLUGIN_ROOT} pixi run --manifest-path ${CLAUDE_PLUGIN_ROOT}/pyproject.toml python -P -m sy_tools.retro own-skills --out <dir>
```

It adds them to `discovery.json` `own_skills` and writes the files that define them to `own-skills-sources.json`, which is never shared.

## 2. Tag review comments

Skip a repository with no comment batch. For each other repository, resolve its standards rules with `sy:repo-standards` in resolve mode, naming that repository's checkout as the scope: resolving from this session's configuration reads this repository's standards, not the target's. Write the rules yourself from the return to `comments/rules-<owner>__<name>.json` as a list of `{id, text}`; a subagent may not be allowed to write there. A rule with no ID of its own takes `<file>#<heading>`. When an earlier run folder beside this one has a rules file for the same repository, or a tags file whose batch is byte-identical to this run's, copy it instead of dispatching again. Dispatch `sy:comment-tag` once per batch file (`comments/batch-<owner>__<name>-<n>.json`), with that repository's rules file, writing `comments/tags-<same suffix>.json`, and ask it to hand back only its first return line. Then fold the tags in:

```
PYTHONPATH=${CLAUDE_PLUGIN_ROOT} pixi run --manifest-path ${CLAUDE_PLUGIN_ROOT}/pyproject.toml python -P -m sy_tools.retro fold-tags --out <dir>
```

## 3. Classify every session, then analyse

Dispatch `sy:session-read` once per `facets/batch-<n>.json`, writing `facets/facets-<n>.json`, in the background. Its return is one line; the facets are in the file. Never read a facets file in this thread, and say nothing between dispatches beyond one progress line per handful of returns. Then fold the facets in:

```
PYTHONPATH=${CLAUDE_PLUGIN_ROOT} pixi run --manifest-path ${CLAUDE_PLUGIN_ROOT}/pyproject.toml python -P -m sy_tools.retro analyze --out <dir>
```

It writes `analysis.json` (one section of metrics per goal, each with the sessions or PRs it rests on, plus a `weekly` trend of outcomes, cost and friction per session), `facets.jsonl`, and the same analysis into `discovery.json`. At Shipyard level `light` or `regular` it also fills `shipyard_feedback` in `discovery.json`: measured signals for every session that ran a `sy:` skill, and the facets' `shipyard_findings`.

This is the run's checkpoint. If Shipyard's context line has appeared (`${CLAUDE_PLUGIN_ROOT}/skills/shared/references/context-recycle.md`), suggest `/clear` and `/sy:retro discover` before step 4: the run resumes from its output directory.

In steps 2 and 3, keep at most the resolved `limits.max_depth_agents` dispatches in flight (`${CLAUDE_PLUGIN_ROOT}/skills/shared/references/config-values.md`). Every dispatch resolves its model and effort with `agent_model` and passes them as the `Agent` invocation's `model` and `effort`, per `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/model-dispatch.md`.

## 4. Write the analysis

Read `analysis.json`, `${CLAUDE_PLUGIN_ROOT}/docs/vision.md` and `${CLAUDE_PLUGIN_ROOT}/docs/roadmap.md` (planned paths and handover formats), then write `analysis.md`, at most 750 words. Open with the vision in two sentences, in plain words: each engineer leads a team of agents, scoping the work, delegating it and judging the result, and every path ends in the same outputs. Give each goal, P1 to P6, T1 and T3, a short section: the goal in one plain sentence, how far the numbers are from it, then at most 3 patterns, each a plain statement with its pointers (a PR, `<session>:L<line>`, or a count). A pattern is something that stands between the person's work and the goal, or carries it toward the goal, and that the numbers alone cannot explain. Work that fits a planned path in the roadmap is reported as `fits planned path <x>, not built yet`, never as a gap. Under P1, name unplanned PRs from `unplanned_prs`, never from another list. Where a goal's numbers move across `weekly`, say which way. Under T3, lead with the cost shares: cache reads, cache writes by TTL, rewrites after idle gaps, subagents, and the costliest skills and agents. Say once that the dollar figures are list-price estimates, so the shares matter more than the totals.

Record each pattern in `discovery.json` `patterns` as `{id, goal, pattern, evidence, why: "unknown"}`. Write facts and patterns only, never a judgement of the person. The numbers describe the work: few merged PRs, or work that ends in documents or analyses, is a data point, not a shortfall.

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

When the person asks a question of the evidence, such as whether something is improving, answer it from `analysis.json`, `facets.jsonl` and `sessions.jsonl` in code, never from memory, and add the answer to the pattern it belongs to.

A field the person does not answer stays `unknown`. Never fill one from a guess. While a question is open, ask nothing else and never repeat it.

## 6. Write

Add each answer under its pattern in `analysis.md`: own words quoted (`Why: "..."`), a pick marked as one (`Why (picked): <option>`). For a goal in `not_applicable`, replace how far its numbers are from the goal with `Does not apply to this work: <why>`; its numbers stay as facts. In `discovery.json` (schema: `references/discovery-schema.json`; `discover.extra_fields` adds a repository's own fields), fill `patterns[].why` and `source`, `vision_closeness`, `not_applicable`, `control`, `shipyard_usage`, and `pain_points`: each pattern the person calls a pain, with its evidence, `source: interview` and `answer_source`. Report by approach and by goal; never rank the person.

Then suggest two things to try. At least one targets the person's top friction class (the largest `count` in `analysis.json` `friction`), Shipyard or not: if a Shipyard skill or setting addresses it, say concretely how; otherwise give the fix outside Shipyard. The other builds on what the person already does: a skill of their own, or a pattern, that a Shipyard skill could carry; or, at level `regular`, a change to how they use Shipyard that targets their costliest pattern. When the person gave a reason for skipping Shipyard, a Shipyard suggestion must answer that reason, never push adoption for its own sake. Before suggesting a skill, read its `SKILL.md` and `${CLAUDE_PLUGIN_ROOT}/docs/configuration.md` for what it needs and what it writes: a start in a git checkout, tracker writes and the tracker project (a person can set their own in `<repo>/.shipyard/config.local.json`), worktrees, and points where it never asks. Name the one catch that matters for this person, from their `control` and pain points. Add a `## Try next` section to `analysis.md` and record `suggestions` in `discovery.json` as `[{try, why, evidence, catch, targets}]`, `targets` one of `friction:<class>`, `pattern:<id>` or `usage`. Then write the agent companion beside `analysis.md`:

```
PYTHONPATH=${CLAUDE_PLUGIN_ROOT} pixi run --manifest-path ${CLAUDE_PLUGIN_ROOT}/pyproject.toml python -P -m sy_tools.retro report --out <dir>
```

At Shipyard level `light` or `regular` it also writes `shipyard-feedback.md`: the summary, the signals table and the findings by class. `analysis-agents.md` holds the full evidence: every metric, every pattern with its answer, the weekly trend, the costliest sessions, every session short of its goal, every merged PR, and every friction detail. Rerun it after any later edit to `discovery.json`.

## 7. Approve

Show `analysis.md` in full, and `shipyard-feedback.md` when it exists. Say that `own_skills` in `discovery.json` describes their own skills as in the `Own skills` section, and is shared with the rest. Say that `analysis-agents.md` holds the full evidence for agents, and that `facets.jsonl` holds one line per session: its classes and a one-sentence summary. Then ask with one `AskUserQuestion`: approve as written; edit or redact entries (name them in Other); or delete the run. Apply any edit to every file it touches, then ask again. On approval set `approval.status` to `approved` with the time. The person's review is the privacy control: the credential scrubber only catches values set in the current environment.

Then ask the person's name with one `AskUserQuestion`: offer `git config user.name` when it is set, and `anonymous`; Other takes any name. Zip the files to share (`discovery.json`, `analysis.md`, `analysis-agents.md`, `facets.jsonl`, and `shipyard-feedback.md` unless the level is `none`), each prefixed with the name:

```
PYTHONPATH=${CLAUDE_PLUGIN_ROOT} pixi run --manifest-path ${CLAUDE_PLUGIN_ROOT}/pyproject.toml python -P -m sy_tools.retro package --out <dir> --name "<name>"
```

Close with the zip's path. Sharing it is the person's own step.

## Collate

`collate <folder>` joins the team's approved retros: each `retro-<name>-<date>.zip`, or a folder holding `[<name>-]discovery.json`, anywhere under the folder. Write into `<folder>/collation`:

```
PYTHONPATH=${CLAUDE_PLUGIN_ROOT} pixi run --manifest-path ${CLAUDE_PLUGIN_ROOT}/pyproject.toml python -P -m sy_tools.retro collate --src <folder> --out <folder>/collation
```

It writes `collation.json` and `collation.md`: one column per person for the headline, human turns, friction, cost shares by token class, outputs and work types, then answers by source per person, every pattern by goal with each person's why (own words first, picks marked) and who says the goal does not apply, and every pain point, control wish, Shipyard use and suggestion. An Own skills section groups each person's own skills by their closest Shipyard path, counts the people, marks a group `shared` when two or more independent people are in it, and flags a skill with the same name as another person's as possibly one origin, counted once. A Shipyard feedback section counts findings per skill and class across people, marks those two or more people share, gives each person's Shipyard signals, and lists every proposed fix. Never open a person's zip or digest yourself.

Read `collation.md` and `${CLAUDE_PLUGIN_ROOT}/docs/vision.md`, then write `<folder>/collation/themes.md`, at most 900 words:

1. Who: one line per person, with their window, kind of work and Shipyard level.
2. Per goal: each theme that two or more people share, with the count and names, their whys and the pointers. Quote own-words answers and weigh them above picks; give the count of each, and say when a theme rests on picks alone. T2 is the bar: only a shared theme may become a proposed Shipyard change.
3. Fit: one line per goal with how many people say it does not apply to their work, who, and their whys.
4. Shipyard: each skill and class that two or more people share, from the Shipyard feedback section, with the fixes proposed and the signals behind it. Each becomes a proposed change.
5. Own skills: each group with two or more independent people, what their skills do that the Shipyard path does not, and whether the path should carry it. Read the purposes of a possible one origin: when they match, count them as one.
6. Proposed changes: each with the theme it answers, the people behind it, and the goal it moves.
7. Watch: themes and Shipyard findings from one person only; no change yet.
8. Retro fixes: what the runs show about the retro itself, such as fields left `unknown`, a large `other` class, or a person whose work the measures miss.

Facts and the people's words only; never rank people. Rerun after each new retro arrives: the newest run per person wins.

