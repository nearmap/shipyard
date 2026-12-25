![Shipyard harbour: /sy:plan → /sy:spec → /sy:ship](docs/img/background_1.png)

# Shipyard — `/sy:plan → /sy:spec → /sy:ship`

Shipyard is a Claude Code plugin that takes an objective from "we should build this" to a merged, independently reviewed pull request — with the whole trail recorded on your issue tracker, **Jira or GitHub Projects**. You plan a roadmap once, then repeat a short loop per task: spec it, ship it, merge it. Claude does the building and the reviewing; you approve the plan and authorize the merge.

**Already running Claude Code?** Paste this and let it drive the setup:

```text
Help me install and configure Shipyard in this repo. Read https://raw.githubusercontent.com/nearmap/shipyard/main/agent-guide.md first, then walk me through it step by step.
```

## What you get

Point Shipyard at a task and it produces a PR that is ready to merge: the change is built to an approved plan, CI is green, and an independent reviewer has signed off on the exact commits you are about to merge. Alongside the PR, the ticket carries the full paper trail — the plan it was built against, a retrospective, and token and outcome logs — so the "why" survives long after the diff is gone. Only you merge, and nothing merges without your explicit word.

![Plan the roadmap, then repeat spec, ship, and user-authorized merge per task](docs/img/delivery-loop.png)

## Why it works this way

Three disciplines shape the workflow: challenge the decision, independently inspect the plan and result, and keep working context focused.

**Disagreement sharpens the decision.** Before a roadmap, execution plan, spike verdict, or whiteboard decision reaches sign-off, `sy:debate` coordinates three fresh `sy:debater` calls: an opening case, an adversarial challenge, and one rebuttal. It returns the changes the challenge calls for, the remaining disagreement, and the evidence that could settle it. The parent workflow brings the choice to you through `AskUserQuestion` (the whiteboard asks in prose); the debate never loops until the agents agree or decides the fork for you.

![The debate coordinator runs three fresh debater calls, synthesizes their disagreement, and returns it to the parent workflow for the user to steer](docs/img/bounded-debate.png)

**Independent scrutiny happens before and after the build.** `sy:spec-gate` checks whether the drafted plan is grounded, complete, and executable before your sign-off. It tests the plan built around the chosen approach rather than reopening the design debate. Later, `sy:gate` checks the implementation against its obligations and invariants. Both reviewers report findings; the callers own plan revisions, triage, and fixes.

![Independent reviewers inspect the plan before sign-off and the implementation at pinned commits; callers own revisions and fixes](docs/img/independent-reviews.png)

**Context holds decisions, not noise.** Reading fifty files to answer one question is fine — but it happens inside a disposable agent, and what comes back is a short brief of pointers backed by checkable evidence, not the raw transcript. The orchestrator stays clear-headed across a long build because it holds compact briefs rather than everything it read. In practice that means sharper decisions late in a task, not just a cheaper one.

![The compression boundary](docs/img/compression-boundary.png)

## The loop

| What you have | What you type |
|---|---|
| a repo that hasn't been configured for Shipyard yet, or a teammate joining one that has | `/sy:init-repo` |
| checking, changing, or reloading what Shipyard is configured to do here | `/sy:config` |
| a large objective or an existing roadmap | `/sy:plan` |
| one PR-sized task that needs an executable plan | `/sy:spec <task>` |
| an approved plan ready to build | `/sy:ship <task>` |
| a small, low-risk task to spec and ship in one session | `/sy:doit <goal or task>` |
| a design session with Claude and colleagues on a shared whiteboard, before a problem is a hunch, a roadmap or a task | `/sy:whiteboard …` |
| a hunch, or a roadmap's open question, that needs data first | `/sy:spike …` |
| an idea you want built and demoed fast, outside the merge standards, then harvested into real tasks | `/sy:mvp <task or objective>` |
| an analysis that ends in a report, a dashboard or a dataset, not a PR | `/sy:report <task or goal>` |
| a finished ticket's leftover worktrees, branches, and background tasks | `/sy:shutdown [task]` |
| stepping away for an hour or more, so the session can be cleared and resumed cheaply | `/sy:afk [all]` |
| learning how you work from your own session history and PR outcomes | `/sy:retro` |
| a branch that needs its PR created or tidied | `/sy:pr` |
| a failing or pending CI run to diagnose | `/sy:ci` |
| a decision, bug, or system you want to genuinely understand before acting on it | `/sy:explain …` |
| a draft you want tightened before anyone else reads it | `/sy:tighten …` |
| a question about Shipyard itself — a command, a config knob, which model an agent uses | `/sy:help …` |

