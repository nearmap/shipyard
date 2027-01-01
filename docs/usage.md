# Using Shipyard

Once the plugin is [loaded](installation.md) and the repo is [configured](configuration.md) — or run `/sy:init-repo` below — day-to-day work is a short loop: plan a roadmap once, then per task, spec it, ship it, and merge it. [Asking in your own words](hands-off.md) starts most of these too. Each command runs a long, mostly autonomous session, so **name your sessions** and **give each phase its own session**.

## Name your sessions

Give a session you may want to find again a name at launch with `-n`/`--name`, which the session picker and the terminal title show:

```bash
claude -n "spec PROJ-123 add billing" "/sy:spec PROJ-123"
```

Find the session later with `claude --resume`. A command that plans, specs, builds or analyses one ticket, given a `PROJ-123`-shaped key, names the session `<ticket> sy:<command> <summary>`, unless you already gave it a name of your own, so other sessions can find it by ticket and message it. One started from a goal, or by Claude, is named on a later prompt.

## 0. First time in this repo?

```text
/sy:init-repo
```

Every command that writes to the tracker first checks that it is configured *and* live, and gives an `## Action needed` block if it is not. `/sy:init-repo` fixes that: it reads whatever config already resolves, names any leftover `SY_*` variable to retire by hand, asks only for what is missing, and writes each value to the right layer. Joining a repo someone already configured is usually just exporting your own credential. [`configuration.md`](configuration.md) explains every value.

## 1. Plan

```text
/sy:plan add usage-based billing to the API
```

`/sy:plan` interviews you, a few questions at a time, maps the code with read-only agents, and writes a living roadmap onto a single Epic: the goals in its body, the whole current plan in its newest `# Current plan` comment. Work becomes direct child tasks, each one PR, spike or report; at most a configured cap (`plan.max_active_tasks`) are active at once, and everything further out stays as text. The roadmap's shape always goes through a bounded debate (`sy:debate`) first, and you steer the disagreement. It ends with a table of the active tasks, what each is, its status, and the command that starts it: `/sy:spec` or `/sy:doit` for a PR, `/sy:spike` for a question the plan waits on, `/sy:report` when the output is the delivery.

You also get a private page to share: what to run next, a map of the tasks, and each task on its own, as of that day. The page needs `pixi` and the artifact tools; without them only the page is missing.

Re-enter later with `/sy:plan <epic>` to read what shipped since the last checkpoint and reshape the roadmap and its page. `/sy:plan <room link> E2` plans an epic from a planning room: its agreed answers replace the interview, and are saved as a file on the Epic. Given a room's meta epic, it lists the room's epics and cuts no tasks.

## 2. Spec

```text
/sy:spec <task>
```

`<task>` is an issue ID — a Jira key like `PROJ-123` or a GitHub issue like `#123`. `/sy:spec` reads the ticket and the code, resolves the repo's engineering standards, pulls representative data when shape matters, and asks you only when research cannot settle a decision. It writes a complete plan ([the README](../README.md#spec) lists what is in it), puts it through the same debate, and has a separate `sy:spec-gate` reviewer read it before you see it.

You approve the plan before anything is built, from a short prose summary of the judgment calls. On approval the mechanical plan lands on the ticket as the newest execution plan version, stamped with the commit it was planned against; no earlier comment and no ticket body changes. The task moves to `ready`, and the plan ends with a `/sy:ship` kickoff and a ship profile that names each phase's model (`START <model> / BUILD <model> / GATE <model> / effort <tier>`).

When the work is done already or its premise is wrong, spec posts the evidence and closes the task.

## 3. Ship

```text
/sy:ship <task>
```

