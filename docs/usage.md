# Using Shipyard

Once the plugin is [loaded](installation.md) and the repo is [configured](configuration.md) — or run `/sy:init-repo` below to do that interactively — day-to-day work is a short loop: plan a roadmap once (and revisit it when reality shifts), then per task, spec it, ship it, and merge it. Each command runs a long, mostly autonomous session, so the two habits that pay off most are **naming your sessions** and **letting each phase own its own session**.

## Name your sessions

Every Shipyard command kicks off a substantial session you may want to find again later. Give it a name at launch with `-n`/`--name`, which sets the session's display name (used in the session picker and the terminal title):

```bash
claude -n "spec PROJ-123 add billing" "/sy:spec PROJ-123"
```

The trailing argument is the first prompt, so the session opens straight into the command. A named session is easy to locate later with `claude --resume`. A `/sy:<command> <ticket>` prompt names the session `<ticket> sy:<command> <summary>`, where the summary is up to two words from the ticket branch's slug, unless you already gave it a name of your own, so other sessions can find it by ticket and message it. A goal with no ticket yet gets a `/rename` suggestion from `/sy:spec` instead.

## 0. First time in this repo?

```text
/sy:init-repo
```

Every other command checks the tracker is genuinely usable — configured *and* live, not just present — as its first step, and stops with a named `## Action needed` block if it is not. `/sy:init-repo` is the fast path to fixing that: it reads whatever config already resolves, names any leftover `SY_*` variable still waiting to be retired by hand, asks only for what is actually missing, and writes each value to the right layer. On a repo someone already configured, joining it is usually just exporting your own credential; on a brand-new repo, it is the full interview. See [`configuration.md`](configuration.md) for what every value means and where it's allowed to live.

## 1. Plan

```text
/sy:plan add usage-based billing to the API
```

`/sy:plan` interviews you through `AskUserQuestion`, one question or a small batch at a time (only when the answer changes the shape of the work), maps the code with read-only agents, and writes a living roadmap onto a single Epic. Executable work becomes direct child tasks, each sized to one coherent PR; at most a configured cap (`plan.max_active_tasks`) are active at once, and everything further out stays as text in the Epic until it is close enough to spec. Before the ladder is built, the roadmap's shape goes through a bounded proposer/adversary debate (`sy:debate`) — every time, not only when the shape looks contested — and you steer the disagreement rather than the plan quietly picking one.

Re-enter later with `/sy:plan <epic>` to read what shipped since the last checkpoint and reshape the roadmap. You run `/sy:plan` when you start an objective and whenever the roadmap needs revisiting — not once per task.

## 2. Spec

```text
/sy:spec <task>
```

`<task>` is an issue ID — a Jira key like `PROJ-123` or a GitHub issue like `#123`. `/sy:spec` reads the ticket and the code, resolves the repo's engineering standards, pulls representative data when shape matters, and asks you only when research cannot settle a decision. It writes a complete plan — the approach, the strongest rejected alternative (pressure-tested by the same debate, which runs on every plan before sign-off), ordered changes with file anchors, tests, acceptance criteria, a verification obligation for every activated risk lens, the standards exceptions it relies on, and the docs, visual, and pre-gate-checkpoint obligations the change makes necessary — then has a separate `sy:spec-gate` reviewer read that drafted plan for architecture, simplicity, correctness, conformance to the resolved standards, and those last four fields before you ever see it.

You approve the plan before anything is built, and what you are asked to approve is a short prose summary of the judgment calls rather than the full file inventory. On approval the mechanical plan lands on the ticket as the newest execution plan version, stamped with the commit it was planned against; nothing already posted is edited, and an earlier version stays readable as history. That plan comment is the only thing written — the ticket body is left untouched, so a reporter's repro steps or a PM's acceptance notes are never a target of the write, and the prose summary you just approved is not posted back as a second comment restating it. The task moves to `ready`, and the plan ends with a `/sy:ship` kickoff and a ship profile that names each phase's model explicitly (`START <model> / BUILD <model> / GATE <model> / effort <tier>`), so `/sy:ship` passes each phase's model through as an actual override instead of inferring one.

Not every spec ends in a plan. When research shows the premise is already delivered, invalidated, or superseded, spec shelves the task instead: it posts the decisive evidence as a comment and closes the task rather than producing a plan for work that should not ship.

## 3. Ship

```text
/sy:ship <task>
```