`<task>` is an issue ID — a Jira key like `PROJ-123` or a GitHub issue like `#123`. Shipyard never parses IDs; it passes them straight through to the configured tracker.

**Tip:** each command runs a long session, so name it at launch — `claude -n "spec PROJ-123 add billing" "/sy:spec PROJ-123"` — and it is easy to find again later. See [`docs/usage.md`](docs/usage.md).

### Plan

`/sy:plan` interviews you through `AskUserQuestion`, one question or a small batch at a time, maps the code with read-only agents, and writes a living roadmap onto one Epic. Work becomes direct child tasks, each one PR, spike or report; at most a configured cap (`plan.max_active_tasks`) are active at once, and everything further out stays as text until it is close enough to spec. Before the ladder is built, the roadmap's shape goes through a bounded proposer/adversary debate — every time, not only when the shape looks contested — and you steer the disagreement rather than the plan quietly picking one. Re-enter with `/sy:plan <epic>` to read what shipped and reshape the roadmap.

![One Epic contains child tasks, each one PR, spike or report; a configured cap (`plan.max_active_tasks`) limits how many are active, and future work stays as text](docs/img/jira-roadmap.png)

### Spec

`/sy:spec <task>` reads the ticket and the code, resolves the repo's engineering standards, and writes a complete plan: the approach and the strongest rejected alternative (pressure-tested by the same proposer/adversary debate, which runs on every plan before sign-off), ordered changes with file anchors, tests and acceptance criteria, and a verification obligation — a claim plus the named evidence that will prove it — for every risk lens the work activates. Before you see it, a separate `sy:spec-gate` reviewer reads the drafted plan for architecture, simplicity and correctness, and for the three things plans quietly omit: which docs the change makes stale, which figures or screenshots need a visual check, and whether a human should look at the result before the independent reviewer does. What you are then asked to approve is a short prose summary — the judgment calls, not the file inventory; the full mechanical plan lands on the ticket as the newest plan version, stamped with the commit it was planned against, once you have said yes. Not every spec ends in a plan: when research shows the premise is already delivered, invalidated, or superseded, spec shelves the task with evidence instead of building on a premise that no longer holds.

![Draft a plan with verification obligations, review it with sy:spec-gate, then obtain user approval](docs/img/verification-obligations.png)

### Ship

`/sy:ship <task>` builds the approved plan to a reviewable PR. It branches from fresh `default_branch` into its own worktree (a task blocked by one open PR branches from that PR instead, is gated stacked on it, and lands with it in one atomic `gh stack merge`, or after it), implements the plan in order, discharges each verification obligation with its named evidence, gets CI green, pauses for your look first when the plan declared a pre-gate checkpoint, and runs the immutable gate described below. When head, CI-green, and reviewed commits converge, it posts the evidence, moves the task to `in-review`, and stops. You merge; then what shipped feeds the next planning round.

![The /sy:ship dispatcher owns state and user decisions; disposable START, BUILD, and GATE workers prepare a reviewable PR](docs/img/ship-states.png)