`/sy:ship` builds the approved plan and takes it to a reviewable PR. It branches from fresh `default_branch` into its own worktree (or, for a ticket blocked by one open PR, from that PR), under `worktree.root`, by default the sibling `<repo>-worktrees/` (checking first for drift from the plan's base commit), gets CI green, and has the independent `sy:gate` agent review the exact pushed commits in an isolated, read-only checkout, along with the repository's own review skill when `skills.reviewer` names one. A committed [severity overlay](severity-overlay.md) tunes how those reviewers grade what they find. When the plan declared a pre-gate checkpoint, ship pauses after it opens the draft PR, and after each round of changes you ask for, to ask on the channel the plan named whether this is the right thing, not whether it is correct. Every new commit is reviewed again. When PR head, CI-green commit and reviewed commit are the same, ship posts the evidence to the ticket, moves it to `in-review`, and stops.

When review finds a real conflict between the code and what the plan mandated, and the plan can absorb more than one resolution, ship asks you to pick one instead of stopping. It records your pick as an accepted deviation and carries on. When the plan itself is wrong, ship records why on the ticket, leaves the PR as a draft with any accepted fixes parked, and tells you to run `/sy:spec <task>`. That run reads the bail record and writes the next plan version. A following `/sy:ship <task>` continues on the same branch and PR with a fresh review-round budget.

## 4. Merge

`/sy:ship` merges only on your explicit word. When you authorize it, ship re-verifies the head still equals the CI-green and reviewed commits, checks whether the target moved since review, retargets any open PR stacked on this one so the branch delete cannot close it, and merges atomically. A stacked PR stays merged up with its blocker and lands with it in one `gh stack merge`, or alone after the blocker merges. Ship then sets the ticket `done` and removes only the worktrees it created under the worktree root.

## Supporting commands

- `/sy:doit <goal or task>`: a small, low-risk task from goal to reviewable PR in one session. It writes a short spec with a `/sy:spec` plan's fields, asks for one sign-off, posts the plan on the Task, then runs `/sy:ship` unchanged. It routes to `/sy:spec` when the surface is too large to read, a decision needs research, or the work needs more than one PR. Work with no PR goes to `/sy:report` or `/sy:spike`. Its debate and spec review usually run at lower effort; the gate still reviews at its own floor, and you still approve the merge. If the session ends after the plan is posted, `/sy:ship <task>` resumes it.
- `/sy:whiteboard <problem | ticket>`: a design session on [a shared whiteboard](../README.md#before-the-loop-whiteboard), handed off on request to `/sy:spike`, `/sy:plan`, `/sy:spec` or `/sy:mvp`. `/sy:whiteboard <slug>` resumes it.
- `/sy:colab <goal | room link | tracker id>`: people and their agents agree a goal, then what to build, on one page, the room. It needs `pixi` and the artifact tools (from a claude.ai login). Share the page with each person as **Editor** (by name: Team or Enterprise plans only); they join by its link, or the id of an Epic that has it, in their own Shipyard session, and come back that way at any stage. Find a lost link among your claude.ai artifacts. Whoever opens it is the driver, who decides when people cannot agree. Claude goes on with everything that needs nobody, such as looking up facts, and says which steps can start; when somebody invited never joined, it offers the driver to decide without them. Somebody new gets the whole room in one text before they join. With a tracker, a room can keep one meta epic, which links its Epics and closes last. The owner of epic `E2` has it created there, or plans it with `/sy:plan <room link> E2`.
- `/sy:spike <problem>` — before committing to a project, or for a question a roadmap waits on, run a reproducible throwaway experiment that measures gain and regression and ends with a debated verdict, plus, if it clears the bar, a `/sy:plan` brief.
- `/sy:mvp <ticket or objective>` — build an MVP fast on a dedicated branch that never merges into `default_branch`, skipping `/sy:spec`, the gate, and merge standards: localhost first, deployed only on your word, every shortcut recorded as a `Shortcut:` commit trailer. When you call it done, the harvest pins the branch's head commit and decomposes it into PR-sized Tasks under the epic, each `ready-to-spec` (`backlog` while blocked), ported by hand through the normal `/sy:spec` → `/sy:ship` loop, plus a manifest that maps every changed path and shortcut to a Task or a recorded drop.
- `/sy:report <task or goal>` — run an analysis whose output is not a PR. You approve a short brief; it plans the sections as cards and builds them up in layers, and adversarial readers check each layer before you comment on it in the artifact. Choose `quick` for an answer you need soon, or `production` when others rely on it. Ask for only a plan, or only a review of a draft, and it writes nothing to the tracker.
- `/sy:shutdown [ticket | sweep]` — clean up after a finished ticket, or with `sweep` every landed or stale one: stops lingering background tasks, removes its recoverable worktrees and branches (a remote branch only when its PR is merged and the head matches, or an MVP branch whose harvested Tasks are all done), and keeps anything unrecoverable or ambiguous. For an MVP ticket it also releases the environment hold and closes the ticket as decomposed.
- `/sy:afk [all | share [public]]` — before a break of an hour or more: saves the resume state and any pending question, leaves in-flight work running, and ends saying whether it is safe to `/clear` and the resume command, which asks the question again. `all` asks every other local session to do the same. `share` also [hands the work to a colleague](#hand-a-run-to-a-colleague).
- `/sy:retro [discover | collate <folder>]` — discovery costs and classifies the sessions in your local transcripts, links them to PRs, scores the evidence against the [goals](../skills/retro/references/goals.md), then interviews you about why each pattern exists. Nothing leaves your machine until you approve it. Never reads the tracker.
- `/sy:pr [draft]` — create, promote, or tidy the current branch's PR, keeping the description short and preserving acceptance evidence in comments. `/sy:ship` drives this for you; run it directly for one-off PR work.
- `/sy:ci [fix]` — find the run covering the current head, diagnose failures, and (with `fix`) push and re-watch until green. Never merges.
- `/sy:explain <topic>` — an isolated agent verifies every mechanism claim and writes a layered explainer doc in the repository's scratch directory; you then walk it one layer at a time, with checkpoints and live repros on challenge, ending at a decision. `/sy:explain <doc path>` re-runs a doc someone already authored. Never touches the tracker.
- `/sy:help <question>` — answers from the plugin's docs, skills and agents and cites the source; never touches the tracker or your code.
- `/sy:tighten <text>` — cut a piece of writing to what it needs to be and pitch it at the reader `text.reader` names, without dropping a decision or a caveat. The other commands run it on what they write; you can too.
- `/sy:config` — inspect, validate, change, and reload this repo's configuration; shows every resolved value with the layer it came from.

## What lands on your tracker

Every shipped task leaves three comments on its ticket: a `# Ship retrospective` to read, and two JSON logs, `# Claude Code usage` and `# Claude Code ship metrics`.

A plan, a room's saved answers, and most later comments end with a small block of data that Shipyard writes and checks, so the next session need not guess. You can ignore it; it approves nothing. If you edit such a text, stay above that block: your words count and the data no longer does. An MVP ledger's rules stand only there: add an entry instead. If two people save the same version at once, both comments stay: agree on one, then save the next version.

To see how a task went, ask Claude to run `trail` on it; for an Epic it gives the plan's tasks. It lists the records from the plan to the PR: who wrote each, who approved it as the agent reports, its sources, each check's result, and what is missing. It approves nothing. While the ticket has no `# Ship retrospective`, give the PR's link too. It does not read the room, its saved answers, or review rulings on another machine.

## Hand a run to a colleague

`/sy:afk share` posts what the run knows on its ticket: the goal, the decisions and who settled each, what is done or ruled out, the open questions and the next step. It never waits. The reply shows the text and link, or why not, and may ask which repository it belongs to.

- **What stays on your machine:** transcripts. Cut from the text are local paths, e-mail addresses, ids, and credentials that this session's environment holds, of a well-known shape, or written as a value beside a credential's name. Nothing else private is cut, so read what was posted.
- **A drafted plan** goes along as an attachment. On GitHub that is a secret gist, which anybody with the link can open.
- **An issue in a public repository** gets nothing until you type `/sy:afk share public`.

Your colleague, on this version or newer, types `/sy:spec <task>` or `/sy:ship <task>`. Their Claude asks them whether to carry on. A ship keeps its branch and PR, and its review starts anew. They are told what you had not pushed, and what was still running: stop that first. When you come back, your Claude asks you too.

[One permission](configuration.md#let-a-share-post-while-you-are-away) keeps Claude Code from waiting for you before it posts.

## Cross-session memory

Shipyard keeps a small, user-global store of durable lessons ([the README](../README.md#under-the-hood) says what goes in). `/sy:plan`, `/sy:spec` and `/sy:doit` read it during early research, `/sy:ship` at start, `/sy:mvp` at kickoff and `/sy:report` at intake; ship's retrospective adds some. It lives at `memory.dir` (default `~/.claude/shipyard/memory`, see [`configuration.md`](configuration.md)).