`/sy:ship` builds the approved plan and takes it to a reviewable PR. It branches from fresh `origin/main` into its own worktree (a ticket blocked by one open PR branches from that PR instead, is gated stacked on it, and lands with it in one atomic `gh stack merge`, or after it), created under the sibling `<repo>-worktrees/` directory by default or under `worktree.root` when set (first checking that `main` has not drifted from the commit the plan assumed), implements the plan in order, gets CI green, and has the independent `sy:gate` agent review the exact pushed commits in an isolated, read-only checkout — and when `skills.reviewer` names the repository's own review skill, gate runs that over the same commits too. A committed [severity overlay](severity-overlay.md) tunes how those reviewers grade what they find. When the plan declared a pre-gate checkpoint, ship pauses only before the first GATE dispatch following a BUILD `done` — right after opening the draft PR, and again after any "request changes" round produces a new BUILD `done` — to ask you whether this looks like the right thing: a direction check on the channel the plan named, never a correctness review. A run whose plan declared none is unaffected. Fixes go back into the build worktree, and every new commit starts a new review scope. When the PR head, the CI-green commit, and the reviewed commit are the same commit, ship posts the evidence to the ticket, moves it to `in-review`, and stops.

When review finds a real conflict between the code and what the plan mandated, and the plan can absorb more than one resolution, ship asks you to pick one instead of stopping. It records your pick as an accepted deviation and carries on. When the plan itself is wrong, ship bails to spec. It records why on the ticket, leaves the PR as a draft with any accepted fixes parked, and tells you to run `/sy:spec <task>`. That run reads the bail record and writes the next plan version. A following `/sy:ship <task>` continues on the same branch and PR with a fresh review-round budget.

`/sy:ship` never merges on its own.

## 4. Merge

Merging needs your explicit word. When you authorize it, ship re-verifies the head still equals the CI-green and reviewed commits, checks whether the target moved since review, retargets any open PR stacked on this one so the branch delete cannot close it, and merges atomically. A stacked PR stays merged up with its blocker and lands with it in one `gh stack merge`, or alone after the blocker merges. Ship then sets the ticket `done` and removes only the worktrees it created under the worktree root. What shipped feeds the next `/sy:plan` round.

## Supporting commands

