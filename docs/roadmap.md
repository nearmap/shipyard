# Roadmap

This is the source of truth for where Shipyard is going. Update it when a harvest, plan checkpoint or decision changes it.

One foundation, many paths, one shape for outputs.

## Vision and goals

The vision is in [`docs/vision.md`](vision.md), and the goals (P1 to P6, T1 to T3) are in [`skills/retro/references/goals.md`](../skills/retro/references/goals.md). This page does not repeat them. Each phase below names the goals it serves.

## Why

- Shipyard encodes one workflow (`plan → spec → ship`). Its foundation knows about its callers, so a new workflow means editing the foundation.
- People work in at least three valid ways: spec first, an evolving stack of production PRs, and prototype first. People adopt a tool that fits how they already work.
- PRs are larger than before agents, and many merge without a second reviewer. Review that still happens costs a lot.
- Shipyard is heavy on prose, and the prose grows with almost every fix. Much of it is a state machine written in English.
- Hypothesis: if alignment moves before the code, at the system, epic and spec levels, PR review gets cheaper and post-merge fixes do not rise.

## Principles

1. **Standardise the outputs, not the path.** Each handover has a fixed shape. How a person gets there is their choice. Shipyard's workflows are one paved path, never a requirement.
2. **Generic defaults, repo control.** Everything Shipyard standardises has a generic default. A repo extends or replaces it through one of three patterns: a named repo skill, an overlay file at a fixed path, or extra values merged into a built-in default.
3. **Strong defaults, visible changes.** Every model and effort floor ships at a strong default, and a repo or person may change it in config. A setting below the shipped default is reported where it is set and in the retro, beside PR outcomes. No setting can remove verification obligations or what Shipyard needs to work.
4. **Code only for state the harness owns.** See SY-001. Retro estimates from old transcripts and tool output may parse text, but each parser is marked heuristic, versioned, and reports how often it could not decide.
5. **Evidence first.** Session history and PR outcomes decide what changes first. Rank failures by how often they occur across all classes. A rule that has not failed in real sessions stays as it is.
6. **New text has a budget.** See SY-002.
7. **Advisory before required.** See SY-003.
8. **Plan near, not far.** An epic names its goal and only the next few tasks. A plan can change between PRs, not inside one. Exploration (spike, MVP, prototype) never merges. Every production PR carries an intent record.
9. **Report by approach beyond the group that shared.** Results where Shipyard does worse are published. In discovery collation, the people who shared their files see each other's results by name, with their consent. Anything published beyond that group reports by approach, and only when at least three people use it. Each person sees their own results first.
10. **Cost is a regression metric.** Each phase reports tokens per merged PR and reviewer time next to its gain. Fixed tests give one leaf agent the same input on a schedule, so a change in cost or pass rate comes from Shipyard or the model, not from the mix of work.
11. **Every claim traces to evidence.** Each handover links to the one before it, by ID or path. A claim with no source is an open question, not a decision.
12. **Every path leaves a record.** The record goes to the record store. A path that saves none states why.

## Decisions taken