Arrows show phase order; `/sy:ship` dispatches every worker and owns the optional human checkpoint, handoff, and merge authorization. Within GATE, `sy:ship-gate` coordinates CI, independent `sy:gate` review, and fixes in the build worktree. A new commit requires fresh CI and review coverage. Other decision and escalation paths are omitted.

**The review is adversarial, and it reviews exactly what you'll merge.** A separate `sy:gate` agent, in its own read-only checkout pinned to the pushed commits, reviews the plan's obligations and design invariants, not just the diff, and every bug it suspects must survive an attempt to refute it before it is reported. If a fix is pushed, the review scope resets: the PR head, the CI-green commit, and the reviewed commit must be the *same commit* before anything hands off or merges. You are never reviewing one thing and merging another.

![The GATE controller coordinates CI, independent immutable review, and fixes until the same commit is ready for handoff](docs/img/immutable-gate.png)

### Before the loop: whiteboard

`/sy:whiteboard <problem | ticket>` is a design session for the work before there is anything to plan: a problem you cannot yet state as a hypothesis or a task. It needs a claude.ai login with Artifacts. Claude first gathers what is already known (your words, the ticket, earlier boards, the repository's docs, owners' design branches and PRs, the code path), then opens one shared Claude whiteboard. It grills you in chat, runs an idea round, draws the flow, argues the options with theory and real data, and runs the leading option through `sy:debate` before converging.

You choose how involved to be. Involved, Claude asks one question round per turn. Delegated, Claude runs the whole pass in one turn and brings back the top decisions with recommendations. You and your colleagues can edit and comment on the board, and Claude reads it at the start of every turn, but only your answer in chat settles a decision, in either mode. It reads a ticket but never writes to the tracker.

## Working with you

Good interviewing and clear explanation are separate disciplines. Shipyard supplies the context for a decision, then uses `AskUserQuestion` to offer meaningful choices and wait for your answer, with a free-text alternative kept open. `/sy:whiteboard` is the one exception: a design session is a conversation, so it asks in prose. Status updates explain progress without hiding a question in the prose; an **Action needed** block identifies external work that only you can do.

The same work produces complementary communication for different readers. You get the rationale, trade-offs, risks, and decisions in clear prose. Agents get compact actions, constraints, file anchors, and evidence pointers. Facts live where their reader acts on them, with references across the boundary instead of duplicated reports.

![AskUserQuestion makes choices explicit; human-facing explanations and agent-facing instructions carry complementary detail for their readers](docs/img/communication-contract.png)

## Under the hood

The workflow skills stay small and delegate expensive reads and builds to a fleet of specialist agents, each in its own context with its own model, each returning a compact brief. `/sy:ship` in particular runs each phase — start, build, gate — as a disposable worker, so the orchestrator owns only the durable state and the conversation with you, while the heavy lifting happens in fresh contexts that never accumulate.

![Workflow skills delegate work to specialist agents, which return compact briefs with evidence; ship workers are internal agents, not user commands](docs/img/agent-fleet.png)

The issue tracker is the one pluggable part. Core skills and agents speak a single [tracker contract](skills/tracker/CONTRACT.md) — canonical verbs, five lifecycle statuses (named per repo), and canonical types — and a thin adapter maps that to Jira or to GitHub Projects. The `tracker` config key selects one, and a validator keeps tracker-specific vocabulary out of every core file. The GitHub tracker needs **no organization**: it drives issue Type and Status as Projects v2 fields, which work the same on a personal board.