- `/sy:doit <goal or task>`: a small, low-risk task from goal to reviewable PR in one session. It writes a short spec with a `/sy:spec` plan's fields, asks for one sign-off, posts the plan on the Task, then runs `/sy:ship` unchanged. Its debate is narrowed to objections that would change a small task and it skips the spec-gate review, so it routes to `/sy:spec` when the surface is too large to read, a decision needs research before it can be put to you as candidates, or the work needs more than one PR. A standards lens becomes a check in the plan, and a choice between candidates is asked at the sign-off. The gate still reviews at its frontier floor, and you still approve the merge. If the session ends after the plan is posted, `/sy:ship <task>` resumes it.
- `/sy:whiteboard <problem | ticket>`: a design session with Claude and colleagues on one shared Claude whiteboard before a problem is a spike, a roadmap or a task. It gathers what is already known first, then works involved (one question round per turn) or delegated (one full pass, then the top decisions), and hands the decision off to `/sy:spike`, `/sy:plan`, `/sy:spec` or `/sy:mvp` when you ask. It reads a ticket but writes no code and nothing to the tracker; `/sy:whiteboard <slug>` resumes a board.
- `/sy:spike <problem>` — before committing to a project, run a reproducible throwaway experiment that measures the gain and the regression in both directions and ends with a verdict, pressure-tested every time by a `sy:debate` pass, plus, if it clears the bar, a ready-made `/sy:plan` brief.
- `/sy:mvp <ticket or objective>` — build a working MVP fast on a dedicated branch that never merges into `main`, deliberately skipping `/sy:spec`, the gate, and merge standards: localhost first, deployed only on your word, every shortcut recorded as a `Shortcut:` commit trailer. When you call it done, the harvest pins the branch's head commit and decomposes it into PR-sized Tasks under the epic, each in `ready-to-spec`, or `backlog` while a blocker holds it — each ported by hand from that commit through the normal `/sy:spec` → `/sy:ship` loop — plus a coverage manifest mapping every changed path and shortcut to an owning Task or a recorded drop. `/sy:shutdown` deletes the MVP branch once every harvested Task is done.
- `/sy:report <ticket or goal>` — run one analysis whose output is not a PR: a report, a dashboard, a dataset. Intake settles the question, the audience and depth, and the consumer's own definitions. The plan is a whiteboard of section cards you sign off before anything runs at scale. The draft starts as markdown with every number filled from computed outputs, then grows in three layers (content, complexity, visual style); each layer is read by adversarial agents, one on readability and explainability, before you review it through artifact comments. Assumptions the agent cannot settle go into the artifact's Open questions section. It hands over one artifact with a human view and an agent view, and a short pointer on the ticket. There is no code gate.
- `/sy:shutdown [ticket | sweep]` — clean up after a finished ticket, or with `sweep` every landed or stale one: stops lingering background tasks, removes its recoverable worktrees and branches (a remote branch only when its PR is merged and the head matches, or a retired MVP branch), and keeps anything unrecoverable or ambiguous. For an MVP ticket it also releases the environment hold and closes the ticket as decomposed.
- `/sy:afk [all]` — before a break of an hour or more: makes resume state durable, leaves in-flight work running, and ends saying whether it is safe to `/clear` and the resume command. An idle hour expires the prompt cache, so a cleared session that resumes costs far less. `all` asks every other local session to do the same.
- `/sy:retro [discover | collate <folder>]` — learn how you work from your own session history and PR outcomes. Discovery builds a session table from your local transcripts, costs every session by token class, links sessions to PRs, classifies them, scores the evidence against the goals in [`vision.md`](vision.md), then interviews you about why each pattern exists. Nothing leaves your machine until you approve it. Never reads the tracker.
- `/sy:pr [draft]` — create, promote, or tidy the current branch's PR, keeping the description short and preserving acceptance evidence in comments. `/sy:ship` drives this for you; run it directly for one-off PR work.
- `/sy:ci [fix]` — triage the current branch's CI: find the run covering the current head, diagnose failures, and (with `fix`) push and re-watch until green. Never merges.
- `/sy:explain <topic>` — understand a gnarly decision, bug, or system before acting on it. An isolated agent investigates, verifies every mechanism claim, and authors a layered explainer doc into the repository's scratch directory (`scratch_dir {"repo": true}`, reported back as a resolved path you can open); you then walk it one layer at a time, with checkpoints and live repros on challenge, ending at a decision rather than a lecture. Useful mid-session — e.g. right before authorizing a merge — or as its own named session for a clean slate (`/sy:explain <doc path>` re-runs a doc someone already authored). Never touches the tracker.
- `/sy:help <question>` — ask about Shipyard itself: which setting controls what, which model an agent uses, what a command does. Reads only the plugin's own docs (`configuration.md`, `agent-guide.md`, the skill/agent files) and cites the source; never touches the tracker or your code.
- `/sy:tighten <text>` — cut a piece of writing to what it needs to be and pitch it at the reader `text.reader` names, without dropping a decision or a caveat. The other commands invoke it for you on the durable text they author; run it directly on anything you are about to send by hand.
- `/sy:config` — inspect, validate, change, and reload this repo's configuration; shows every resolved value with the layer it came from.

## Naming every phase

Because spec and ship are separate long sessions, launch each with its own name so your session history reads as a timeline of the work:

```bash
claude -n "plan billing epic"        "/sy:plan add usage-based billing to the API"
claude -n "spec PROJ-123"            "/sy:spec PROJ-123"
claude -n "ship PROJ-123"            "/sy:ship PROJ-123"
```

## What lands on your tracker

Every shipped task leaves a paper trail on its ticket, each record its own comment: a human-readable `# Ship retrospective`, a standalone `# Claude Code usage` JSON log, and a standalone `# Claude Code ship metrics` JSON log.

## Cross-session memory

Separately from any ticket, Shipyard keeps a small, user-global memory store — one Markdown file per durable lesson (a CLI flag with inverted semantics, a silent model fallback, and the like) plus a greppable index. `/sy:plan` and `/sy:spec` read it during early research, `/sy:ship` reads it at start, and `/sy:mvp` reads it at kickoff; new lessons get written, at most a few per run, during ship's retrospective. A lesson later contradicted by direct observation is corrected or retired through the same tools (`memory_refute`), never hand-edited and never carried forward as if it still held. It lives at `memory.dir` (default `~/.claude/shipyard/memory`, see [`configuration.md`](configuration.md)) and is cross-repo by design, so a trap learned once does not have to be relearned in the next repo next month.