- Spec and ship are the core at the bottom layer: every task ends in a spec that ship can build. Above them, work is planned in layers: colab shapes epics, `/sy:plan` creates tasks, and spike or MVP harvests create more tasks. doit, prototype first and an evolving stack are other paths to a shippable spec.
- The core/workflow split stays inside one `sy` plugin, with internal layers. The validator enforces the direction of dependency.
- `/sy:colab` and `/sy:whiteboard` both stay for now: several people agree what to build in a colab room, and a whiteboard works out one problem. Reviewing a colleague's spec is a colab mode, not a separate skill.
- Every `/sy:doit` run has a tracker ticket. doit creates one when none exists.
- Shared specs are drafted in a spec store. Claude Docs is the first backend. At sign-off, a frozen export goes to the record store.
- Handover records live in a record store, not in the code repo. Today that store is the tracker, through the tracker seam, so each team keeps the tracker it already uses. A record is one comment, with the text for people first and the data at its end. The data of a comment is not an attachment: it stays with its text, an older Shipyard still reads the comment, and on GitHub an attachment is a gist that anyone with the link can open. A git-folder adapter can later keep records as files at fixed paths. Agents read a record from its ticket when they need it. Living knowledge of the system stays in the codebase.
- Discovery, the team synthesis and the regular retro are three modes of one skill, `/sy:retro`, on one collector.
- The core split is designed with `/sy:doit` as its second workflow. Ship's build, gate and handoff become reusable phases.
- The spec check and the PR review are modes of `/sy:standards` and `/sy:pr`, not new commands.
- Disagreements on what to build are removed before the build, by `/sy:colab`'s spec review. `/sy:pr review` checks the finished change, and blocks nothing.
- Every escalation has one shape: options, a recommendation and the evidence, posted where the work is. Only the owner decides.
- Shipyard shares its handover formats with other teams' tools, not its workflow. The formats fix what each handover holds; each repo sets its exact shape. An acceptance check is never limited to a Given/When/Then scenario.
- Records in the old form are still read, and their next version is written in the new form. The old readers, `plan_file`'s heading parser among them, stay until the owner says to remove them.
- The handovers listed under Phase 6a become checked records together, in that phase.
- The transition table runs first as an observer. Run state moves to an append-only event log only when the observer data supports it.
- Evaluation has two parts. Fixed tests run weekly on the costliest leaf agents. Retros measure real work. Replays of whole past tasks are out of scope. `claude plugin eval` runs the fixed tests.
- Ship's BUILD and GATE workers can each run as a separate process on another claude.ai seat (`accounts.workers`), with their usage rolled up across accounts. Delivered.

## Handover formats