Some lessons outlive a single ticket — a CLI flag with inverted semantics, a model that silently falls back to a default. Those go into a small, user-global memory store (the `sy` server's memory tools over one file per lesson plus a greppable index) rather than a ticket comment or a repo's `CLAUDE.md`. The planning, build and report workflows read it before decisions harden; new lessons get written, at most a few at a time, during ship's retrospective. A lesson later contradicted by direct observation is corrected or retired through the same tools (`memory_refute`), never hand-edited and never carried forward. It is cross-repo by design, so a trap learned once does not have to be relearned in the next repo next month.

## Install and configure

Shipyard is a plugin, so it is loaded, not symlinked:

```bash
claude --plugin-dir /path/to/shipyard               # this session only

# persistent: this repo ships a marketplace manifest, so add it, then install the plugin
claude plugin marketplace add nearmap/shipyard   # a GitHub owner/repo, cloned for you
claude plugin install sy@shipyard --scope project   # shared with this repo via .claude/settings.json (recommended)
```

`--scope project` (recommended) declares intent in this repo's own `.claude/settings.json`, shared with collaborators via git. `--scope local` is the same idea but written to this repo's gitignored `.claude/settings.local.json` instead — just for you. Drop the flag and Claude Code installs to **user** scope instead: every project on your machine, not just this one. See [`docs/installation.md`](docs/installation.md#choose-an-install-scope) for the full scope table and the team-rollout story (a fresh clone still needs the marketplace itself known, and each collaborator confirms their own install).

`./install.sh` validates the plugin and prints these instructions with a tracker-aware preflight. The details live in the docs:

- [`docs/installation.md`](docs/installation.md) — loading the plugin and the CLI tools it needs.
- [`docs/configuration.md`](docs/configuration.md) — every setting, the three-layer merge chain, per-agent model floors, and how to retire the old `env` block.
- [`docs/github-setup.md`](docs/github-setup.md) — one-time GitHub Projects board setup.
- [`docs/usage.md`](docs/usage.md) — the day-to-day loop and the session-naming pattern.
- [`docs/severity-overlay.md`](docs/severity-overlay.md) — tuning how `/sy:ship`'s reviewers grade findings in one repository.

## The rules it holds itself to

- a posted comment is never edited; the highest plan version on a task is the plan, and every earlier one stays readable as history;
- plans record the commit they were written against; building on a materially drifted base is refused;
- every agent that writes code gets its own isolated worktree, kept beside the repo (or wherever `worktree.root` points) so parallel work never collides;
- `sy:gate` reviews pinned base/head commits in an isolated, read-only checkout, and every bug candidate must survive an adversarial refutation before it is reported;
- the PR head, the CI-green commit, and the reviewed commit must be identical before handoff or merge;
- nothing merges without direct user authorization.

## Layout

```text
shipyard/
  .claude-plugin/plugin.json      # name: sy, plus the version `claude plugin update` gates on
  hooks/hooks.json                # review guard, spec-gate round cap, usage accounting, gate-round backstop (gate_stop, SubagentStop), open-dispatch stop guard (stop_guard, SubagentHandback and SubagentStop), eval-event log, context watch; the review guard and context watch also carry the warn-only `advisories` (plugin-level)
  sy_tools/                       # the sy MCP server: the tool surface, config resolution, guards, tracker adapters
  scripts/                        # what a bash/hook path still needs: validate.py, word_count.py, context_probe.py, ci_poll.sh, stall_watch.sh
  agents/                         # sweep seam trace slice hunt gate gate-triage spec-gate img-inspector explain-author debate debater session-read comment-tag repo-{standards,review} ship-{start,build,gate}
  skills/
    plan/ spec/ ship/ spike/ mvp/ report/ shutdown/ afk/ retro/ pr/ ci/ standards/ tighten/ explain/ whiteboard/ doit/ help/ config/ init-repo/
    tracker/
      SKILL.md CONTRACT.md        # the seam: selection + canonical vocabulary
      jira/    ADAPTER.md + references/
      github/  ADAPTER.md
  docs/
    installation.md configuration.md usage.md github-setup.md smoke_mcp.py img/
```

## Contributing

See [`CONTRIBUTING.md`](CONTRIBUTING.md). Run `python scripts/validate.py` before every PR; the seam and contract-completeness checks are not optional.

![The four guarantees that hold end to end: adversarial review, context compression, verification obligations, and you merge](docs/img/background_2.png)