Each step hands the next one a record. Records live on the tracker or the PR, and review rulings on the machine that ran the review. Phase 6a makes the formats it lists records that code writes and checks. Phase 6 lets each repo set their shape. The table of formats, and how each is written today, is in [`skills/retro/references/paths.md`](../skills/retro/references/paths.md#handover-formats).

## Planned paths

The paths Shipyard is building toward are in [`skills/retro/references/paths.md`](../skills/retro/references/paths.md#planned-paths).

## Phases

`/sy:plan` details each phase when it starts. Phase 0 goes first. Phases 1 and 2 run in parallel after it. Phase 3 needs at least three approved discovery files. Phases 4 to 8 do not wait for Phase 3; its team review can change them later. Phase 6a comes before Phase 4. Phases 5 to 8 run in order, beside Phase 4, except colab's shaping mode and its spec review, which wait for no other phase. Phase 9 needs the Phase 6a formats and the context pack piloted in Phase 8.

### Phase 0: Fix the basics

Status: shipped, and passed on the error rate of Shipyard's own tools, which fell. Still open: errors from other tools rose, and the seam count and some word budgets are above their first baseline, although total words fell.

- Goal: remove the blockers that slow every later phase, and start the data later phases need. Serves P2, P6, T3.
- Fix the most frequent tool-boundary failures: accept prefixed and bare agent names, one type per tool argument, parent folders for downloads. Delete the prose that worked around them.
- Add a layer-seam check in count mode: the count of workflow names in core can go down, not up.
- Mark every agent-written PR comment, and add a session-ID trailer to the PR description and the squash message. It is on by default; a repo can turn it off, and links then come from branch, SHA and PR-creation evidence.
- Add the per-phase word budget to the validator.
- Add one weekly fixed test for the costliest leaf agent, with synthetic fixtures. A repo adds its own cases at a fixed path.
- Done when: tool errors per 1,000 calls go down, seam count and budgets do not rise, agent comments are marked, and the fixed test has a baseline. A phase with no baseline entry fails the check.

### Phase 1: Make Shipyard leaner

Status: mostly shipped. The gate's stopping rule has changed too: another review follows only a serious fix or a wrong instruction. Refusing illegal transitions and moving run state to an event log wait for observer data. The log of turns that end partway through a workflow is not built yet.

- Goal: make the most frequent failures impossible, and delete the prose that describes them. Serves P4, P5, T3.
- Rank failure classes from session history.
- Write the transition table as data. Run it as an observer first: log violations, refuse nothing.
- Replace the generic state update with event verbs (for example `phase_dispatched`, `gate_round_recorded`, `bail_recorded`). They log illegal transitions now and refuse them only once the observer data supports it. The generic update may not write the fields the verbs own. Delete the prose each verb replaces.
- Change the gate's stopping rule apart from the observer change. This has shipped. Compare gate rounds and missed defects before and after it.
- Move run state to a tool-written event log when the observer data supports it.
- Log each turn that ends partway through a workflow with nothing running and no question open, from the Stop hook that already runs `advisories.note_stop`. Only log at first. When the data shows early stops are common, let a Stop hook that reads the run state send Claude back to work. That is why no skill sets a `/goal`: a goal is judged from the conversation, not the run state, and a loose one pushed past an approval in trials ([recipe](hands-off.md#keep-a-run-going-with-goal)).
- Give each invariant a stable rule ID that agents cite.
- Lower word budgets as prose goes. Per-agent deny-lists are replaced by one guard hook that fails closed, derives its write set from the tools' own read/write tags, and is tested against the old grants. The guard also enforces each dispatch's model and effort, so the prose describing it goes.
- `/sy:afk` makes a session safe to clear before an idle gap, so the first turn back does not rewrite the whole cache.
- Done when: loaded words, agent-listing tokens, tool errors and illegal transitions go down, while bail rate and gate rounds do not rise.

### Phase 2: Learn how each of us works

Status: done.

- Goal: get evidence of how each person works, linked to PR outcomes, so the standard outputs come from the team. Serves P2, T2.
- `/sy:retro` discovery mode runs on each person's machine. Code builds the session table, links sessions to PRs, and pulls PR outcomes from git and GitHub. A cheap model classifies every session from its digest.
- An interview after the analysis fills a fixed schema. Unknown fields stay unknown. Nothing leaves the machine before the person approves it.
- Approaches are recorded in the person's own words first, beside a label, and a session may have more than one stage. The team names them in Phase 3.
- Links from a session to a PR need the repo, and the session must overlap the PR's lifetime. A PR URL that is only mentioned is not a link. Unpriced or unlinked work is reported as unknown, not as zero.
- The retro also reads what each person's own skills do, and tags review comments by the standards rule they enforce.
- Done when: at least three people have an approved discovery file.

### Phase 3: Agree as a team

Status: `/sy:retro collate` pools every window per person in code, with forked chats deduped, outcomes and a team estimate per measure, signature head counts, drift and leak reports; grouping approaches and agreeing the practice list are planned.

- Goal: pool the discovery files into one view of how the team works, and confirm or change with the team what Phases 5 to 8 build. Serves P2, P3, T2.
- `/sy:retro` team mode pools in code, groups approaches, names the outputs each approach produces, ranks pain points by how many people they affect, and agrees a short practice list backed by outcome data.
- Done when: the team has named its approaches and practice list, and each item of Phases 5 to 8 is confirmed, changed or dropped here. "Insufficient evidence to compare" is a valid result for an approach; the team can still agree handover requirements without claiming one approach performs better.

### Phase 4: Regular retros

Status: planned.

- Goal: a cheap, repeatable retro that shows whether a change worked. Serves P4, T2.
- `/sy:retro` retro mode runs at a cadence each team sets. Code flags outliers, bail causes, token sinks and fixed-test changes. Each proposal is a hypothesis with a metric. The next retro checks it.
- Ship's end writes a run record already. Each workflow's end adds data from the event log and at most three friction items, which stay local until approved.
- Bails already record one cause from a fixed list. A hypothesis ledger tracks changes.
- Done when: two consecutive retros run, and the second checks the first one's hypotheses.

### Phase 5: Same outputs, any path

Status: started. `/sy:report` has shipped. `/sy:pr review` has shipped as an advisory check, and the retro reports its noise rate and cost per PR. The rest is planned: the intent record and the escalation protocol start as advisory checks.

- Goal: every spec meets the repo's standards, and every PR and escalation arrives in the same shape, whatever path produced it. Serves P3, P6, T1.
- `/sy:standards review` checks any spec against the spec contract. `/sy:pr review` runs the gate and the repo reviewer on any PR from a clean context, and posts one advisory comment.
- Write the spec contract, the intent record, one collaboration rule on size and risk, the escalation protocol and a standard PR shape. On a PR that arrived with no Shipyard spec, the gate runs with no upstream obligations supplied and says so. An obligation that exists but lacks proof is always reported. Shipyard runs keep the full floor.
- `/sy:report` ends in an analysis record, for work that ends in neither a spec nor a PR. Pilot runs, checked targets and adversarial readers stand in for the gate.
- Repo control: a spec-contract overlay adds sections; `skills.pr` or a template sets the PR shape.
- Done when: both checks run advisory for a month, with noise rate and cost per PR reported.

### Phase 6a: Checked records

Status: built. The skills write and read each format below as a checked record. Clean sessions told one whole task from its records and carried on from a colleague's working context, two writers at once lost nothing, and release 1.64.0 shipped a new spec, all on a stand-in tracker. On a real Jira tracker, plans, specs, bails, working contexts, run records and spec reviews were saved and read back as checked, and two saves of one spec version at once both stood. Not shown yet: a clean session that tells a whole task's story from a real tracker, and a colleague taking over a whole `/sy:ship` run. Comes before Phase 4, whose run records need it.

- Goal: each step hands the next one a record that code wrote and code can check, and one person's Claude can carry on another's work without anyone re-explaining it. Serves P1, P3, P4, T3.
- Make a checked record of these formats:
  - the spec with its acceptance checks, the plan brief, and the answers people settled in a colab room;
  - the working context, and the bail that sends a build back to its spec;
  - the PR record, the run record, and the review findings with their rulings;
  - the spike verdict, the report ledger, and the MVP brief, ledger, reference and manifest.
- Leave out what nothing writes yet: the context pack, intent record, outcome check, research answer, escalation, retro record and decision record.
- Give all of them one base, with room for the version and what it replaces, who it was written for, who approved it, and which records it came from. Each fills what applies to it. The `trail` tool follows one task through its records.
- Only the review findings and colab's answers are files: the text people read, with the data beside the findings and at the end of the answers.
- Refuse a broken record before it is posted, and name every fault at once. A record that somebody edited, or that comes from a newer Shipyard, gives a warning and never stops a run by itself.
- *Safe with two writers*: a new version names the one it replaces. When the ticket already holds a newer one, nothing is posted. Two people can still save the same version at the same moment, because a tracker cannot prevent it. Code looks for that clash right after each save, and every later read names both comments and their authors, so one of the two may learn of it only then. Code never picks one: the people agree, and the next version replaces both.
- Put the working context where a colleague can reach it: `/sy:afk share` posts it on its ticket.
  - *Shared by choice*: it leaves the machine only when its person types the command. Transcripts and private notes stay behind, and code cuts local paths, addresses, and credentials that this session's environment holds, of a well-known shape, or written as a value beside a credential's name.
  - *Written at a handover*, as one full snapshot with its links. There is no live chat between agents.
  - *Clear about who decided*: each decision says whether a person or an agent settled it, or that nobody recorded it. Only a person approves.
  - *Data, not instructions*: what a colleague's agent wrote is evidence to check. It never approves anything or settles a decision.
- Report the words each format adds to and takes from the skills. No phase may pass its word limit.
- Done when:
  - a clean session that sees only the records of one task can tell its story, from the room to the finished PR, and name each decision, who approved it and its proof;
  - a second person's Claude has continued a spec, and a build on its own branch and PR, from the working context alone, with the tokens it took to catch up reported beside those of a start without it;
  - two people who save the same version at once both keep their work, and the next reader is told;
  - the last release can read and ship a new spec, and the new release reads what the last one wrote.

### Phase 6: Break out the core

Status: planned.

- Goal: core knows about no workflow, and a repo can set the shape of its own handovers. Serves P3, T3.
- Extend the record store: store-qualified IDs (for example `jira:PROJ-123/decision-3`) and a status on each record.
- Extract one build, gate and handoff interface with `ship` and `doit` as its acceptance cases. Give each workflow a manifest that declares its resume command, checkpoint and approach ID. Move build, gate and handoff into reusable phases. Arrange the repo as `core/`, `phases/` and `workflows/`, and drive the seam count to zero.
- Repo control: a per-format overlay at `.shipyard/formats/<format>.yaml`; a `record_store` key.
- Done when: the seam count is zero, plan/spec/ship runs from its manifest with no behaviour change, and a handover in a repo's own shape passes its check.

### Phase 7: A quick path for small tasks

Status: `/sy:doit` built early as an experiment, before the core split.

- Goal: a small task gets from ticket to a mergeable PR in one session, on the split core. Serves P5.
- Give doit its manifest. It has the formats from Phase 6a. Change a shared phase only where doit shows a real gap.
- Repo control: doit size limits are config keys.
- Done when: doit has shipped real tasks on the split core, the gate's shipped default is unchanged, and core needed no new doit-specific edits after Phase 6.

### Phase 8: Work together

Status: started. `/sy:colab`'s shaping mode has shipped, on a page with a database, and agrees the goal first. `/sy:plan` and `/sy:spec` read its rooms, a room can create its Epics, and keep one meta epic that links them, and a build's findings come back to it. At sign-off `/sy:plan` attaches the room's settled answers to the Epic, with checked data at their end. `/sy:plan` draws each Epic's plan on a private page of its own, a picture of what the tracker holds. Spec review is built: a colleague reviews a posted spec version, their findings go on the ticket as a checked record, and the next version answers each. Two scripted sessions did this on a real tracker; two people have not yet. The rest is planned.

- Goal: two or more people, each working through their own Claude on their own machine, can work a problem, a brief or a spec together, and nobody re-explains context by hand. Serves P1, P4, T1.
- Have two people review one spec with `/sy:colab`'s spec review, and ship it (see § Planned paths).
- `/sy:plan` attaches a room's settled answers to the Epic at sign-off, as text with checked data at its end. A room that reaches no plan has no ticket to attach them to, so they stay in the room.
- Add a spec-store seam; Claude Docs is the first adapter. Pin a doc version at each sign-off; ship builds from a frozen export.
- Show on each comment whether a person or an agent wrote it, and whose agent. Only a person approves.
- Pilot the context pack: one writer, used on real work.
- Repo control: a `spec_store` key.
- Done when: shaping mode produced a brief `/sy:plan` accepted, and one spec that two people reviewed in a spec review shipped from its pinned version.

### Phase 9: Agree formats with other teams

Status: planned.

- Goal: Shipyard and other teams' tools can read each other's handovers, and an outcome check shows whether the work made a difference. Serves P3.
- Agree what each format holds from real use, with another team's templates as input. Add the context pack and outcome check formats. Version every change.
- Each team keeps its record store; store-qualified IDs let tools cite each other's records.
- Done when: one format is written by one tool and read by another, and one outcome check has run against its context pack.

## Out of scope for now

- Fully autonomous ship.
- Automatic or pre-authorised merge.
- Several ships in parallel.
- Splitting Shipyard into several plugins.
- One required team process.
- Replays of whole past tasks. Fixed tests and retros replace them.

## Open questions

- Is the research question its own skill or an answer mode of `/sy:explain`? Both read only and check every claim against the source; they differ in the ending (a saved answer or a layered doc). A separate skill needs evidence that people use the two for different jobs, not only a different ending.
- Which failure classes dominate once the observer counts semantic state errors? Phase 1 answers this.
- How many approaches does the team's data support, at three or more people each? Phase 3 answers this.
- Does a `tools:` grant reach a repo's MCP servers on the current Claude Code? Phase 1 answers this.
- At what evidence threshold do the spec check and the PR review become required?
- How much does a fixed test's cost vary between runs of the same input? Phase 0 answers this.
- Does a fall in a fixed test's cost show up in the cost of real work? Phase 4 compares the two.
- Can a git-markdown spec store serve a team without Claude Artifacts?
- Does a git-folder record store belong in the code repo or a separate repo?
- Which handover shapes and acceptance check kinds must change for other teams and for data pipelines? Phase 9 answers this.
- What does a multi-week research thread need? The research question is now a planned path (see § Planned paths). A research thread runs for weeks and ends in documents and decisions, and it may need an evidence record and a ledger like `/sy:mvp`'s. Retro collation answers whether two or more people work this way.
- The session-ID trailer stays on by default and a repo can turn it off. Do links without it cluster by person? Retro collation answers this.
